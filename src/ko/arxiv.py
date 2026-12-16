"""arxiv search, metadata, and paper → markdown.

Three jobs:
- `search`: relevance-ranked (or `--recent` newest-first), with `--cat` and server-side `--since`.
- `info`: one paper's metadata, abstract, categories, comment, journal ref, and DOI.
- `fetch`: fast in-process `arxiv2md` (arXiv HTML → ar5iv) with concurrent author cleanup,
  falling back to Hugging Face `.md` (covers HF-OCR'd papers) and then `arxiv.org/pdf` via `ko doc`.

arXiv's API allows one request every 3 seconds, and one connection. Several agents running `ko`
broke that and 72 of 170 calls got a 429 (2026-12-16), so `search` and `info` queue on a file
lock shared by every ko process, and cache their results.
"""

from __future__ import annotations

import asyncio
import fcntl
import hashlib
import html
import json
import re
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from ko.config import KoError
from ko.dirs import cache_dir, write_atomic

DEFAULT_MAX_RESULTS = 20
_MAX_RESULTS = 1000  # one request per query: 500 took 1.3 s and 1,000 took 11 s (2026-12-16)
DEFAULT_RECENT_SINCE_MONTHS = 18  # date window applied only in --recent (newest-first) mode
_MIN_HTML_CHARS = 2000  # below this, arxiv2md only returned a scaffold (no HTML render)
_FETCH_TIMEOUT = 60.0
_UA = {"User-Agent": "kotools/ko (+https://github.com/khalido/kotools)"}
_CACHE_HOURS = 6  # arXiv's listings change once a day
_API_GAP = 3.0  # seconds between requests (arXiv's terms of use)
_API_BACKOFF = (10.0, 20.0)  # waits after a 429 or a 5xx; the whole queue waits too
_MAX_WAIT = 20.0  # never longer, whatever the lock file says: the clock may have been changed
_API_TIMEOUT = 30.0  # slowest success seen: 16 s
_DEADLINE = 80.0  # no request starts after this: agents' shells are often killed at 120 s
_QUEUE_FULL = "arXiv: too many ko searches are waiting; run fewer at once, or try again in a minute"

_ID_RE = re.compile(
    r"(?:arxiv\.org/(?:abs|pdf|html)/|hf\.co/papers/|huggingface\.co/papers/|arxiv:|^)"
    r"(\d{4}\.\d{4,5}(?:v\d+)?|[a-z-]+(?:\.[a-z-]+)?/\d{7}(?:v\d+)?)"
    r"(?:\.pdf|\.md)?(?:[?#].*)?$",
    re.IGNORECASE,
)

last_source: str = ""  # "arxiv-html" | "hf" | "arxiv-pdf" — stderr hint for CLI callers


@dataclass
class SearchResult:
    id: str
    title: str
    authors: list[str]
    published: datetime
    summary: str
    pdf_url: str
    primary_category: str = ""
    categories: list[str] = field(default_factory=list)
    comment: str = ""
    journal_ref: str = ""
    doi: str = ""

    @property
    def short_id(self) -> str:
        # arxiv entry_id is like http://arxiv.org/abs/2501.11120v1 → 2501.11120v1
        return self.id.rsplit("/abs/", 1)[-1] if "/abs/" in self.id else self.id.rsplit("/", 1)[-1]

    @property
    def abs_url(self) -> str:
        return f"https://arxiv.org/abs/{self.short_id}"

    def as_json(self) -> dict:
        return {**asdict(self), "short_id": self.short_id, "abs_url": self.abs_url}


def paper_id(ref: str) -> str:
    """Extract an arXiv id (keeping optional `vN`) from an id, `arxiv:...`, or arXiv/HF URL."""
    s = ref.strip()
    if m := _ID_RE.search(s):
        return m.group(1)
    raise ValueError(f"no arXiv id found in {ref!r} (expected e.g. 2501.11120 or an arxiv.org URL)")


def is_paper_ref(token: str) -> bool:
    """True when a bare CLI token looks like an arXiv id or arXiv URL (for `ko arxiv <ref>`)."""
    try:
        paper_id(token)
    except ValueError:
        return False
    return True


def _strip_version(pid: str) -> str:
    return re.sub(r"v\d+$", "", pid, flags=re.IGNORECASE)


def _from_result(r) -> SearchResult:
    return SearchResult(
        id=r.entry_id,
        title=" ".join((r.title or "").split()),
        authors=[a.name for a in r.authors],
        published=r.published,
        summary=" ".join((r.summary or "").split()),
        pdf_url=r.pdf_url or "",
        primary_category=getattr(r, "primary_category", "") or "",
        categories=list(getattr(r, "categories", None) or []),
        comment=" ".join((getattr(r, "comment", "") or "").split()),
        journal_ref=" ".join((getattr(r, "journal_ref", "") or "").split()),
        doi=(getattr(r, "doi", "") or "").strip(),
    )


def _build_query(
    query: str,
    *,
    categories: list[str] | None = None,
    cutoff: datetime | None = None,
) -> str:
    """Combine user query, optional `--cat` list, and server-side `submittedDate` window."""
    parts: list[str] = []
    q = query.strip()
    if q:
        # Wrap only when combined with other clauses so bare queries keep exact arXiv semantics.
        parts.append(f"({q})" if (categories or cutoff) else q)
    if categories:
        cats = [c.strip() for c in categories if c.strip()]
        if len(cats) == 1:
            parts.append(f"cat:{cats[0]}")
        elif cats:
            parts.append("(" + " OR ".join(f"cat:{c}" for c in cats) + ")")
    if cutoff is not None:
        now = datetime.now(UTC)
        parts.append(f"submittedDate:[{cutoff:%Y%m%d}0000 TO {now:%Y%m%d}2359]")
    return " AND ".join(parts)


def search(
    query: str,
    max_results: int = DEFAULT_MAX_RESULTS,
    recent: bool = False,
    since_months: int | None = None,
    categories: list[str] | None = None,
) -> list[SearchResult]:
    """Search arxiv.

    **Relevance-ranked by default** — a topical query ("language model agents")
    returns the best-matching papers regardless of age. `recent=True` sorts
    newest-first instead, for browsing what's just dropped in an area (pair with
    `categories=["cs.LG"]`). `since_months` restricts to the last N months
    (pushed server-side via `submittedDate:[...]` plus a local cutoff guard;
    defaults to 18 months in recent mode).
    """
    import arxiv

    if not query.strip() and not categories:
        raise ValueError("give a search query or at least one --cat category")
    if not 1 <= max_results <= _MAX_RESULTS:
        raise ValueError(f"arXiv search returns 1 to {_MAX_RESULTS} results, not {max_results}")

    if recent and since_months is None:
        since_months = DEFAULT_RECENT_SINCE_MONTHS
    cutoff = (
        datetime.now(UTC) - timedelta(days=30 * since_months)
        if since_months
        else None
    )
    sort = arxiv.SortCriterion.SubmittedDate if recent else arxiv.SortCriterion.Relevance
    built = _build_query(query, categories=categories, cutoff=cutoff)
    search_query = arxiv.Search(
        query=built,
        max_results=max_results,
        sort_by=sort,
        sort_order=arxiv.SortOrder.Descending,
    )

    out: list[SearchResult] = []
    for r in _query(search_query):
        if cutoff and r.published < cutoff:
            if recent:
                break  # date-sorted → everything after is older too
            continue  # relevance-sorted → keep scanning for in-window matches
        out.append(r)
        if len(out) >= max_results:
            break
    return out


def info(ref: str) -> SearchResult:
    """Metadata + abstract for one arXiv paper. Raises LookupError if not found."""
    import arxiv

    pid = paper_id(ref)
    sq = arxiv.Search(id_list=[pid], max_results=1)
    hit = next(iter(_query(sq)), None)
    if hit is None:
        raise LookupError(f"no arXiv paper found for {pid!r}")
    return hit


class ArxivError(KoError):
    """arXiv's API is refusing requests, or the queue for it is too long."""


def _query(search_query) -> list[SearchResult]:
    """An API query's results, from the cache when younger than `_CACHE_HOURS`. An empty or
    cut-short answer isn't cached: arXiv sometimes sends one by mistake."""
    args = {k: str(v) for k, v in vars(search_query).items()}
    key = hashlib.sha256(json.dumps(args, sort_keys=True).encode()).hexdigest()[:32]
    path = cache_dir() / "arxiv" / f"{key}.json"
    if hit := _cached(path):
        return hit
    deadline = time.monotonic() + _DEADLINE
    with open(cache_dir() / "arxiv-api.lock", "a+") as lock:
        _wait_for_lock(lock, deadline)
        if hit := _cached(path):  # the process ahead asked the same thing
            return hit
        results = [_from_result(r) for r in _ask(search_query, lock, deadline)]
        if results and not getattr(search_query, "cut_short", False):
            write_atomic(path, json.dumps([{**asdict(r), "published": r.published.isoformat()} for r in results]))
    return results


def _cached(path: Path) -> list[SearchResult] | None:
    try:
        if time.time() - path.stat().st_mtime > _CACHE_HOURS * 3600:
            return None
        return [
            SearchResult(**{**d, "published": datetime.fromisoformat(d["published"])})
            for d in json.loads(path.read_text())
        ]
    except (OSError, ValueError, TypeError, KeyError):
        return None  # no entry, or an unreadable one: ask arXiv and overwrite it


def _wait_for_lock(lock, deadline: float) -> None:
    told = False
    while True:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except BlockingIOError:
            if time.monotonic() > deadline:
                raise _gave_up(_next_slot(lock)[1]) from None
        if not told and sys.stderr.isatty():  # for KO; an agent reads stderr as the error
            print("[waiting for arXiv: ko sends one request at a time, every 3 s]", file=sys.stderr)
            told = True
        time.sleep(0.2)


def _next_slot(lock) -> tuple[float, str]:
    """Seconds until the next request may start, and what is wrong with arXiv ("" if nothing)."""
    lock.seek(0)
    start, _, why = lock.read().partition(" ")
    try:
        return min(max(float(start) - time.time(), 0.0), _MAX_WAIT), why
    except ValueError:
        return 0.0, ""  # a new, empty file


def _gave_up(why: str) -> ArxivError:
    """The queue is slow because arXiv is failing, or only because it's long."""
    return ArxivError(f"arXiv's API {why}; wait a few minutes and try again" if why else _QUEUE_FULL, "upstream")


def _ask(search_query, lock, deadline: float) -> list:
    """The request, tried again after a 429, a 5xx or a dropped connection. The lock
    file holds the time the next request may start, written before each one, so the gap and the
    backoff survive a killed process; after it, why the last request failed."""
    import arxiv
    import requests

    def next_in(seconds: float, why: str = "") -> None:
        lock.seek(0)
        lock.truncate()
        lock.write(f"{time.time() + seconds} {why}")
        lock.flush()

    for pause in (*_API_BACKOFF, None):
        wait, why = _next_slot(lock)
        if time.monotonic() + wait > deadline:
            raise _gave_up(why)
        time.sleep(wait)
        next_in(_API_GAP, why)
        try:
            results = list(client_results(search_query))
            next_in(_API_GAP)
            return results
        except (arxiv.ArxivError, requests.RequestException) as e:
            status = getattr(e, "status", None)
            if status and status != 429 and status < 500:
                next_in(_API_GAP)  # our query is wrong, not arXiv
                raise ArxivError(f"arXiv's API answered HTTP {status}", "upstream") from None
            why = "is limiting requests (HTTP 429)" if status == 429 else (
                f"is failing (HTTP {status})" if status else f"isn't answering ({type(e).__name__})"
            )
            next_in(pause or _API_BACKOFF[-1], why)
            if pause is None or time.monotonic() + pause > deadline:
                raise _gave_up(why) from None
    raise AssertionError("unreachable")


class _SecondPage(Exception):
    """The arxiv library asked for another page."""


def client_results(search_query):
    """The results of one request, through the arxiv library. The page is as big as what was asked
    for, and a second page is refused: the library wants one whenever arXiv's total is higher than
    the entries it sent, and that request would escape the queue. No retries in the library
    either (`_ask` backs off), and it has no timeout option: a hung request would hold up every
    ko process."""
    import arxiv

    wanted = len(search_query.id_list) if search_query.id_list else search_query.max_results
    client = arxiv.Client(page_size=wanted, delay_seconds=0, num_retries=0)
    send, sent = client._session.request, []

    def once(*args, **kwargs):
        if sent:
            raise _SecondPage
        sent.append(True)
        return send(*args, **{**kwargs, "timeout": _API_TIMEOUT})

    client._session.request = once
    try:
        yield from client.results(search_query)
    except _SecondPage:
        search_query.cut_short = True  # `_query` doesn't cache it
        print("[arXiv sent fewer results than it counted; there may be more]", file=sys.stderr)


def _page_authors(arxiv_id: str) -> list[str] | None:
    """Clean author names from the abstract page's `citation_author` tags ("Vaswani, Ashish"),
    which don't count against the API's limit; None if the page can't be fetched."""
    import httpx2 as httpx

    try:
        resp = httpx.get(f"https://arxiv.org/abs/{arxiv_id}", headers=_UA, timeout=15, follow_redirects=True)
        resp.raise_for_status()
    except httpx.HTTPError:
        return None
    tags = re.findall(r'<meta name="citation_author" content="([^"]*)"', resp.text)
    names = [" ".join(reversed([p.strip() for p in html.unescape(t).split(",", 1)])).strip() for t in tags]
    return [n for n in names if n] or None


def _patch_authors(md: str, authors: list[str] | None) -> str:
    """arxiv2md reads authors off the rendered page, where affiliations and labels sit between
    the names ("Ashish Vaswani", "Affiliation:", "Google Brain", ...). The abstract page has the
    clean list; if it can't be reached, arxiv2md's line stays."""
    if not authors:
        return md
    line = "authors: " + json.dumps(authors, ensure_ascii=False)
    return re.sub(r"(?m)^authors: .*$", lambda _: line, md, count=1)


def _ingest_html(
    pid: str,
    *,
    sections: list[str] | None = None,
    include_tree: bool = False,
    timeout: float = _FETCH_TIMEOUT,
) -> str:
    """Run `arxiv2md.ingest_paper` in-process (no subprocess startup) with a hard timeout."""
    from arxiv2md.ingestion import ingest_paper
    from arxiv2md.query_parser import parse_arxiv_input

    q = parse_arxiv_input(pid)
    sec_list = [s.strip() for s in (sections or []) if s.strip()]

    async def _run():
        return await asyncio.wait_for(
            ingest_paper(
                arxiv_id=q.arxiv_id,
                version=q.version,
                html_url=q.html_url,
                ar5iv_url=q.ar5iv_url,
                remove_refs=True,
                remove_toc=False,
                remove_inline_citations=False,
                section_filter_mode="include" if sec_list else "exclude",
                sections=sec_list,
                include_frontmatter=True,
            ),
            timeout=timeout,
        )

    result, _ = asyncio.run(_run())
    parts: list[str] = []
    if result.frontmatter:
        parts.append(result.frontmatter)
    if include_tree and result.sections_tree:
        parts.append(result.sections_tree)
    if result.content:
        parts.append(result.content)
    return "\n\n".join(parts).strip()


def _fetch_hf_fallback(pid: str) -> str | None:
    """Try Hugging Face's pre-rendered `.md` (covers HF-OCR'd papers without arXiv HTML)."""
    from ko import hf

    try:
        return hf.get(_strip_version(pid))
    except Exception:
        return None


def _fetch_pdf_fallback(pid: str, *, timeout: float = 30.0) -> str:
    """Download `arxiv.org/pdf/{pid}` and extract page-marked text via `ko doc`."""
    import httpx2 as httpx

    from ko import doc as doc_mod

    resp = httpx.get(
        f"https://arxiv.org/pdf/{pid}",
        headers=_UA,
        timeout=timeout,
        follow_redirects=True,
    )
    resp.raise_for_status()
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
        tmp.write(resp.content)
        tmp_path = Path(tmp.name)
    try:
        parsed = doc_mod.parse_pages(tmp_path)
        return doc_mod.marked(parsed)
    finally:
        tmp_path.unlink(missing_ok=True)


def fetch(
    ref: str,
    *,
    sections: list[str] | None = None,
    include_tree: bool = False,
    fallback_pdf: bool = True,
    timeout: float = _FETCH_TIMEOUT,
) -> str:
    """Fetch a paper as clean markdown:
    1. In-process `arxiv2md` (arxiv.org/html → ar5iv), with `_page_authors` in parallel.
    2. If no HTML render exists (and no `--sections`/`--tree` filter): try `hf.co/papers/{id}.md`.
    3. If still missing and `fallback_pdf=True`: download `arxiv.org/pdf/{id}` via `ko doc`.
    """
    global last_source
    pid = paper_id(ref)
    sec_list = [s.strip() for s in (sections or []) if s.strip()]

    # Run HTML ingest and the author lookup concurrently in worker threads (also keeps
    # `asyncio.run` safe when invoked from inside an async caller like `ko ai`).
    html_err: Exception | None = None
    md = ""
    authors: list[str] | None = None
    with ThreadPoolExecutor(max_workers=2) as pool:
        html_fut = pool.submit(
            _ingest_html, pid, sections=sec_list, include_tree=include_tree, timeout=timeout
        )
        auth_fut = pool.submit(_page_authors, pid)
        try:
            md = html_fut.result()
        except Exception as e:
            html_err = e
        authors = auth_fut.result()

    if html_err is None and (len(md) >= _MIN_HTML_CHARS or sec_list or include_tree):
        last_source = "arxiv-html"
        return _patch_authors(md, authors)

    if sec_list or include_tree:
        reason = f" ({html_err})" if html_err else ""
        raise RuntimeError(
            f"arXiv HTML not available for {pid}{reason} — `--sections`/`--tree` require HTML; "
            f"re-run without them to fall back to PDF"
        ) from None

    if hf_md := _fetch_hf_fallback(pid):
        last_source = "hf"
        return hf_md

    if fallback_pdf:
        last_source = "arxiv-pdf"
        return _fetch_pdf_fallback(pid)

    if md:  # tiny scaffold — caller (fetch.py) checks length and does its own PDF download
        last_source = "arxiv-html"
        return _patch_authors(md, authors)
    raise RuntimeError(f"arXiv HTML unavailable for {pid}: {html_err}") from None
