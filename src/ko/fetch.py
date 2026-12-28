"""URL → clean markdown. The universal "thing → text" command, local and free
except X posts and scanned PDFs (OCR).

Deterministic routing, no LLM:
- X post links (x.com/…/status/…) → the X API, with what the post quotes (~$0.015 a post); the
  site serves a script-less caller only a "enable JavaScript" page
- arxiv.org/abs|pdf links → arxiv2md (LaTeX-source markdown beats any PDF parse — measured)
- reddit thread → the same path on a public mirror, trying a ladder in order
  (safereddit.com → reddit.synth.download); direct reddit fetching fails every
  method we tried (see the field-verified list in the reddit branch) and mirrors
  churn, so the ladder is config-swappable (`[fetch] reddit_mirrors`); if every
  mirror is dead/empty we recover via Wayback of the ORIGINAL url
- wikipedia.org/wiki/<Title> → MediaWiki's own plaintext extract API, not trafilatura:
  the generic HTML path round-trips every wikilink as a full markdown link, ~4x the
  tokens for the same read (measured: BYD Auto, 81k vs 24k); the extract API returns
  clean prose with `== Section ==` headers but NO links at all (confirmed empty on
  Cobra) and no infobox table — a real trade for anything that follows links or wants
  the infobox's structured facts; the old link-preserving markdown is still one call
  away, unrouted (`_extract(httpx.get(url).text, url)`), just not the wiki default
- PDF (by extension or content-type) → download to ~/Downloads (where I'd look
  for it), parse via liteparse; `save=False` parses from temp and discards
- a page with a markdown version (its `<link rel="alternate">`, else `<page>.md`, the llms.txt
  convention) → that, as the site wrote it; no standard exists, so every answer is checked
- Substack (any domain) → the generic path, minus reader comments, which it prints unmarked
- everything else → trafilatura extraction (best-in-benchmark boilerplate removal)
- when the free live fetch fails, the rescuers run IN PARALLEL and the most-preferred
  one that succeeds wins (`_rescue`):
  - refused (401/403/429), a bot challenge, or 200-but-empty (paywall) → a real browser
    (agent-browser, if installed — clears JS challenges, renders SPAs), Exa contents (paid,
    if EXA_API_KEY is set), archive.today (JS-rendered capture, good on hard paywalls),
    Wayback — in that order of preference
  - dead link (404/5xx/timeout) → Wayback (the page is gone, archive it), then Exa
- results cache locally for `[fetch] cache_hours` (default 1); `fresh=True` skips it

The live fetch sends the header bundle a browser sends on a top-level navigation
(Sec-Fetch-*, et al) — a Cloudflare-class wall 403s on their absence, not on the
User-Agent, so ours stays our own. See BROWSER for what that does and doesn't claim.

Force a source: `archive=True` (Wayback), `archive_is=True` (archive.today).
Wayback notes: availability API picks the snapshot; the `id_` URL suffix is
mandatory (raw HTML without archive toolbar/rewritten links). ~60 req/min limit.
archive.today gates datacenter IPs behind a CAPTCHA — best-effort, residential-only.
"""

from __future__ import annotations

import fcntl
import hashlib
import ipaddress
import json
import os
import queue
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import warnings
from dataclasses import asdict, dataclass
from html import unescape
from pathlib import Path
from urllib.parse import unquote

import httpx2 as httpx

# trafilatura eagerly imports `trafilatura.downloads` → `urllib3.contrib.socks`, which warns on
# stderr whenever PySocks isn't installed (even though ko only uses trafilatura.extract, never
# its downloader; our own HTTP goes through httpx2).
with warnings.catch_warnings():
    warnings.filterwarnings("ignore", message="SOCKS support in urllib3")
    import trafilatura
from lxml.etree import SubElement

from . import arxiv as arxiv_mod
from . import config
from . import doc as doc_mod
from . import x as x_mod
from . import yt as yt_mod
from .dirs import cache_dir

DOWNLOADS = Path.home() / "Downloads"
_MARKDOWN_MIN_CHARS = 100
UA = {"User-Agent": "kotools/0.1 (+https://github.com/khalido/kotools)"}
# Bot walls (Cloudflare and friends) don't ask "are you Chrome" — they ask whether the
# request carries the header bundle a click-initiated top-level GET sends, chiefly the
# Sec-Fetch-* family. Measured on drive.com.au 2026-08-19: our own UA + these = 200; that
# same UA without them = 403; a spoofed Chrome UA *without* them still 403 (claiming Chrome
# while sending nothing Chrome sends looks worse, not better); and dropping Sec-Fetch-User
# alone re-breaks it, three paired rounds out of three. So we keep our real UA and send the
# bundle. `Sec-Fetch-User: ?1` does assert a click nobody made — the one false byte here,
# and the load-bearing one. `Sec-Fetch-Site: none` likewise goes stale across redirects (a
# browser flips it to same-origin/cross-site; httpx replays ours verbatim) — harmless so
# far. When walls start pairing this with UA or TLS fingerprints the bundle stops working,
# and the successor is the 403 → archive.today rung below, not a better disguise.
BROWSER = UA | {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-AU,en;q=0.9",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
    "Upgrade-Insecure-Requests": "1",
}
# Gone, not refused: the page isn't there, so only an archive can have it.
_GONE_STATUS = frozenset({404, 410})
# Archives are fallbacks, run in parallel with the other rescuers: one slow archive mirror
# must not hold a fetch for 30 s (it did — stackoverflow took 60 s+ to fail).
_ARCHIVE_TIMEOUT = 10
_RESCUE_DEADLINE = 25  # seconds for the whole parallel rescue; the best answer so far wins

# /abs and /html → arxiv2md (LaTeX/HTML markdown beats a PDF parse — when it renders).
# /pdf is deliberately excluded: those fall through to the PDF download path (full text),
# because arxiv2md only scrapes the abstract page and returns a near-empty scaffold for
# papers with no HTML render.
_ARXIV_RE = re.compile(r"arxiv\.org/(?:abs|html)/(\d{4}\.\d{4,5})(?:v\d+)?")
# Below this, arxiv2md's output is just a scaffold (no HTML render) → fall back to the PDF.
_ARXIV_MIN_CHARS = 2000
# DOI links (doi.org URLs, doi: prefix, or a bare DOI) — publisher landing pages 403
# or extract to nothing, so resolve the open-access copy via OpenAlex first.
# GitHub URLs: blob → raw.githubusercontent.com; repo root / releases → GitHub API markdown.
_GH_BLOB_RE = re.compile(
    r"^https?://(?:www\.)?github\.com/([^/\s]+)/([^/\s]+)/blob/([^/\s]+)/(.+?)(?:[?#].*)?$",
    re.IGNORECASE,
)
_GH_REPO_RE = re.compile(
    r"^https?://(?:www\.)?github\.com/([^/\s]+)/([^/\s]+?)(?:\.git)?(?:/tree/[^/\s]+)?/?(?:[?#].*)?$",
    re.IGNORECASE,
)
_GH_RELEASE_RE = re.compile(
    r"^https?://(?:www\.)?github\.com/([^/\s]+)/([^/\s]+)/releases(?:/tag/([^/\s?#]+))?/?(?:[?#].*)?$",
    re.IGNORECASE,
)
_GH_ISSUE_RE = re.compile(
    r"^https?://(?:www\.)?github\.com/([^/\s]+)/([^/\s]+)/(issues|pull)/(\d+)/?(?:[?#].*)?$",
    re.IGNORECASE,
)
_GH_RESERVED = frozenset({
    "about", "collections", "enterprise", "explore", "features", "issues", "login",
    "marketplace", "new", "notifications", "orgs", "pricing", "pulls", "search",
    "security", "settings", "signup", "sponsors", "topics", "trending", "users",
})
_DOI_RE = re.compile(r"(?:doi\.org/|doi:|^)(10\.\d{4,}/[^\s?#]+)", re.IGNORECASE)
# YouTube URLs — routed to the transcript path. We check the domain early and deterministically.
# Deliberately fails loud (no trafilatura fallback) when no transcript exists — the description
# page is less useful than an honest error.
_YT_RE = re.compile(
    r"(?:https?://)?(?:www\.)?"
    r"(?:youtube\.com/(?:watch|shorts|live|embed|v/)|youtu\.be/)"
)
# A schemeless web address (`example.com`, `news.ycombinator.com/item?id=1`): dotted host, letter TLD.
_BARE_HOST_RE = re.compile(r"[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,}(?::\d+)?(?:[/?#]|$)", re.IGNORECASE)
# Reddit web hosts we rewrite to the mirror. NOT redd.it short links or /s/ share links:
# both need a redirect resolve against reddit (which is exactly what fails), so they fall
# through to the normal path instead.
_REDDIT_HOSTS = frozenset(
    {"reddit.com", "www.reddit.com", "old.reddit.com", "np.reddit.com", "m.reddit.com"}
)
# The mirror ladder, in try-order. A snapshot, not a promise — probed against a live
# thread 2026-08-31: safereddit.com (a public redlib instance — reddit re-served as
# plain readable HTML, extracts cleanly; the ONLY one alive of 9 probed: catsarch 403s
# us, perennialte is shut down, bloat.cat serves a challenge page, privacydev times
# out) → reddit.synth.download (the spine until that day; 502 then, worked 2026-08 —
# second for when it's back). Instance churn IS the recurring failure mode, so the
# ladder is swappable without a release: `[fetch] reddit_mirrors = "h1,h2"` in
# config.toml or KO_REDDIT_MIRRORS (comma-separated hosts, first wins).
_BAKED_REDDIT_MIRRORS = ("safereddit.com", "reddit.synth.download")


# A "page" that is really a bot check. Only short pages count: an article can mention captchas.
_WALL_PHRASES = (
    "not a robot", "are you a robot", "verify you are human", "verify you are a human",
    "checking your browser", "just a moment", "enable javascript and cookies", "unusual traffic",
    "press & hold", "press and hold", "attention required", "access denied", "captcha",
    "you have been blocked", "prevent this in the future",  # archive.today's reCAPTCHA page
    "security checkpoint",  # Vercel's bot check (exa.ai, 2026-12-10)
    "verifying your browser",  # OpenReview, 2026-12-16
    "there was a problem providing the content you requested",  # ScienceDirect, 2026-12-16
)
_WALL_MAX_CHARS = 1500


def _walled(text: str) -> bool:
    low = text.lower()
    return len(text) < _WALL_MAX_CHARS and any(p in low for p in _WALL_PHRASES)


class _WrongSubreddit(LookupError):
    """The thread exists, in another subreddit: a wrong URL, not a dead mirror."""


def _reddit_check(html: str, url: str) -> None:
    """A thread URL must come back as that thread. A mirror shown an id that lives in another
    subreddit serves that thread instead (r/LocalLLaMA/comments/1ft0000 gave r/Line6Helix), so
    match `/r/<sub>/comments/<id>` in the page; raise naming the real subreddit when it differs."""
    m = re.search(r"/r/([^/]+)/comments/([a-z0-9]+)", httpx.URL(url).path, re.IGNORECASE)
    if not m:
        return  # a subreddit or user page, not a thread
    sub, post = m.groups()
    found = re.findall(rf"/r/([A-Za-z0-9_]+)/comments/{post}\b", html, re.IGNORECASE)
    if any(f.lower() == sub.lower() for f in found):
        return
    if found:
        raise _WrongSubreddit(f"reddit thread {post} is in r/{found[0]}, not r/{sub} — check the URL")
    raise LookupError(f"the mirror page doesn't show thread {post}")


def _reddit_mirror_hosts() -> tuple[str, ...]:
    raw = config.setting("KO_REDDIT_MIRRORS", "fetch", "reddit_mirrors", "")
    hosts = tuple(h.strip().lower() for h in raw.split(",") if h.strip())
    return hosts or _BAKED_REDDIT_MIRRORS


def _reddit_mirrors(url: str) -> list[str] | None:
    """A reddit thread URL → the same path/query on each mirror host, ladder order,
    else None (any non-reddit url is returned unchanged by the caller). Straight host
    swap per mirror. Skips redd.it short links and /s/ share links, which need reddit's
    own redirect to resolve — the very thing that fails — so they take the normal path."""
    try:
        u = httpx.URL(url)
    except httpx.InvalidURL:
        return None
    if u.host.lower() not in _REDDIT_HOSTS:
        return None
    if re.match(r"^/r/[^/]+/s/", u.path, re.IGNORECASE):  # /r/<sub>/s/<code> share link
        return None
    return [str(u.copy_with(host=h)) for h in _reddit_mirror_hosts()]


# The common ENGLISH namespaces only — "X talk:" variants and non-English prefixes
# (Discussion:, Diskussion:) slip through to the extract API, where extracts still work,
# just with the links-stripped trade. An exhaustive guard needs a per-language table.
_WIKIPEDIA_NAMESPACES = (
    "File:", "Category:", "Talk:", "User:", "Wikipedia:",
    "Template:", "Portal:", "Help:", "Draft:", "Module:", "Special:",
)
# Language subdomains run 2-12 chars with hyphens: en, simple, nds-nl, zh-min-nan.
_WIKIPEDIA_LANG_RE = re.compile(r"[a-z][a-z-]{0,10}[a-z]")


def _wikipedia_ref(url: str) -> tuple[str, str] | None:
    """(lang, raw_title) when the URL's HOST is a wikipedia article host — `<lang>.wikipedia.org`
    or mobile `<lang>.m.wikipedia.org` — and the path is /wiki/<Title>; else None. Host-parsed,
    not regexed over the whole URL: the old `[a-z]{2,3}` regex captured the TAIL of longer
    subdomains (nds-nl → the Dutch article, silently wrong) and, unanchored, hijacked any URL
    merely *containing* a wikipedia URL (example.com/r?u=en.wikipedia.org/wiki/Dog)."""
    try:
        u = httpx.URL(url if "://" in url else f"https://{url}")
    except httpx.InvalidURL:
        return None
    labels = u.host.lower().split(".")
    if labels[-2:] != ["wikipedia", "org"]:
        return None
    labels = labels[:-2]
    if labels and labels[-1] == "m":  # mobile share URLs: en.m.wikipedia.org
        labels = labels[:-1]
    if len(labels) != 1 or labels[0] == "www" or not _WIKIPEDIA_LANG_RE.fullmatch(labels[0]):
        return None
    if not u.path.startswith("/wiki/"):
        return None
    title = u.path[len("/wiki/") :]
    return (labels[0], title) if title else None


@dataclass
class Fetched:
    text: str
    source: str  # "live" | "browser" | "exa" | "archive.is" | "wayback" | "pdf" | "arxiv" | …
    note: str = ""  # human context for stderr: saved path, wayback timestamp
    title: str = ""
    warning: str = ""  # the text may not be the document that was asked for

    @property
    def detail(self) -> str:
        return " · ".join(b for b in (self.note, self.warning) if b)

    @property
    def paid_note(self) -> str:
        """The note when the page itself cost money, for callers that don't print every note."""
        return self.note if self.source in ("x", "exa") else ""


RETRACTED = "RETRACTED: the journal has withdrawn this paper"


class FetchError(config.KoError):
    """A URL that gave no text, and a `code` a caller can branch on without reading the message."""

    def __init__(self, message: str, code: str = "error"):
        super().__init__(message, code=code)


def _html_title(html: str) -> str:
    head = re.split(r"</head>", html[:200_000], maxsplit=1, flags=re.IGNORECASE)[0]  # not an <svg>'s
    m = re.search(r"<title\b[^>]*>(.*?)</title>", head, re.IGNORECASE | re.DOTALL)
    return " ".join(unescape(m[1]).split()) if m else ""


def _text_title(text: str) -> str:
    """A title from the text itself: YAML frontmatter's, else the first heading."""
    if (front := re.match(r"---\n(.*?)\n---", text, re.DOTALL)) and (
        m := re.search(r"^title:\s*[\"']?(.+?)[\"']?\s*$", front[1], re.MULTILINE)
    ):
        return m[1]
    m = re.search(r"^#{1,2}\s+(.+)$", text[:5000], re.MULTILINE)
    return re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", m[1]).strip() if m else ""


def _arxiv_id(url: str) -> str | None:
    m = _ARXIV_RE.search(url)
    return m.group(1) if m else None


# The common ENGLISH namespaces only — "X talk:" variants and non-English prefixes


def _wikipedia_extract(lang: str, title: str) -> str | None:
    """MediaWiki's plaintext extract for one article title, or None on a missing/empty page
    (redirects resolve server-side via `redirects=1`) — either way the caller falls through
    to the generic path rather than erroring, since the URL was a real webpage regardless."""
    try:
        resp = httpx.get(
            f"https://{lang}.wikipedia.org/w/api.php",
            params={
                "action": "query",
                "prop": "extracts",
                "explaintext": 1,
                "redirects": 1,
                "titles": title,
                "format": "json",
            },
            headers=UA,
            timeout=30,
        )
        resp.raise_for_status()
        page = next(iter(resp.json()["query"]["pages"].values()))
    except (httpx.HTTPError, KeyError, ValueError, StopIteration):
        return None
    return page.get("extract") or None


def _pdf_name(url: str) -> str:
    stem = Path(httpx.URL(url).path).name or "download"
    stem = re.sub(r"[^A-Za-z0-9._-]", "_", stem)
    return stem if stem.lower().endswith(".pdf") else f"{stem}.pdf"


_CODE_LANG_RE = re.compile(r"^[\w+#.-]+$")


def _code_lang(pre) -> str | None:
    """Language hint for a `<pre>` block (Prism/Highlight.js `language-*`/`lang-*`, Shiki/Starlight
    `data-language`/`data-lang`, or `lang`), so rebuilding `<pre><code>` keeps trafilatura 2.4's
    fenced language tags (` ```python `)."""
    parent = pre.getparent()
    elems = [e for e in (pre.find(".//code"), pre, parent) if e is not None]
    for el in elems:
        for attr in ("data-language", "data-lang"):
            val = (el.get(attr) or "").strip()
            if val and _CODE_LANG_RE.fullmatch(val):
                return val
        for tok in (el.get("class") or "").split():
            for prefix in ("language-", "lang-"):
                if tok.startswith(prefix):
                    val = tok[len(prefix) :]
                    if val and _CODE_LANG_RE.fullmatch(val):
                        return val
    for el in (pre.find(".//code"), pre):
        if el is not None:
            val = (el.get("lang") or "").strip()
            if val and _CODE_LANG_RE.fullmatch(val):
                return val
    return None


def _code_text(pre) -> str:
    """A `<pre>`'s code with its line breaks, which some highlighters leave to `<br>` or CSS."""
    for br in pre.iter("br"):
        br.tail = "\n" + (br.tail or "")
    text = pre.text_content()
    if "\n" not in text.strip():
        line = ' or '.join(f'contains(concat(" ", @class, " "), " {c} ")' for c in ("line", "ec-line"))
        text = "\n".join(el.text_content() for el in pre.xpath(f".//*[{line}]")) or text
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text)  # lxml refuses these


def _extract(html: str, url: str) -> str | None:
    """Markdown from a page. Code blocks are rebuilt as a bare `<pre><code>` first: trafilatura
    drops many highlighters' markup as link clutter or boilerplate, so docs lose their commands.
    Any language hint is carried onto `<code>` so trafilatura 2.4 keeps fenced language tags."""
    tree = trafilatura.load_html(html)
    if tree is None:
        return None
    for comments in tree.xpath('//*[@id="substack-comments"]'):
        comments.drop_tree()  # else they follow the post unmarked, as if its author wrote them
    for pre in list(tree.iter("pre")):
        lang = _code_lang(pre)
        text = _code_text(pre)
        pre.clear(keep_tail=True)
        code = SubElement(pre, "code")
        if lang:
            code.set("class", f"language-{lang}")
        code.text = text
    return trafilatura.extract(
        tree, url=url, output_format="markdown", include_links=True, include_tables=True
    )


def _markdown_url(html: str, page: httpx.URL) -> str | None:
    """Where this page's markdown version should be: what the page says, else `<page>.md`."""
    for tag in re.findall(r"<link\b[^>]*>", html, re.IGNORECASE):
        low = tag.lower()
        href = re.search(r"""href=["']([^"']+)""", tag, re.IGNORECASE)
        if "text/markdown" in low and "alternate" in low and href:
            url = page.join(href[1])  # may be another host: Hono names its GitHub source
            return str(url) if url.scheme in ("http", "https") else None
    path = page.path.rstrip("/")
    if not path or page.query or "." in path.rsplit("/", 1)[-1]:
        return None  # a site root, a search or a file: nothing to guess from
    return str(page.copy_with(path=f"{path}.md", fragment=None))


def _markdown_version(resp: httpx.Response, extracted: str | None) -> Fetched | None:
    """The page's own markdown, if it has one. A guessed URL can answer 200 with the site's HTML
    shell or a "Page Not Found", so it must be markdown, and at least half the extracted page's
    length: real versions measured 0.67x to 2.65x on 13 docs sites (2026-11-07)."""
    url = _markdown_url(resp.text, resp.url)
    if not url:
        return None
    try:
        md = httpx.get(
            url,
            headers={**BROWSER, "Accept": "text/markdown, text/plain;q=0.9"},
            timeout=10,
            follow_redirects=True,
        )
    except (httpx.HTTPError, NotPublic):  # a hostile link costs the page's markdown, not the page
        return None
    text = md.text.strip()
    kind = md.headers.get("content-type", "").lower()
    if (
        md.status_code != 200
        or not kind.startswith(("text/markdown", "text/x-markdown", "text/plain"))
        or text[:15].lower().startswith(("<!doctype", "<html"))
        or len(text) < max(_MARKDOWN_MIN_CHARS, len(extracted or "") // 2)
        or re.search(r"^#\s.*\b(not found|404)\b", text[:200], re.IGNORECASE | re.MULTILINE)
    ):
        return None
    return Fetched(
        text=text, source="live", note=f"the page's markdown version: {url}", title=_html_title(resp.text)
    )


# Under this a live page gets a warning, not an error: a paper's landing page was 1,300 characters
# and a JavaScript app's shell 170, but a real article can be as short (2026-12-16).
_SHORT_PAGE_CHARS = 1500
_MAX_PDF_LINKS = 5


def _pdf_links(html: str, page: httpx.URL) -> list[str]:
    """PDFs a page points to: its `citation_pdf_url` tags (publishers), then its links."""
    tree = trafilatura.load_html(html)
    if tree is None:
        return []
    named = tree.xpath('//meta[@name="citation_pdf_url"]/@content')  # no need for a .pdf ending
    urls = []
    for href in [*named, *tree.xpath("//a/@href")]:
        try:
            url = page.join(href.strip())
        except httpx.InvalidURL:
            continue
        if url.copy_with(fragment=None) == page.copy_with(fragment=None):  # an empty tag, or `#pdf`
            continue
        if url.scheme in ("http", "https") and (href in named or url.path.lower().endswith(".pdf")):
            urls.append(str(url.copy_with(fragment=None)))
    return list(dict.fromkeys(urls))


# schema.org's flag, which publishers set for search engines. Some set it and send the whole text
# anyway (metered sites), so the warning says "may".
_PAID_RE = re.compile(r'"isAccessibleForFree"\s*:\s*"?false\b', re.IGNORECASE)
PAID = "paid article: this may be only the free preview"


def _paid(html: str) -> str:
    """The warning for a page its publisher marks as not free, else "". Any one script can say so."""
    scripts = re.findall(r"<script\b[^>]*ld\+json[^>]*>(.*?)</script>", html, re.IGNORECASE | re.DOTALL)
    return PAID if any(map(_marks_paid, scripts)) else ""


def _marks_paid(script: str) -> bool:
    """Whether one JSON-LD script says "not free". Its outermost flag wins: a free article can hold a
    paid part (Wired), and some pages flag only the part (MIT Tech Review)."""

    def flat(data) -> list[dict]:  # a list or an `@graph` is packaging, not a level
        if isinstance(data, list):
            return [n for item in data for n in flat(item)]
        return [data, *flat(data.get("@graph"))] if isinstance(data, dict) else []

    try:
        level = flat(json.loads(script, strict=False))
    except (ValueError, RecursionError):  # not clean JSON (a CDATA wrapper, a stray comma): read the flag as text
        return bool(_PAID_RE.search(script))
    while level:
        if flags := [str(n["isAccessibleForFree"]).lower() for n in level if "isAccessibleForFree" in n]:
            return any(f.endswith("false") for f in flags)  # false, "False" or a schema.org/False link
        level = [child for n in level for key, value in n.items() if key != "@graph" for child in flat(value)]
    return False


def _warn_if_short(r: Fetched, resp: httpx.Response) -> Fetched:
    if len(r.text) < _SHORT_PAGE_CHARS and not r.warning:  # a paid preview is already explained
        r.warning = "short page: it may be a landing page, or need JavaScript"
        if pdfs := _pdf_links(resp.text, resp.url):
            more = f" (+{len(pdfs) - _MAX_PDF_LINKS} more)" if len(pdfs) > _MAX_PDF_LINKS else ""
            r.warning += f"; it links to {', '.join(pdfs[:_MAX_PDF_LINKS])}{more}"
    return r


def _wayback(url: str, date: str | None = None) -> Fetched:
    # query built by hand: the availability API chokes on a percent-encoded
    # url= param (httpx encodes, curl doesn't — verified 2026-06-13)
    query = f"url={url}" + (f"&timestamp={date}" if date else "")
    avail = httpx.get(
        f"https://archive.org/wayback/available?{query}", headers=UA, timeout=_ARCHIVE_TIMEOUT
    )
    avail.raise_for_status()
    closest = (avail.json().get("archived_snapshots") or {}).get("closest") or {}
    if closest.get("status") != "200":
        raise RuntimeError(f"no Wayback capture for {url}")
    ts = closest["timestamp"]
    # id_ suffix = raw original HTML, no archive toolbar / rewritten links
    raw = httpx.get(
        f"https://web.archive.org/web/{ts}id_/{url}",
        headers=UA,
        timeout=20,  # a 217 KB capture took 11.8 s (2026-12-10); still inside _RESCUE_DEADLINE
        follow_redirects=True,
    )
    raw.raise_for_status()
    if raw.headers.get("x-archive-orig-cf-mitigated"):  # Wayback captured Cloudflare's challenge
        raise RuntimeError(f"the Wayback snapshot of {url} is a Cloudflare challenge, not the page")
    text = _extract(raw.text, url)
    if not text:
        raise RuntimeError(f"Wayback snapshot of {url} yielded no extractable content")
    if _walled(text):
        raise RuntimeError(f"Wayback snapshot of {url} is a bot check, not the page")
    return Fetched(text=text, source="wayback", note=f"wayback snapshot {ts}", warning=_paid(raw.text))


def _archive_is(url: str) -> Fetched:
    """Latest archive.today snapshot → extracted text. Best-effort.

    archive.is renders JavaScript at capture time, so it catches hard paywalls
    (SMH, NYT, FT) that the Wayback Machine misses. The catch: its capture pages
    sit behind a reCAPTCHA for automated clients, served as a 200 (measured
    2026-12-10 from a home connection too). So ask the captcha-free Memento
    TimeMap on the .today host first: 404 = never captured, a cheap clean answer.
    Then a captcha page (`g-recaptcha`) is "blocked", never the article.
    """
    tm = httpx.head(f"https://archive.today/timemap/{url}", headers=UA, timeout=_ARCHIVE_TIMEOUT)
    if tm.status_code == 404:
        raise RuntimeError(f"no archive.today capture for {url}")
    # /newest/ redirects through the mirror chain to the most recent capture
    resp = httpx.get(
        f"https://archive.li/newest/{url}",
        headers=UA,
        timeout=_ARCHIVE_TIMEOUT,
        follow_redirects=True,
    )
    head = resp.text[:4000].lower()  # the block page is tiny; a real capture may embed a reCAPTCHA form further down
    if resp.status_code == 429 or "g-recaptcha" in head or "captcha" in head[:2000]:
        raise RuntimeError(
            "archive.today has a capture but asked for a CAPTCHA (it does this to automated "
            "clients, home connections included)"
        )
    resp.raise_for_status()
    text = _extract(resp.text, url)
    if not text:
        raise RuntimeError(f"no archive.today capture for {url}")
    if _walled(text):  # a block page the checks above missed
        raise RuntimeError("archive.today served a block page, not the capture")
    return Fetched(
        text=text, source="archive.is", note=f"archive.today snapshot ({resp.url})"
    )


def _pdf_text(path: str | Path, url: str) -> str:
    """The PDF's text. Under `live_only` no page image goes to an OCR model, so a scan has none."""
    text = doc_mod.parse(path, ocr=False if _live_only else None)
    if _live_only and not text.strip():
        raise FetchError(f"{url}: a scanned PDF, and --live-only keeps it off the OCR model", "blocked")
    return text


def _pdf(content: bytes, url: str, save: bool) -> Fetched:
    if save:
        DOWNLOADS.mkdir(parents=True, exist_ok=True)
        path = DOWNLOADS / _pdf_name(url)
        path.write_bytes(content)
        return Fetched(text=_pdf_text(path, url), source="pdf", note=f"saved {path}")
    with tempfile.NamedTemporaryFile(suffix=".pdf") as tmp:
        tmp.write(content)
        tmp.flush()
        return Fetched(text=_pdf_text(tmp.name, url), source="pdf")


# --- rescuers: what runs when the free, deterministic live fetch didn't get the page ---

_BROWSER_SESSION = "ko-fetch"  # ko's own agent-browser session: warm between fetches, never
# the shared default one (another agent's page), and the place logins will live later
_READY_JS = (
    "document.readyState === 'complete' && "
    "!/just a moment|attention required|checking your browser|verify you are human/i.test(document.title)"
)


def _ab(*args: str, timeout: float) -> dict:
    """One agent-browser call in ko's session → its `data`, or RuntimeError with its error."""
    env = {**os.environ, "AGENT_BROWSER_SESSION": _BROWSER_SESSION}
    r = subprocess.run(
        ["agent-browser", "--json", *args], env=env, capture_output=True, text=True, timeout=timeout,
        check=False,  # failures come back as {"success": false} on stdout
    )
    try:
        out = json.loads(r.stdout)
    except ValueError:
        raise RuntimeError(f"agent-browser {args[0]}: {(r.stderr or r.stdout).strip()[:200]}") from None
    if not out.get("success"):
        raise RuntimeError(f"agent-browser {args[0]}: {out.get('error')}")
    return out.get("data") or {}


def _browser(url: str) -> Fetched:
    """Render the page in a real Chrome (agent-browser) and extract it like a live fetch. Clears
    JS bot challenges ("Just a moment…") and client-rendered pages. One shared tab, so ko
    processes take turns (a file lock) rather than navigating each other's page."""
    lock = cache_dir() / "fetch-browser.lock"
    with open(lock, "w") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        _ab("open", url, timeout=20)
        _ab("wait", "--fn", _READY_JS, "--timeout", "12000", timeout=15)
        html = _ab("eval", "document.documentElement.outerHTML", timeout=10).get("result") or ""
    text = _extract(html, url)
    if not text:
        raise RuntimeError("rendered page had no extractable content")
    if _walled(text):
        raise RuntimeError("rendered page is a bot check")
    return Fetched(text=text, source="browser", note="rendered in agent-browser", warning=_paid(html))


def _exa(url: str) -> Fetched:
    """Exa's crawler, from its own infrastructure (paid, ~$1 per 1,000 pages)."""
    from . import exa as exa_mod

    text = next(iter(exa_mod.get_contents([url]).texts.values()), "")
    if not text.strip():
        raise RuntimeError("Exa returned no text")
    return Fetched(text=text, source="exa", note="exa contents (paid)")


def _rescuers(url: str, date: str | None, dead: bool) -> list[tuple[str, object]]:
    """(name, fn) in order of preference. A dead page's truth is its archive; a walled page's
    is the live page, so a real browser comes first there."""
    wayback = ("wayback", lambda: _wayback(url, date))
    if _live_only:
        return []
    exa = [("exa", lambda: _exa(url))] if os.environ.get("EXA_API_KEY") else []
    if dead:
        return [wayback, *exa]
    browser = [("browser", lambda: _browser(url))] if shutil.which("agent-browser") and not _public_only else []
    return [*browser, *exa, ("archive.today", lambda: _archive_is(url)), wayback]


def _rescue(url: str, date: str | None, *, dead: bool, why: str, code: str = "blocked") -> Fetched:
    """Run every rescuer at once; return the most-preferred success as soon as everything
    preferred over it has failed, or the best by the deadline. Daemon threads: a hung rescuer
    is abandoned, never waited on at exit."""
    rungs = _rescuers(url, date, dead)
    results: queue.Queue = queue.Queue()
    for name, fn in rungs:
        def run(name=name, fn=fn):
            try:
                results.put((name, fn()))
            except Exception as e:  # each rung's failure is data for the final message
                results.put((name, e))

        threading.Thread(target=run, daemon=True).start()
    done: dict[str, Fetched | Exception] = {}
    deadline = time.monotonic() + _RESCUE_DEADLINE
    while True:
        for name, _ in rungs:
            if name not in done:
                break  # a more-preferred rung is still running — wait for it
            if isinstance(done[name], Fetched):
                return done[name]
        else:
            break  # every rung finished and failed
        left = deadline - time.monotonic()
        if left <= 0:
            break
        try:
            name, value = results.get(timeout=left)
        except queue.Empty:
            break
        done[name] = value
    for name, _ in rungs:  # deadline: the best that did come back
        if isinstance(done.get(name), Fetched):
            return done[name]
    tried = "; ".join(
        f"{name}: {done.get(name, 'timed out')}" for name, _ in rungs
    )
    raise FetchError(f"{url}: {why}, and no fallback got it ({tried})" if rungs else f"{url}: {why}", code)


def _cache_path(url: str, archive: bool, archive_is: bool, date: str | None) -> Path:
    key = hashlib.sha256(json.dumps([url, archive, archive_is, date]).encode()).hexdigest()[:32]
    return cache_dir() / "fetch" / f"{key}.json"


class NotPublic(FetchError):
    """A connection to a local or private address, under `public_only`. Not an `httpx` error
    and not an `OSError`, so no rung mistakes it for a dead link and tries an archive."""

    def __init__(self, message: str):
        super().__init__(message, "not_public")


# `is_global` passes these, which reach a private address through IPv6.
_TUNNELS = [ipaddress.ip_network(n) for n in ("::/96", "64:ff9b::/96", "2002::/16", "fec0::/10")]
_public_only = False
_live_only = False


def _is_public(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    ip = getattr(ip, "ipv4_mapped", None) or ip
    return ip.is_global and not ip.is_multicast and not any(ip in net for net in _TUNNELS)


def public_only() -> None:
    """From here on, this process connects only to public addresses, for a URL someone else chose
    (a model, a web page). Checked in `getaddrinfo`, so it covers every `httpx` hop and mirror, and
    a name that changes its answer, since the answer checked is the one connected to.

    Subprocesses are outside it. The browser rung is off here because Chrome would open anything;
    `arxiv2md` and `yt-dlp` only ever get their own hosts. The cache is not read either: an entry
    may be from a run without this check. Nor is a PDF saved: its name comes from the URL, and
    would replace a file of that name in ~/Downloads."""
    global _public_only
    if _public_only:
        return
    _public_only = True
    real = socket.getaddrinfo

    def checked(host, *args, **kwargs):
        answers = real(host, *args, **kwargs)
        if host is not None:
            for answer in answers:
                if not _is_public(answer[4][0]):
                    raise NotPublic(f"{host} is a local or private address ({answer[4][0]})")
        return answers

    socket.getaddrinfo = checked


def live_only() -> None:
    """From here on, a URL goes only to its own site: no browser, Exa, archive, reddit mirror or
    OpenAlex lookup, and no PDF page to an OCR model. For a link someone shared privately, which
    those services would keep. The cache isn't read: an entry may have come from an archive."""
    global _live_only
    _live_only = True


def fetch_within(seconds: float, url: str, **kwargs) -> Fetched:
    """`fetch` with a limit on the whole URL, rescue included. Daemon thread, like the rescuers: on
    a timeout it is abandoned, never waited on at exit."""
    results: queue.Queue = queue.Queue()

    def run():
        try:
            results.put(fetch(url, **kwargs))
        except Exception as e:
            results.put(e)

    threading.Thread(target=run, daemon=True).start()
    try:
        result = results.get(timeout=seconds)
    except queue.Empty:
        raise FetchError(f"{url}: no result within {seconds:g} s", "timeout") from None
    if isinstance(result, Exception):
        raise result
    return result


def fetch(
    url: str,
    archive: bool = False,
    archive_is: bool = False,
    date: str | None = None,
    save: bool = True,
    fresh: bool = False,
) -> Fetched:
    """One URL → markdown/text, routed by what it is, from the local cache when a fetch of it is
    younger than `[fetch] cache_hours` (default 1). See module docstring."""
    path = _cache_path(url, archive, archive_is, date)
    ttl = float(config.get("fetch", "cache_hours", 1)) * 3600
    if not fresh and not _public_only and not _live_only:  # an entry may be from an archive
        try:
            age = time.time() - path.stat().st_mtime
            if age < ttl:
                hit = Fetched(**json.loads(path.read_text()))
                ago = f"cached {int(age // 60)}m ago"
                hit.note = f"{ago} · {hit.note}" if hit.note else ago
                return hit
        except (OSError, ValueError, TypeError):
            pass  # no entry, or an unreadable one: fetch fresh and overwrite it
    result = _fetch(url, archive=archive, archive_is=archive_is, date=date, save=save and not _public_only)
    result.title = result.title or _text_title(result.text)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(asdict(result)))
    return result


def _fetch_github(url: str) -> Fetched | None:
    """Clean extraction for GitHub blob files, repo roots (README), and releases.
    Returns None when the URL isn't one of those shapes or GitHub API fails (falls back to HTML)."""
    if m := _GH_BLOB_RE.match(url):
        owner, repo, ref, path = m.groups()
        if owner.lower() in _GH_RESERVED:
            return None
        raw_url = f"https://raw.githubusercontent.com/{owner}/{repo}/{ref}/{path}"
        resp = httpx.get(raw_url, headers=UA, timeout=30, follow_redirects=True)
        if resp.status_code == 200:
            return Fetched(
                text=resp.text,
                source="github",
                note=f"github raw {owner}/{repo}/{path}",
                title=path.rsplit("/", 1)[-1],
            )
        return None

    from . import pkg as pkg_mod

    gh_headers = {**UA, **pkg_mod._gh_headers()}
    if m := _GH_RELEASE_RE.match(url):
        owner, repo, tag = m.groups()
        if owner.lower() in _GH_RESERVED:
            return None
        api_url = (
            f"https://api.github.com/repos/{owner}/{repo}/releases/tags/{tag}"
            if tag
            else f"https://api.github.com/repos/{owner}/{repo}/releases?per_page=5"
        )
        try:
            resp = httpx.get(api_url, headers=gh_headers, timeout=20, follow_redirects=True)
            if resp.status_code != 200:
                return None
            data = resp.json()
        except (httpx.HTTPError, ValueError):
            return None
        rels = [data] if isinstance(data, dict) else (data if isinstance(data, list) else [])
        if not rels:
            return None
        blocks = []
        for rel in rels:
            rtag = rel.get("tag_name") or ""
            rname = rel.get("name") or ""
            rdate = (rel.get("published_at") or "")[:10]
            head = f"# {rtag}" + (f" — {rname}" if rname and rname != rtag else "") + (f" ({rdate})" if rdate else "")
            body = (rel.get("body") or "").strip()
            blocks.append(f"{head}\n\n{body}" if body else head)
        return Fetched(
            text="\n\n---\n\n".join(blocks),
            source="github",
            note=f"github releases {owner}/{repo}" + (f" {tag}" if tag else ""),
            title=f"{owner}/{repo} releases",
        )

    if m := _GH_ISSUE_RE.match(url):
        owner, repo, kind, num = m.groups()
        if owner.lower() in _GH_RESERVED:
            return None
        try:
            ir = httpx.get(
                f"https://api.github.com/repos/{owner}/{repo}/issues/{num}",
                headers=gh_headers,
                timeout=20,
                follow_redirects=True,
            )
            if ir.status_code != 200:
                return None
            issue = ir.json()
            cr = httpx.get(
                f"https://api.github.com/repos/{owner}/{repo}/issues/{num}/comments?per_page=30",
                headers=gh_headers,
                timeout=20,
                follow_redirects=True,
            )
            comments = cr.json() if cr.status_code == 200 else []
        except (httpx.HTTPError, ValueError):
            return None
        title = (issue.get("title") or "").strip()
        state = issue.get("state") or ""
        author = (issue.get("user") or {}).get("login") or "?"
        created = (issue.get("created_at") or "")[:10]
        labels = ", ".join(lbl.get("name", "") for lbl in (issue.get("labels") or []) if lbl.get("name"))
        label_part = f" · [{labels}]" if labels else ""
        kind_label = "PR" if kind.lower() == "pull" or "pull_request" in issue else "Issue"
        blocks = [
            f"# {kind_label} #{num}: {title}",
            f"{owner}/{repo} · {state} · @{author} · {created}{label_part}",
        ]
        if body := (issue.get("body") or "").strip():
            blocks.append(body)
        if isinstance(comments, list) and comments:
            blocks.append("## Comments")
            for c in comments:
                cu = (c.get("user") or {}).get("login") or "?"
                cd = (c.get("created_at") or "")[:10]
                cb = (c.get("body") or "").strip()
                if cb:
                    blocks.append(f"**@{cu}** ({cd}):\n\n{cb}")
        return Fetched(
            text="\n\n".join(blocks),
            source="github",
            note=f"github {kind.lower()} {owner}/{repo}#{num}",
            title=f"{owner}/{repo}#{num}: {title}",
        )

    if m := _GH_REPO_RE.match(url):
        owner, repo = m.groups()
        if owner.lower() in _GH_RESERVED:
            return None
        try:
            meta_r = httpx.get(
                f"https://api.github.com/repos/{owner}/{repo}",
                headers=gh_headers,
                timeout=15,
                follow_redirects=True,
            )
            readme_r = httpx.get(
                f"https://api.github.com/repos/{owner}/{repo}/readme",
                headers={**gh_headers, "Accept": "application/vnd.github.raw+json"},
                timeout=20,
                follow_redirects=True,
            )
        except httpx.HTTPError:
            return None
        if readme_r.status_code != 200:
            return None
        header_lines: list[str] = []
        if meta_r.status_code == 200:
            try:
                meta = meta_r.json()
            except ValueError:
                meta = {}
            desc = (meta.get("description") or "").strip()
            stars = meta.get("stargazers_count")
            lic = (meta.get("license") or {}).get("spdx_id") or ""
            pushed = (meta.get("pushed_at") or "")[:10]
            home = (meta.get("homepage") or "").strip()
            facts = [
                f"{stars:,}★" if isinstance(stars, int) else "",
                lic if lic and lic != "NOASSERTION" else "",
                f"pushed {pushed}" if pushed else "",
                home,
            ]
            header_lines.append(f"<!-- github: {owner}/{repo} · " + " · ".join(f for f in facts if f) + " -->")
            if desc:
                header_lines.append(f"> {desc}")
        body = readme_r.text.strip()
        text = ("\n\n".join(header_lines) + "\n\n" + body) if header_lines else body
        return Fetched(
            text=text,
            source="github",
            note=f"github readme {owner}/{repo}",
            title=f"{owner}/{repo}",
        )
    return None


def _fetch(
    url: str,
    archive: bool = False,
    archive_is: bool = False,
    date: str | None = None,
    save: bool = True,
    look_up_doi: bool = True,
) -> Fetched:
    # YouTube URLs → transcript. Must be early and deterministic: no fallback to trafilatura
    # (the description page is worse than an honest error when captions are disabled).
    if _YT_RE.match(url):
        try:
            vid = yt_mod.video_id(url)
            text = yt_mod.transcript(vid)
        except yt_mod.YtError as e:
            raise FetchError(e.msg, e.code) from None
        except ValueError as e:  # yt-looking URL, no id in it
            raise FetchError(str(e), "usage") from None
        # Token count is left to the CLI banner (_fetch_banner) so every source reports it
        # the same way — don't duplicate it in the note.
        return Fetched(text=text, source="yt", note=f"youtube transcript {vid}")
    # X post links → the X API (up to $0.015 a post): the site itself serves only an "enable
    # JavaScript" page. A bare number isn't a link; --archive asks the archive, not X.
    if x_mod.post_id(url) and not url.strip().isdigit() and not (archive or archive_is):
        try:
            posts = x_mod.get(url)
        except config.MissingKeyError as e:  # one link, not the whole tool: `ko ai` carries on
            raise FetchError(str(e), "config") from None
        except config.KoError as e:
            raise FetchError(e.msg, e.code) from None
        note = f"x api · ~${posts.cost:.3f}"
        return Fetched(text=x_mod.render(posts), source="x", note=note, title=f"@{posts[0].author} on X")
    if arxiv_id := _arxiv_id(url):
        # Try HTML/ar5iv/HF markdown first (fast, LaTeX-clean); if that fails or only returns a
        # tiny scaffold, fall through to arxiv.org/pdf so --no-save / --public-only stay honoured.
        md = ""
        try:
            md = arxiv_mod.fetch(arxiv_id, fallback_pdf=False)
        except Exception:
            md = ""
        if len(md) >= _ARXIV_MIN_CHARS:
            src = arxiv_mod.last_source or "arxiv"
            return Fetched(text=md, source="arxiv", note=f"{src} {arxiv_id}")
        try:
            resp = httpx.get(
                f"https://arxiv.org/pdf/{arxiv_id}", headers=UA, timeout=30, follow_redirects=True
            )
            resp.raise_for_status()
            return _pdf(resp.content, f"https://arxiv.org/pdf/{arxiv_id}", save)
        except httpx.HTTPError:
            if md:
                return Fetched(text=md, source="arxiv", note=f"arxiv {arxiv_id} (scaffold; PDF unavailable)")
            raise FetchError(f"arXiv HTML and PDF both unavailable for {arxiv_id}", "not_found") from None
    if archive_is:
        return _archive_is(url)
    if archive:
        return _wayback(url, date)
    if gh_res := _fetch_github(url):
        return gh_res
    if look_up_doi and not _live_only and (doi_m := _DOI_RE.search(url)):
        # try the OA copy (OpenAlex = Unpaywall's data) before the publisher's landing page
        doi = doi_m.group(1)
        from . import papers as papers_mod

        r = None
        try:
            paper = papers_mod.record(doi)
            oa, retracted = paper.oa_url, paper.is_retracted
        except Exception:
            oa, retracted = "", False
        if oa and oa != url:
            try:
                r = fetch(oa, save=save)
                r.note = f"doi:{doi} → {oa}" + (f"; {r.note}" if r.note else "")
            except doc_mod.SpendLimit:
                raise  # the paper is there; a publisher's landing page isn't the answer
            except Exception:
                pass  # OA copy bot-blocked or dead → fall through to the landing page
        if retracted:
            r = r or _fetch(url, date=date, save=save, look_up_doi=False)
            if RETRACTED not in r.warning:  # an OA link can be a DOI too, already marked
                r.warning = f"{RETRACTED} · {r.warning}" if r.warning else RETRACTED
        if r:
            return r

    reddit_oauth_err: str | None = None
    if not _live_only:
        from . import reddit as reddit_mod

        if reddit_mod.parse_thread_url(url) and reddit_mod.is_configured():
            try:
                t = reddit_mod.thread(url)
                return Fetched(
                    text=reddit_mod.render_thread_md(t),
                    source="reddit",
                    note=f"reddit oauth r/{t.post.subreddit}/{t.post.id}",
                    title=t.post.title,
                )
            except reddit_mod.RedditError as e:
                if e.code == "not_found":
                    raise FetchError(e.msg, "not_found") from None
                reddit_oauth_err = e.msg

    if not _live_only and (mirrors := _reddit_mirrors(url)):
        # When REDDIT_CLIENT_ID + REDDIT_CLIENT_SECRET are set, the OAuth path above handles
        # threads directly with full comment trees. Without creds (or if OAuth hiccups), fall
        # through to the mirror ladder + Wayback of the original URL.
        for mirror in mirrors:
            try:
                resp = httpx.get(mirror, headers=BROWSER, timeout=30, follow_redirects=True)
                resp.raise_for_status()
                text = _extract(resp.text, mirror)
            except httpx.HTTPError:
                text = None
            if text:
                try:
                    _reddit_check(resp.text, url)
                except _WrongSubreddit as e:
                    raise FetchError(f"{url}: {e}", "not_found") from None
                except LookupError:
                    continue
                return Fetched(text=text, source="reddit-mirror", note=f"reddit → {mirror}")
        # Whole ladder dead/empty — someone else's infrastructure, so say so LOUDLY (a
        # silent zero-word result reads as an empty page) and recover via Wayback of the
        # ORIGINAL url.
        try:
            r = _wayback(url, date)
            r.note = f"all reddit mirrors empty → {r.note or 'wayback'}"
            return r
        except Exception as e:
            extra = f" (OAuth also failed: {reddit_oauth_err})" if reddit_oauth_err else (
                " — set REDDIT_CLIENT_ID + REDDIT_CLIENT_SECRET for official OAuth"
            )
            raise FetchError(
                f"all reddit mirrors returned no content ({', '.join(_reddit_mirror_hosts())}), "
                f"and Wayback has no capture of {url}{extra}",
                "blocked",
            ) from e

    if wiki_ref := _wikipedia_ref(url):
        lang, raw_title = wiki_ref
        title = unquote(raw_title).replace("_", " ")
        if not title.startswith(_WIKIPEDIA_NAMESPACES):
            text = _wikipedia_extract(lang, title)
            if text:
                return Fetched(text=text, source="live", note=f"wikipedia extract ({lang})")
            # missing/empty extract (rare) — fall through, the generic path still works

    # Only here, at the generic rung: schemeless YouTube links and DOIs with an OA copy route above.
    if "://" not in url:  # as a person types it: `example.com/x`, or a DOI with no OA copy
        if doi_m := _DOI_RE.match(url):
            url = f"https://doi.org/{doi_m.group(1)}"
        elif _BARE_HOST_RE.match(url):
            url = f"https://{url}"
    try:
        parsed = httpx.URL(url)
    except httpx.InvalidURL:
        parsed = None
    if parsed is None or parsed.scheme not in ("http", "https") or not parsed.host:
        # Not a web address: no archive or paid fallback can find it either.
        raise FetchError(f"{url}: not a web URL (want http(s)://… or a DOI)", "usage")
    try:
        # No `Accept: text/markdown` — we asked servers to content-negotiate markdown and
        # measured the result (2026-08-19): only 2 of 6 sites answer, and when they do it's
        # a whole-DOM dump, not an extraction (drive.com.au: 31k tokens of nav and icons vs
        # trafilatura's 4.7k of just the review). Asking for it blind still risks that; a
        # page that names its markdown version, or has `<page>.md`, is `_markdown_version`.
        resp = httpx.get(
            url,
            headers=BROWSER,
            timeout=30,
            follow_redirects=True,
        )
        resp.raise_for_status()
    except httpx.HTTPError as e:
        # 401/403/429 = refused, not gone. The page is there and a wall said no, so the
        # JS-rendered archive.today capture is the better first try — the same rung the
        # paywall path already uses (and it falls through to Wayback anyway, so this is a
        # strict superset). Everything else — 404, 5xx, timeouts — really is a dead link,
        # and Wayback is the historical archive for it.
        # Gone (404/410, or no answer at all) → its archive is the truth. Any other status is
        # a server that answered and said no — a wall (Cloudflare challenges come as 403 AND
        # 503), a rate limit, a paywall — so the page exists and the browser goes first.
        status = e.response.status_code if isinstance(e, httpx.HTTPStatusError) else None
        dead = status is None or status in _GONE_STATUS
        why = f"HTTP {status}" if status else f"unreachable ({type(e).__name__})"
        code = "network" if status is None else "not_found" if dead else "blocked"
        return _rescue(url, date, dead=dead, why=why, code=code)

    content_type = resp.headers.get("content-type", "")
    if "text/markdown" in content_type:
        # Unsolicited — we no longer ask (see above) — but a server that volunteers markdown
        # has already done the extraction, and trafilatura on a markdown body is
        # length-dependent: it returns None on short docs (measured on llmstxt.org), which
        # would send a perfectly good page down the paywall path.
        tokens = resp.headers.get("x-markdown-tokens")
        note = f"text/markdown ({tokens} tokens)" if tokens else "text/markdown"
        return Fetched(text=resp.text, source="live", note=note, title=_html_title(resp.text))
    if "application/pdf" in content_type or httpx.URL(url).path.lower().endswith(
        ".pdf"
    ):
        return _pdf(resp.content, url, save)

    text = _extract(resp.text, url)
    if md := _markdown_version(resp, text):
        md.warning = _paid(resp.text)
        return md  # published as text, so short means short
    if not text:  # 200 but empty → a paywall, or a page that renders client-side
        return _rescue(url, date, dead=False, why="the live page had no extractable content")
    if _walled(text):  # 200 with a captcha (Bloomberg: "let us know you're not a robot")
        return _rescue(url, date, dead=False, why="the live page is a bot check")
    if resp.url.host.removeprefix("www.") in ("x.com", "twitter.com") and "JavaScript is disabled" in text:
        raise FetchError(
            f"{url}: X shows this page only to a browser. `ko x user <handle>` reads a profile's posts, "
            "`ko x list <url>` a list, `ko x search <query>` a search",
            "blocked",
        )
    page = Fetched(text=text, source="live", title=_html_title(resp.text), warning=_paid(resp.text))
    return _warn_if_short(page, resp)
