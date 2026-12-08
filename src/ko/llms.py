"""`ko llms`: discover and fetch `/llms.txt` (and `/llms-full.txt`) for docs sites, packages, or a repo's deps.

Three inputs:
- A domain or URL (`svelte.dev`, `https://ai-sdk.dev`) → probe `/llms.txt` and `/docs/llms.txt`
- A package or GitHub repo (`npm:ai`, `pypi:pydantic-ai`, `svelte`, `pydantic/pydantic-ai`) →
  resolve its docs/homepage URL, then probe `/llms.txt`
- A local repo directory (`.`) → read `package.json` / `pyproject.toml` direct dependencies,
  resolve their homepages, and probe `/llms.txt` in parallel (TSV: dep, url).
"""

from __future__ import annotations

import json
import re
import tomllib
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urljoin, urlparse

import httpx2 as httpx

UA = {"User-Agent": "kotools/ko (+https://github.com/khalido/kotools)"}
_TIMEOUT = 10.0

_LINK_RE = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+|/[^)\s]+)\)(?:\s*[:\-–—]\s*(.*))?")
_GH_SLUG_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_DEP_NAME_RE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)")


@dataclass
class LlmsLink:
    title: str
    url: str
    description: str = ""


@dataclass
class LlmsDoc:
    target: str
    url: str
    text: str
    links: list[LlmsLink] = field(default_factory=list)
    full_url: str = ""

    @property
    def tokens(self) -> int:
        return len(self.text) // 4


@dataclass
class DepLlms:
    dep: str
    ecosystem: str  # npm | pypi
    url: str


def _get(url: str, *, headers: dict | None = None) -> httpx.Response:
    return httpx.get(url, headers={**UA, **(headers or {})}, timeout=_TIMEOUT, follow_redirects=True)


def _looks_like_llms_txt(resp: httpx.Response) -> bool:
    """Reject 404s and HTML SPA fallbacks that answer 200 with index.html."""
    if resp.status_code != 200:
        return False
    body = resp.text.lstrip()
    if len(body) < 20:
        return False
    head = body[:200].lower()
    if head.startswith(("<!doctype", "<html", "<head", "<body", "<script", "<?xml")):
        return False
    ct = (resp.headers.get("content-type") or "").lower()
    return not ("text/html" in ct and not body.startswith("#"))


def parse_links(text: str, base_url: str) -> list[LlmsLink]:
    """Extract markdown links from an `llms.txt` index (resolving relative URLs)."""
    out: list[LlmsLink] = []
    seen: set[str] = set()
    for line in text.splitlines():
        for m in _LINK_RE.finditer(line):
            title, href, desc = m.group(1).strip(), m.group(2).strip(), (m.group(3) or "").strip()
            full = urljoin(base_url, href)
            if full not in seen:
                seen.add(full)
                out.append(LlmsLink(title=title, url=full, description=desc))
    return out


def _origin(url: str) -> str:
    p = urlparse(url)
    return f"{p.scheme}://{p.netloc}"


def _candidate_urls(base: str, *, full: bool = False) -> list[str]:
    """Candidate `llms.txt` URLs for a site or GitHub repo."""
    if not base.startswith(("http://", "https://")):
        base = "https://" + base
    p = urlparse(base)
    host = p.netloc.lower()
    if host in ("github.com", "www.github.com"):
        parts = [seg for seg in p.path.strip("/").split("/") if seg]
        if len(parts) >= 2:
            slug = f"{parts[0]}/{parts[1].removesuffix('.git')}"
            names = ("llms-full.txt", "llms.txt") if full else ("llms.txt", "llms-full.txt")
            return [
                f"https://raw.githubusercontent.com/{slug}/HEAD/{prefix}{name}"
                for name in names
                for prefix in ("", "docs/")
            ]
        return []
    if p.path.endswith(("llms.txt", "llms-full.txt")):
        return [base]
    origin = _origin(base)
    path = p.path.rstrip("/")
    names = ("llms-full.txt", "llms.txt") if full else ("llms.txt", "llms-full.txt")
    cands: list[str] = []
    for name in names:
        if path:
            cands.append(f"{origin}{path}/{name}")
        cands.append(f"{origin}/{name}")
        cands.append(f"{origin}/docs/{name}")
    # dedupe preserving order
    return list(dict.fromkeys(cands))


def _probe_urls(urls: list[str]) -> tuple[str, str] | None:
    for u in urls:
        try:
            r = _get(u)
        except httpx.HTTPError:
            continue
        if _looks_like_llms_txt(r):
            return str(r.url), r.text
    return None


def _npm_homepages(name: str) -> list[str]:
    enc = name.replace("/", "%2F")
    try:
        r = _get(f"https://registry.npmjs.org/{enc}/latest")
        if r.status_code != 200:
            return []
        d = r.json()
    except (httpx.HTTPError, ValueError):
        return []
    urls: list[str] = []
    if isinstance(hp := d.get("homepage"), str) and hp.startswith(("http://", "https://")):
        urls.append(hp.split("#", 1)[0])
    repo = d.get("repository")
    repo_url = repo.get("url", "") if isinstance(repo, dict) else (repo if isinstance(repo, str) else "")
    if m := re.search(r"github\.com[:/]([\w.-]+/[\w.-]+?)(?:\.git)?(?:[/#]|$)", repo_url):
        urls.append(f"https://github.com/{m.group(1)}")
    return list(dict.fromkeys(urls))


def _pypi_homepages(name: str) -> list[str]:
    try:
        r = _get(f"https://pypi.org/pypi/{name}/json")
        if r.status_code != 200:
            return []
        info = r.json().get("info") or {}
    except (httpx.HTTPError, ValueError):
        return []
    urls: list[str] = []
    proj = info.get("project_urls") or {}
    # Prefer documentation / homepage URLs before github source URLs.
    for key in ("Documentation", "Docs", "Homepage", "Home", "Website", "Repository", "Source"):
        for k, v in proj.items():
            if k.lower() == key.lower() and isinstance(v, str) and v.startswith(("http://", "https://")):
                urls.append(v.split("#", 1)[0])
    if isinstance(hp := info.get("home_page"), str) and hp.startswith(("http://", "https://")):
        urls.append(hp.split("#", 1)[0])
    return list(dict.fromkeys(urls))


def _github_homepages(slug: str) -> list[str]:
    from . import pkg as pkg_mod

    urls: list[str] = []
    try:
        r = _get(f"https://api.github.com/repos/{slug}", headers=pkg_mod._gh_headers())
        if r.status_code == 200:
            hp = (r.json().get("homepage") or "").strip()
            if hp:
                urls.append(hp if hp.startswith(("http://", "https://")) else f"https://{hp}")
    except (httpx.HTTPError, ValueError):
        pass
    urls.append(f"https://github.com/{slug}")
    return list(dict.fromkeys(urls))


def _looks_like_domain(s: str) -> bool:
    if s.startswith(("http://", "https://")):
        return True
    if s.startswith(("@", "npm:", "pypi:", "gh:", "github:")):
        return False
    if _GH_SLUG_RE.match(s):
        # e.g. svelte.dev/docs has a dot in the first segment; pydantic/pydantic-ai does not
        return "." in s.split("/", 1)[0]
    return "." in s and " " not in s


def resolve_homepages(target: str) -> list[str]:
    """Turn a URL/domain, npm/PyPI package, or GitHub `owner/repo` into candidate doc origins."""
    s = target.strip()
    if _looks_like_domain(s):
        return [s if s.startswith(("http://", "https://")) else f"https://{s}"]
    if s.startswith(("npm:", "@")):
        return _npm_homepages(s.removeprefix("npm:"))
    if s.startswith("pypi:"):
        return _pypi_homepages(s.removeprefix("pypi:"))
    if s.startswith(("gh:", "github:")):
        return _github_homepages(s.split(":", 1)[1])
    if _GH_SLUG_RE.match(s):
        return _github_homepages(s)
    # Bare package name: try npm + PyPI homepages
    with ThreadPoolExecutor(max_workers=2) as pool:
        f_npm = pool.submit(_npm_homepages, s)
        f_py = pool.submit(_pypi_homepages, s)
        return list(dict.fromkeys(f_npm.result() + f_py.result()))


def fetch(target: str, *, full: bool = False) -> LlmsDoc:
    """Discover and fetch `llms.txt` (or `llms-full.txt` with `full=True`) for a site, package, or repo."""
    origins = resolve_homepages(target)
    if not origins:
        raise LookupError(f"couldn't resolve a docs URL for {target!r}")
    cands: list[str] = []
    for o in origins:
        for c in _candidate_urls(o, full=full):
            if c not in cands:
                cands.append(c)
    hit = _probe_urls(cands)
    if hit is None:
        tried = ", ".join(origins[:3])
        raise LookupError(f"no llms.txt found for {target!r} (checked {tried})")
    url, text = hit
    full_url = url if url.endswith("llms-full.txt") else ""
    return LlmsDoc(target=target, url=url, text=text, links=parse_links(text, url), full_url=full_url)


def filter_text(text: str, pattern: str) -> str:
    """Case-insensitive filter over `llms.txt`: keeps matching lines plus their enclosing `#` heading."""
    needle = pattern.lower()
    out: list[str] = []
    pending_heading: str | None = None
    for line in text.splitlines():
        if line.lstrip().startswith("#"):
            pending_heading = line
            if needle in line.lower():
                out.append(line)
                pending_heading = None
        elif needle in line.lower():
            if pending_heading:
                out.append(pending_heading)
                pending_heading = None
            out.append(line)
    return "\n".join(out)


def read_manifest_deps(directory: Path) -> list[tuple[str, str]]:
    """Direct `(ecosystem, dep_name)` pairs from `package.json` and/or `pyproject.toml`."""
    deps: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    pkg_json = directory / "package.json"
    if pkg_json.is_file():
        try:
            data = json.loads(pkg_json.read_text())
        except (OSError, ValueError):
            data = {}
        for section in ("dependencies", "devDependencies"):
            for name in (data.get(section) or {}):
                if name.startswith("@types/"):
                    continue
                pair = ("npm", name)
                if pair not in seen:
                    seen.add(pair)
                    deps.append(pair)
    pyproj = directory / "pyproject.toml"
    if pyproj.is_file():
        try:
            data = tomllib.loads(pyproj.read_text())
        except (OSError, ValueError):
            data = {}
        raw = list((data.get("project") or {}).get("dependencies") or [])
        for spec in raw:
            if m := _DEP_NAME_RE.match(spec.strip()):
                pair = ("pypi", m.group(1))
                if pair not in seen:
                    seen.add(pair)
                    deps.append(pair)
    return deps


def scan_deps(directory: Path, *, limit: int = 40) -> list[DepLlms]:
    """Probe `/llms.txt` for direct dependencies of a local repo, in parallel."""
    deps = read_manifest_deps(directory)[:limit]
    if not deps:
        return []

    def one(pair: tuple[str, str]) -> DepLlms | None:
        eco, name = pair
        origins = _npm_homepages(name) if eco == "npm" else _pypi_homepages(name)
        cands: list[str] = []
        for o in origins:
            # Skip raw github fallback when scanning 30+ deps; probe docs sites first.
            for c in _candidate_urls(o, full=False):
                if c.endswith("llms.txt") and c not in cands:
                    cands.append(c)
        hit = _probe_urls(cands[:4])
        return DepLlms(dep=name, ecosystem=eco, url=hit[0]) if hit else None

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(one, deps))
    return [r for r in results if r is not None]
