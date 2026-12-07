"""arxiv search, metadata, and paper → markdown.

Three jobs:
- `search`: relevance-ranked (or `--recent` newest-first), with `--cat` and server-side `--since`.
- `info`: one paper's metadata, abstract, categories, comment, journal ref, and DOI.
- `fetch`: fast in-process `arxiv2md` (arXiv HTML → ar5iv) with concurrent author cleanup,
  falling back to Hugging Face `.md` (covers HF-OCR'd papers) and then `arxiv.org/pdf` via `ko doc`.
"""

from __future__ import annotations

import asyncio
import json
import re
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

DEFAULT_MAX_RESULTS = 20
DEFAULT_RECENT_SINCE_MONTHS = 18  # date window applied only in --recent (newest-first) mode
_MIN_HTML_CHARS = 2000  # below this, arxiv2md only returned a scaffold (no HTML render)
_FETCH_TIMEOUT = 60.0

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
    for r in client_results(search_query):
        if cutoff and r.published < cutoff:
            if recent:
                break  # date-sorted → everything after is older too
            continue  # relevance-sorted → keep scanning for in-window matches
        out.append(_from_result(r))
        if len(out) >= max_results:
            break
    return out


def info(ref: str) -> SearchResult:
    """Metadata + abstract for one arXiv paper. Raises LookupError if not found."""
    import arxiv

    pid = paper_id(ref)
    sq = arxiv.Search(id_list=[pid], max_results=1)
    hit = next(iter(client_results(sq)), None)
    if hit is None:
        raise LookupError(f"no arXiv paper found for {pid!r}")
    return _from_result(hit)


def client_results(search_query):
    """Thin seam over `arxiv.Client(page_size=...).results` — sizes the HTTP page to what was
    asked for (arXiv's library otherwise requests 100 XML records even for `-n 5` or 1 id)."""
    import arxiv

    wanted = len(search_query.id_list) if search_query.id_list else (search_query.max_results or 100)
    page_size = max(1, min(wanted, 100))
    return arxiv.Client(page_size=page_size).results(search_query)


def _api_authors(arxiv_id: str) -> list[str] | None:
    """Clean author names from the arXiv API; None on any failure."""
    import arxiv

    try:
        paper = next(iter(client_results(arxiv.Search(id_list=[arxiv_id], max_results=1))), None)
    except Exception:
        return None
    return [a.name for a in paper.authors] if paper else None


def _patch_authors(md: str, authors: list[str] | None) -> str:
    if not authors:
        return md
    line = "authors: " + json.dumps(authors, ensure_ascii=False)
    return re.sub(r"(?m)^authors: .*$", lambda _: line, md, count=1)


def _fix_authors(md: str, arxiv_id: str) -> str:
    """arxiv2md reads authors off the rendered page, where affiliations and labels sit between
    the names ("Ashish Vaswani", "Affiliation:", "Google Brain", ...). The arxiv API has the
    clean list; if it can't be reached, arxiv2md's line stays."""
    return _patch_authors(md, _api_authors(arxiv_id))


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
        headers={"User-Agent": "kotools/ko (+https://github.com/khalido/kotools)"},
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
    1. In-process `arxiv2md` (arxiv.org/html → ar5iv), with `_api_authors` in parallel.
    2. If no HTML render exists (and no `--sections`/`--tree` filter): try `hf.co/papers/{id}.md`.
    3. If still missing and `fallback_pdf=True`: download `arxiv.org/pdf/{id}` via `ko doc`.
    """
    global last_source
    pid = paper_id(ref)
    sec_list = [s.strip() for s in (sections or []) if s.strip()]

    # Run HTML ingest and arXiv API author lookup concurrently in worker threads (also keeps
    # `asyncio.run` safe when invoked from inside an async caller like `ko ai`).
    html_err: Exception | None = None
    md = ""
    authors: list[str] | None = None
    with ThreadPoolExecutor(max_workers=2) as pool:
        html_fut = pool.submit(
            _ingest_html, pid, sections=sec_list, include_tree=include_tree, timeout=timeout
        )
        auth_fut = pool.submit(_api_authors, pid)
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
