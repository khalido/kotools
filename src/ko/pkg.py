"""`ko pkg info`: one npm, PyPI, or GitHub (`owner/repo`) package, looked up deterministically.

deps.dev (Google, public, no key) gives the facts: every version with its date, licence,
advisories, provenance, the GitHub project's stars and OpenSSF Scorecard. The registry itself
(PyPI JSON, npm) is the authority on the latest version (plus npm dist-tags and peerDependencies).
GitHub adds the last push, release notes, and direct `owner/repo` lookup for frameworks/harnesses
not published to npm or PyPI. The lockfile (uv.lock, package-lock.json, pnpm-lock.yaml, bun.lock)
says which version this repo is on.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tomllib
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote

import httpx2 as httpx
from packaging.version import InvalidVersion, Version

DEPS = "https://api.deps.dev/v3"
SYSTEMS = ("npm", "pypi")
FLOOR_DAYS = 1  # matches `exclude-newer = "1 day"` (pyproject) and `min-release-age=1` (.npmrc)
NOTES_LINES = 6


@dataclass
class Advisory:
    id: str
    title: str
    cvss: float | None
    url: str


@dataclass
class PkgInfo:
    system: str  # npm | pypi
    name: str
    latest: str  # the registry's latest stable
    released: str  # YYYY-MM-DD, "" if deps.dev hasn't indexed it yet
    floor_pick: str  # what uv/npm pick under the release-age floor, when latest is too new; else ""
    locked: str  # the version in this repo's lockfile, else ""
    locked_advisories: list[Advisory]
    advisories: list[Advisory]  # on latest
    description: str
    licenses: list[str]
    deprecated: str  # the reason, when deprecated
    provenance: bool  # latest has a verified build attestation from its repo
    releases_1y: int  # stable releases in the last year
    recent: list[tuple[str, str]]  # (version, date) of the stable releases before latest, newest first
    downloads_week: int | None
    repo: str  # https://github.com/owner/name, "" when not on GitHub
    stars: int | None
    open_issues: int | None
    scorecard: float | None
    pushed: str  # YYYY-MM-DD of the repo's last push
    homepage: str
    notes_url: str  # release notes for latest, or the changelog
    notes: list[str] = field(default_factory=list)  # their first lines
    dist_tags: dict[str, str] = field(default_factory=dict)  # npm non-latest dist-tags (next, beta, canary...)
    peer_dependencies: dict[str, str] = field(default_factory=dict)  # npm peerDependencies on latest


def _get(url: str, **kw) -> httpx.Response:
    return httpx.get(url, timeout=15, follow_redirects=True, **kw)


def _date(ts: str) -> str:
    return ts[:10] if ts else ""


# --- which package -----------------------------------------------------------------------


def _deps_package(system: str, name: str) -> dict | None:
    r = _get(f"{DEPS}/systems/{system}/packages/{quote(name, safe='')}")
    if r.status_code == 404:
        return None
    return r.raise_for_status().json()


_GH_SLUG_RE = re.compile(r"^(?:(?:gh|github):|https?://(?:www\.)?github\.com/)?([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?$")


def _github_slug(query: str) -> str | None:
    """Parse `owner/repo`, `gh:owner/repo`, or a github.com URL (never matches `@scope/pkg`)."""
    s = query.strip()
    if s.startswith(("@", "npm:", "pypi:")):
        return None
    if "/" not in s:
        return None
    if m := _GH_SLUG_RE.match(s):
        return f"{m.group(1)}/{m.group(2)}"
    return None


def systems_for(query: str) -> list[tuple[str, str]]:
    """(system, name) pairs to look up: `npm:x`/`pypi:x` pin one; `@scope/x` is npm;
    `owner/repo` / `gh:owner/repo` / github.com URL is GitHub; a name in this repo's lockfile
    goes to that ecosystem; else both npm and PyPI are tried."""
    for s in SYSTEMS:
        if query.startswith(f"{s}:"):
            return [(s, query.removeprefix(f"{s}:"))]
    if query.startswith("@"):
        return [("npm", query)]
    if slug := _github_slug(query):
        return [("github", slug)]
    here = [s for s in SYSTEMS if locked_version(s, query)]
    return [(s, query) for s in (here or SYSTEMS)]


# --- versions ----------------------------------------------------------------------------


def _stable(system: str, v: str) -> bool:
    if system == "npm":
        return "-" not in v
    try:
        return not Version(v).is_prerelease
    except InvalidVersion:
        return False


def _vkey(system: str, v: str):
    if system == "pypi":
        return Version(v)
    return tuple(int(p) for p in re.findall(r"\d+", v.split("-")[0]))


def _registry_latest(system: str, name: str) -> tuple[str, str, dict]:
    """The registry's own latest version, its upload time (PyPI only; npm's abbreviated doc has
    none), and extras (PyPI project_urls; npm repository directory, dist_tags, peer_dependencies)."""
    if system == "pypi":
        d = _get(f"https://pypi.org/pypi/{name}/json").raise_for_status().json()
        info = d["info"]
        files = (d.get("releases") or {}).get(info["version"]) or [{}]
        return info["version"], files[0].get("upload_time_iso_8601", ""), info.get("project_urls") or {}
    enc = name.replace("/", "%2F")
    r = _get(
        f"https://registry.npmjs.org/{enc}",
        headers={"Accept": "application/vnd.npm.install-v1+json"},
    )
    if r.status_code == 200:
        doc = r.json()
        tags = doc.get("dist-tags") or {}
        latest = tags.get("latest") or ""
        if latest:
            vmeta = (doc.get("versions") or {}).get(latest) or {}
            repo = vmeta.get("repository") or {}
            other_tags = {k: v for k, v in tags.items() if k != "latest" and v != latest}
            return latest, "", {
                "directory": repo.get("directory", "") if isinstance(repo, dict) else "",
                "dist_tags": other_tags,
                "peer_dependencies": dict(vmeta.get("peerDependencies") or {}),
            }
    d = _get(f"https://registry.npmjs.org/{enc}/latest").raise_for_status().json()
    repo = d.get("repository") or {}
    return d["version"], "", {
        "directory": repo.get("directory", "") if isinstance(repo, dict) else "",
        "peer_dependencies": dict(d.get("peerDependencies") or {}),
    }


def _downloads(system: str, name: str) -> int | None:
    try:
        if system == "npm":
            return _get(f"https://api.npmjs.org/downloads/point/last-week/{name}").json()["downloads"]
        return _get(f"https://pypistats.org/api/packages/{name.lower()}/recent").json()["data"]["last_week"]
    except Exception:
        return None  # shown as "downloads unavailable"; pypistats rate-limits


# --- the lockfile ------------------------------------------------------------------------


def _find_up(filename: str) -> Path | None:
    for d in [Path.cwd(), *Path.cwd().parents]:
        if (d / filename).is_file():
            return d / filename
    return None


def _norm_py(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _pnpm_locked(text: str, name: str) -> str:
    """Extract a locked version from pnpm-lock.yaml (v6–v9) without a YAML dependency."""
    esc = re.escape(name)
    # importers / root dependencies block:
    #   'svelte':
    #     specifier: ^5.0.0
    #     version: 5.12.0(...)
    m = re.search(
        rf"(?m)^[ \t]+['\"]?{esc}['\"]?:\s*\n(?:[ \t]+specifier:.*\n)?[ \t]+version:\s*['\"]?([^'\"\s(]+)",
        text,
    )
    if m:
        return m.group(1)
    # Fallback: packages section (`  svelte@5.12.0:` or `  '/svelte@5.12.0':`)
    m2 = re.search(rf"(?m)^[ \t]+['\"]?/?{esc}@([^'\"\s(:]+)", text)
    return m2.group(1) if m2 else ""


def _bun_locked(text: str, name: str) -> str:
    """Extract a locked version from Bun's JSONC `bun.lock`."""
    cleaned = re.sub(r",(\s*[}\]])", r"\1", text)
    try:
        data = json.loads(cleaned)
    except ValueError:
        return ""
    entry = (data.get("packages") or {}).get(name)
    if isinstance(entry, list) and entry and isinstance(entry[0], str):
        # Format: "<name>@<version>" (scoped packages have leading @, so rsplit once)
        _, _, ver = entry[0].rpartition("@")
        return ver
    return ""


def locked_version(system: str, name: str) -> str:
    """The version this repo (cwd or a parent) locks, from uv.lock, package-lock.json,
    pnpm-lock.yaml, or bun.lock."""
    if system == "pypi":
        lock = _find_up("uv.lock")
        if lock:
            for p in tomllib.loads(lock.read_text()).get("package", []):
                if _norm_py(p["name"]) == _norm_py(name):
                    return p.get("version", "")
        return ""
    if system != "npm":
        return ""
    if lock := _find_up("package-lock.json"):
        return (json.loads(lock.read_text()).get("packages", {}).get(f"node_modules/{name}") or {}).get("version", "")
    if lock := _find_up("pnpm-lock.yaml"):
        return _pnpm_locked(lock.read_text(), name)
    if lock := _find_up("bun.lock"):
        return _bun_locked(lock.read_text(), name)
    return ""


# --- deps.dev version detail -------------------------------------------------------------


def _version(system: str, name: str, v: str) -> dict:
    r = _get(f"{DEPS}/systems/{system}/packages/{quote(name, safe='')}/versions/{quote(v, safe='')}")
    return {} if r.status_code == 404 else r.raise_for_status().json()


def _project(repo: str) -> dict:
    """deps.dev's stars and issues for a repo; it doesn't know every repo a package names."""
    r = _get(f"{DEPS}/projects/{quote(repo.removeprefix('https://'), safe='')}")
    return {} if r.status_code == 404 else r.raise_for_status().json()


def _advisories(keys: list[dict]) -> list[Advisory]:
    def one(k):
        a = _get(f"{DEPS}/advisories/{k['id']}").raise_for_status().json()
        return Advisory(k["id"], a.get("title", ""), a.get("cvss3Score"), a.get("url", ""))

    with ThreadPoolExecutor() as pool:
        found = list(pool.map(one, keys))
    return sorted(found, key=lambda a: -(a.cvss or 0))


# --- GitHub ------------------------------------------------------------------------------


@lru_cache(maxsize=1)
def _gh_headers() -> dict:
    """Use a token when there is one: unauthenticated GitHub allows 60 calls an hour."""
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if not token and shutil.which("gh"):
        out = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, check=False)
        token = out.stdout.strip()
    return {"Authorization": f"Bearer {token}"} if token else {}


def _repo(links: list[dict], related: list[dict]) -> str:
    for p in related:
        pid = p["projectKey"]["id"]
        if pid.startswith("github.com/"):
            return f"https://{pid}"
    for link in links:
        if m := re.search(r"github\.com/([\w.-]+)/([\w.-]+?)(?:\.git)?(?:[/#]|$)", link["url"]):
            return f"https://github.com/{m[1]}/{m[2]}"
    return ""


def _head(text: str, n: int = NOTES_LINES) -> list[str]:
    text = re.sub(r"<!--.*?-->", "", text, flags=re.DOTALL)  # generator stamps
    return [line.rstrip() for line in text.splitlines() if line.strip()][:n]


def _release_notes(repo: str, name: str, version: str) -> tuple[str, list[str]]:
    """The GitHub release for `version` (tags v1.2, 1.2, name@1.2, name-v1.2) among the 30 newest,
    in one call: link + first lines."""
    slug = repo.removeprefix("https://github.com/")
    r = _get(f"https://api.github.com/repos/{slug}/releases?per_page=30", headers=_gh_headers())
    if r.status_code != 200:
        return "", []
    tags = [f"v{version}", version, f"{name}@{version}", f"{name}@v{version}", f"{name}-v{version}"]
    by_tag = {rel["tag_name"]: rel for rel in r.json()}
    rel = next((by_tag[t] for t in tags if t in by_tag), None)
    return (rel["html_url"], _head(rel.get("body") or "")) if rel else ("", [])


def _changelog(repo: str, directory: str, version: str) -> tuple[str, list[str]]:
    """CHANGELOG.md in the package's folder or the repo root: link + the lines under `version`."""
    slug = repo.removeprefix("https://github.com/")
    for path in [
        f"{directory}/CHANGELOG.md" if directory else "",
        "CHANGELOG.md",
        "CHANGES.md",
        "HISTORY.md",
    ]:
        if not path:
            continue
        r = _get(f"https://raw.githubusercontent.com/{slug}/HEAD/{path}")
        if r.status_code != 200:
            continue
        url = f"{repo}/blob/HEAD/{path}"
        lines = r.text.splitlines()
        heading = re.compile(rf"(?<![\d.]){re.escape(version)}(?!\.?\d)")  # 2.0.0 must not match 12.0.0
        at = next((i for i, line in enumerate(lines) if line.startswith("#") and heading.search(line)), None)
        if at is None:
            return url, []
        section = []
        for line in lines[at + 1 :]:
            if line.startswith("#") and re.match(r"#+\s*\[?v?\d", line):
                break
            section.append(line)
        return url, _head("\n".join(section))
    return "", []


def _github(repo: str) -> str:
    """The repo's last push, YYYY-MM-DD."""
    r = _get(
        f"https://api.github.com/repos/{repo.removeprefix('https://github.com/')}",
        headers=_gh_headers(),
    )
    return _date(r.json().get("pushed_at") or "") if r.status_code == 200 else ""


# --- the lookup --------------------------------------------------------------------------


def _one_github(slug: str, *, notes: bool) -> PkgInfo:
    """Direct GitHub repo lookup for frameworks/harnesses not on npm or PyPI."""
    repo_url = f"https://github.com/{slug}"
    headers = _gh_headers()
    with ThreadPoolExecutor() as pool:
        repo_f = pool.submit(_get, f"https://api.github.com/repos/{slug}", headers=headers)
        rels_f = pool.submit(_get, f"https://api.github.com/repos/{slug}/releases?per_page=30", headers=headers)
        proj_f = pool.submit(_project, repo_url)
        repo_r = repo_f.result()
        if repo_r.status_code == 404:
            raise LookupError(f"no GitHub repository {slug!r}")
        meta = repo_r.raise_for_status().json()
        rels_r = rels_f.result()
        rels = rels_r.json() if rels_r.status_code == 200 and isinstance(rels_r.json(), list) else []
        project = proj_f.result()

    stable_rels = [r for r in rels if not r.get("draft") and not r.get("prerelease")]
    top_rel = stable_rels[0] if stable_rels else (rels[0] if rels else None)
    year_ago = (datetime.now(UTC) - timedelta(days=365)).strftime("%Y-%m-%dT%H:%M:%S")
    lic = (meta.get("license") or {}).get("spdx_id") or ""
    licenses = [lic] if lic and lic != "NOASSERTION" else []
    notes_url = top_rel.get("html_url", "") if top_rel else ""
    head = _head(top_rel.get("body") or "") if (top_rel and notes) else []
    return PkgInfo(
        system="github",
        name=meta.get("full_name") or slug,
        latest=(top_rel.get("tag_name") or "—") if top_rel else "—",
        released=_date((top_rel.get("published_at") or top_rel.get("created_at") or "") if top_rel else ""),
        floor_pick="",
        locked="",
        locked_advisories=[],
        advisories=[],
        description=(meta.get("description") or "").strip(),
        licenses=licenses,
        deprecated="archived" if meta.get("archived") else "",
        provenance=False,
        releases_1y=sum(1 for r in stable_rels if (r.get("published_at") or "") >= year_ago),
        recent=[(r.get("tag_name") or "", _date(r.get("published_at") or "")) for r in stable_rels[1:5]],
        downloads_week=None,
        repo=repo_url,
        stars=meta.get("stargazers_count"),
        open_issues=meta.get("open_issues_count"),
        scorecard=(project.get("scorecard") or {}).get("overallScore"),
        pushed=_date(meta.get("pushed_at") or ""),
        homepage=(meta.get("homepage") or "").strip(),
        notes_url=notes_url,
        notes=head,
    )


def info(query: str, *, notes: bool = True) -> list[PkgInfo]:
    """Every ecosystem where `query` exists (usually one). Accepts npm, PyPI, or GitHub `owner/repo`.
    Raises LookupError when none."""
    targets = systems_for(query)
    if len(targets) == 1 and targets[0][0] == "github":
        return [_one_github(targets[0][1], notes=notes)]
    found = [(s, n, p) for s, n in targets if (p := _deps_package(s, n))]
    if not found:
        raise LookupError(f"no npm or PyPI package named {query!r}")
    return [_one(s, n, p, notes=notes) for s, n, p in found]


def _one(system: str, name: str, pkg: dict, *, notes: bool) -> PkgInfo:
    versions = {v["versionKey"]["version"]: v.get("publishedAt", "") for v in pkg["versions"]}  # full UTC times
    stable = sorted(
        (v for v in versions if _stable(system, v)),
        key=lambda v: _vkey(system, v),
        reverse=True,
    )
    locked = locked_version(system, name)

    with ThreadPoolExecutor() as pool:
        reg = pool.submit(_registry_latest, system, name)
        dl = pool.submit(_downloads, system, name)
        latest, reg_time, extra = reg.result()
        cur = pool.submit(_version, system, name, latest)
        old = pool.submit(_version, system, name, locked) if locked and locked != latest else None
        detail = cur.result()
        repo = _repo(detail.get("links", []), detail.get("relatedProjects", []))
        proj = pool.submit(_project, repo) if repo else None
        pushed = pool.submit(_github, repo) if repo else None
        rel = pool.submit(_release_notes, repo, name, latest) if repo and notes else None
        adv = pool.submit(_advisories, detail.get("advisoryKeys", []))
        old_adv = pool.submit(lambda: _advisories(old.result().get("advisoryKeys", []))) if old else None
        project = proj.result() if proj else {}
        notes_url, head = rel.result() if rel else ("", [])
        if repo and notes and not head:
            cl_url, cl_head = _changelog(repo, extra.get("directory", ""), latest)
            notes_url, head = (cl_url, cl_head) if cl_url else (notes_url, head)
        if not notes_url:
            notes_url = next(
                (u for k, u in extra.items() if k.lower() in ("changelog", "changes", "release notes")),
                "",
            )

    # Below the registry's latest only: a stable 5.0 on another dist-tag isn't what npm picks.
    older = [v for v in stable if _vkey(system, v) < _vkey(system, latest)]
    # Timestamps, not dates: uv's "1 day" is 24 hours. ISO UTC strings compare in time order.
    now = datetime.now(UTC)
    cutoff = (now - timedelta(days=FLOOR_DAYS)).strftime("%Y-%m-%dT%H:%M:%S")
    year_ago = (now - timedelta(days=365)).strftime("%Y-%m-%dT%H:%M:%S")
    released = versions.get(latest) or reg_time
    floor_pick = ""
    if not released or released > cutoff:  # unknown date = too new for deps.dev to have it
        floor_pick = next((v for v in older if versions[v] and versions[v] <= cutoff), "")
    homepage = next(
        (link["url"] for link in detail.get("links", []) if link["label"] == "HOMEPAGE"),
        "",
    )
    return PkgInfo(
        system=system,
        name=name,
        latest=latest,
        released=_date(released),
        floor_pick=floor_pick,
        locked=locked,
        locked_advisories=(old_adv.result() if old_adv else adv.result()) if locked else [],
        advisories=adv.result(),
        description=project.get("description", ""),
        licenses=detail.get("licenses", []),
        deprecated=detail.get("deprecatedReason", "") if detail.get("isDeprecated") else "",
        provenance=any(a.get("verified") for a in detail.get("attestations", [])),
        releases_1y=sum(1 for v in stable if versions[v] >= year_ago),
        recent=[(v, _date(versions[v])) for v in older][:4],
        downloads_week=dl.result(),
        repo=repo,
        stars=project.get("starsCount"),
        open_issues=project.get("openIssuesCount"),
        scorecard=(project.get("scorecard") or {}).get("overallScore"),
        pushed=pushed.result() if pushed else "",
        homepage=homepage,
        notes_url=notes_url,
        notes=head,
        dist_tags=extra.get("dist_tags") or {},
        peer_dependencies=extra.get("peer_dependencies") or {},
    )
