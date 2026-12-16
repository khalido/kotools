"""Cross-publisher paper search + citation graph. OpenAlex backbone, S2 enrichment.

What `ko arxiv`/`ko hf` can't do: DOI-only papers (Wiley/MDPI/ACS/IOP), open-access
URL resolution, and citation-graph queries ("who cites X?"). OpenAlex covers all of
that, and its
`open_access.oa_url` IS Unpaywall's data — no separate Unpaywall client. Semantic
Scholar is enrichment only (`tldr`, `similar`): without a free S2_API_KEY it 429s
after ~2 calls (verified 2026-07-03), so it's opt-in and degrades gracefully.

OpenAlex bills a daily budget (2026-12-16): $1 with a free OPENALEX_API_KEY, $0.10 without one,
shared by everyone on the network. A search costs $0.001, a filtered list (`cites`, `refs`)
$0.0001, one work by id nothing. https://help.openalex.org/access/example-costs/

- `search` — relevance-ranked article search
- `get` — one work: metadata, reconstructed abstract, S2 tldr, OA url
- `cites` — works citing a paper, most-cited first
- `refs` — a paper's references, batch-resolved
- `similar` — S2 recommendations (needs S2_API_KEY)
- `oa_url` — best open-access URL for a DOI/arxiv id (used by fetch's DOI routing)

Ids: every function takes a DOI (bare, `doi:`, or doi.org URL), an arxiv id/URL,
or an OpenAlex W-id, interchangeably.
"""

from __future__ import annotations

import os
import random
import re
import time
from dataclasses import asdict, dataclass, field

from ko import config

OPENALEX = "https://api.openalex.org"
S2 = "https://api.semanticscholar.org"
KEY_HELP = "get a free key at https://openalex.org/settings/api-key and set OPENALEX_API_KEY"
DEFAULT_N = 10
DEFAULT_SIMILAR_N = 5
SEMANTIC_MAX_N = 50  # OpenAlex's limit; it has no second page either

SEARCH_SORTS: dict[str, str] = {
    "relevance": "relevance_score:desc",
    "cited": "cited_by_count:desc",
    "recent": "publication_date:desc",
}
CITES_SORTS: dict[str, str] = {
    "cited": "cited_by_count:desc",
    "recent": "publication_date:desc",
}
WORK_TYPES: tuple[str, ...] = (
    "article", "preprint", "review", "conference-paper", "book-chapter", "book", "report", "dissertation",
)

_W_RE = re.compile(r"(?:^|openalex\.org/)(W\d+)$", re.IGNORECASE)
# [^\s?#]+ stops before a query string/fragment so a trailing ?utm=… doesn't 404 the lookup.
_DOI_RE = re.compile(r"(?:doi\.org/|doi:|^)(10\.\d{4,}/[^\s?#]+)", re.IGNORECASE)
_ARXIV_RE = re.compile(r"(?:arxiv\.org/(?:abs|pdf|html)/|^)(\d{4}\.\d{4,5})(?:v\d+)?", re.IGNORECASE)

# list endpoints: skip the heavy fields (abstract index, references) unless --long asks for abstracts
_LIST_SELECT = (
    "id,doi,title,publication_year,cited_by_count,"
    "open_access,primary_location,authorships,is_retracted"
)
_LIST_SELECT_LONG = _LIST_SELECT + ",abstract_inverted_index"


@dataclass
class Work:
    openalex_id: str  # bare W-id
    doi: str  # bare 10.xxxx/… (no https://doi.org/ prefix)
    title: str
    year: int
    cited_by_count: int
    oa_status: str  # gold | green | hybrid | bronze | closed ('' for S2 results)
    oa_url: str  # best open-access copy (Unpaywall data) — '' if paywalled
    journal: str
    authors: list[str] = field(default_factory=list)
    abstract: str = ""  # reconstructed from abstract_inverted_index (get only)
    tldr: str = ""  # S2 one-liner (get only, needs S2_API_KEY)
    referenced_works: list[str] = field(default_factory=list)  # bare W-ids (get only)
    # direct OA PDF links from every location, best first (get only — list endpoints
    # omit `locations`). oa_url is one *landing page*; these are the actual PDFs, which
    # dodge the bot-blocks that stop landing-page extraction cold (e.g. MDPI).
    oa_pdf_urls: list[str] = field(default_factory=list)
    is_retracted: bool | None = None  # None = not known (S2 results)

    @property
    def marked_title(self) -> str:
        """The title, starting with RETRACTED when the paper is (publishers often don't say so)."""
        if self.is_retracted and not self.title.lower().startswith("retracted"):
            return f"RETRACTED: {self.title}"
        return self.title

    @property
    def full_text_urls(self) -> list[str]:
        """Ordered fetch candidates for the full text: direct PDFs, then the landing page."""
        urls = list(self.oa_pdf_urls)
        if self.oa_url and self.oa_url not in urls:
            urls.append(self.oa_url)
        return urls

    @property
    def doi_url(self) -> str:
        return f"https://doi.org/{self.doi}" if self.doi else ""

    def as_json(self) -> dict:
        return {**asdict(self), "doi_url": self.doi_url}


def _resolve_id(ref: str) -> str:
    """DOI / doi.org URL / arxiv id/URL / W-id → an OpenAlex `/works/{id}` path id."""
    ref = ref.strip()
    if m := _W_RE.search(ref):
        return m.group(1)
    if m := _DOI_RE.search(ref):
        return f"doi:{m.group(1)}"
    if m := _ARXIV_RE.search(ref):
        return f"arxiv:{m.group(1)}"
    raise ValueError(f"no DOI, arxiv id, or OpenAlex id found in {ref!r}")


class PapersError(config.KoError):
    """OpenAlex's daily budget is spent, it is limiting requests, or it rejected the query."""


def _refusal(resp, key: str | None) -> RuntimeError | None:
    """The error for a response that no retry fixes, or None. A bad key is a MissingKeyError, so
    `ko ai` stops and says so instead of trying another source."""
    if resp.status_code == 401 and key:
        return config.MissingKeyError(f"OpenAlex doesn't recognise OPENALEX_API_KEY: {KEY_HELP}")
    if resp.status_code not in (400, 403, 429):
        return None
    try:
        body = resp.json()
    except ValueError:
        return None
    if not isinstance(body, dict):
        return None
    if resp.status_code == 400 and body.get("message"):
        return PapersError(f"OpenAlex: {body['message']}", "usage")
    if body.get("reason") == "daily_budget":
        if key:
            return PapersError("OpenAlex: today's budget for your key is spent; it resets at midnight UTC", "upstream")
        return PapersError(
            "OpenAlex: today's budget without a key ($0.10, shared by everyone on your network) is spent; "
            f"it resets at midnight UTC. For $1 a day, {KEY_HELP}",
            "config",
        )
    if resp.status_code == 403 and body.get("code") == "key_not_activated":
        return config.MissingKeyError("OPENALEX_API_KEY isn't active yet: click the link in OpenAlex's email")
    return None


def _get(path: str, params: dict | None = None) -> dict:
    import httpx2 as httpx

    key = os.environ.get("OPENALEX_API_KEY", "").strip()
    headers = {"Authorization": f"Bearer {key}"} if key else {}  # a header, so errors that show the URL don't show it
    # 429 here is the per-second limit (a spent budget raises): 1 a second for --semantic, so several
    # agents at once wait their turn, at random so they don't collide again. 5xx comes and goes under load.
    server_errors = 0
    for attempt in range(10):
        resp = httpx.get(f"{OPENALEX}{path}", params=params, headers=headers, timeout=30, follow_redirects=True)
        if refusal := _refusal(resp, key):
            raise refusal
        if resp.status_code == 429 and attempt < 9:
            time.sleep(random.uniform(1, 4))
        elif resp.status_code in (500, 502, 503) and server_errors < 2:
            server_errors += 1
            time.sleep(server_errors)
        else:
            break
    if resp.status_code == 404:
        raise LookupError(f"OpenAlex has no record for {path.removeprefix('/works/')}; try `ko papers search \"<title>\"`")
    if resp.status_code == 429:
        raise PapersError("OpenAlex is limiting requests; run fewer searches at once", "upstream")
    resp.raise_for_status()
    return resp.json()


def _reconstruct_abstract(inv: dict | None) -> str:
    """OpenAlex ships abstracts as word→positions (legal reasons); invert it back."""
    if not inv:
        return ""
    words = sorted((pos, word) for word, positions in inv.items() for pos in positions)
    return " ".join(word for _, word in words)


def _oa_pdf_urls(d: dict) -> list[str]:
    """Direct OA PDF links across all locations, best_oa_location first, deduped."""
    urls: list[str] = []
    for loc in [d.get("best_oa_location") or {}, *(d.get("locations") or [])]:
        u = loc.get("pdf_url")
        if u and loc.get("is_oa") and u not in urls:
            urls.append(u)
    return urls


def _work(d: dict) -> Work:
    src = (d.get("primary_location") or {}).get("source") or {}
    oa = d.get("open_access") or {}
    return Work(
        openalex_id=(d.get("id") or "").rsplit("/", 1)[-1],
        doi=(d.get("doi") or "").removeprefix("https://doi.org/"),
        title=" ".join((d.get("title") or "").split()),  # TSV-safe: no \n or \t
        year=d.get("publication_year") or 0,
        cited_by_count=d.get("cited_by_count") or 0,
        oa_status=oa.get("oa_status") or "closed",
        oa_url=oa.get("oa_url") or "",
        journal=src.get("display_name") or "",
        authors=[
            a["author"]["display_name"]
            for a in d.get("authorships") or []
            if (a.get("author") or {}).get("display_name")
        ],
        abstract=_reconstruct_abstract(d.get("abstract_inverted_index")),
        referenced_works=[w.rsplit("/", 1)[-1] for w in d.get("referenced_works") or []],
        oa_pdf_urls=_oa_pdf_urls(d),
        is_retracted=d.get("is_retracted"),
    )


def _check_years(since: int | None, until: int | None = None) -> None:
    for label, y in (("--since", since), ("--until", until)):
        if y is not None and not (1900 <= y <= 2100):
            raise ValueError(f"{label} must be a 4-digit year (1900-2100), got {y!r}")
    if since is not None and until is not None and since > until:
        raise ValueError(f"--since ({since}) cannot be after --until ({until})")


def _year_filters(since: int | None, until: int | None = None) -> list[str]:
    _check_years(since, until)
    out: list[str] = []
    if since is not None:
        out.append(f"from_publication_date:{since}-01-01")
    if until is not None:
        out.append(f"to_publication_date:{until}-12-31")
    return out


def search(
    query: str,
    n: int = DEFAULT_N,
    *,
    since: int | None = None,
    until: int | None = None,
    sort: str = "relevance",
    oa_only: bool = False,
    kind: str | None = None,
    with_abstract: bool = False,
    semantic: bool = False,
) -> list[Work]:
    """Search titles, abstracts and keywords across all publishers. Words are ANDed; `OR`, `NOT`,
    parentheses and "phrases" work. Leaves out datasets, errata and the like, and retracted papers.

    Not the plain `search` parameter: it matches full text too, so it found 2.8M works for
    "attention is all you need" and not the paper (2026-12-16).

    Filter by `since`/`until` year, `oa_only=True` (open-access copies only), `kind`
    (one of `WORK_TYPES`), and `sort` (`relevance` | `cited` | `recent`).

    `semantic=True` matches by meaning instead: for a plain question or a pasted abstract (up to
    1,500 characters), where ANDed keywords find junk. Closest first, at most 50, no other sort.
    """
    if sort not in SEARCH_SORTS:
        raise ValueError(f"invalid --sort {sort!r}; choose one of: {', '.join(SEARCH_SORTS)}")
    if kind is not None and kind not in WORK_TYPES:
        raise ValueError(f"invalid --type {kind!r}; choose one of: {', '.join(WORK_TYPES)}")
    if semantic:  # it takes neither `sort` nor the usual filters for dates and for `is_traditional`
        if sort != "relevance":
            raise ValueError(f"--semantic lists the closest match first; it can't take --sort {sort}")
        if n > SEMANTIC_MAX_N:
            raise ValueError(f"--semantic returns at most {SEMANTIC_MAX_N} results, not {n}")
        _check_years(since, until)
        filters = [f"type:{kind or '|'.join(WORK_TYPES)}", "is_retracted:false"]
        if since or until:
            filters.append(f"publication_year:{since or ''}-{until or ''}")
        how = {"search.semantic": query}
    else:
        filters = [f"type:{kind}" if kind else "is_traditional:true", "is_retracted:false", *_year_filters(since, until)]
        how = {"search.title_abstract_keywords": query, "sort": SEARCH_SORTS[sort]}
    if oa_only:
        filters.append("is_oa:true")
    data = _get(
        "/works",
        {
            **how,
            "filter": ",".join(filters),
            "per_page": n,
            "select": _LIST_SELECT_LONG if with_abstract else _LIST_SELECT,
        },
    )
    return [_work(d) for d in data["results"]]


def record(ref: str) -> Work:
    """One work from OpenAlex: metadata, abstract, open-access links (Unpaywall's data), retraction."""
    return _work(_get(f"/works/{_resolve_id(ref)}"))


def get(ref: str) -> Work:
    """`record`, plus the S2 tldr (if keyed)."""
    work = record(ref)
    work.tldr = _s2_tldr(work.doi)
    return work


def cites(
    ref: str,
    n: int = DEFAULT_N,
    *,
    since: int | None = None,
    sort: str = "cited",
    oa_only: bool = False,
    with_abstract: bool = False,
) -> list[Work]:
    """Works citing this paper (most-cited or newest first; filterable by year and OA)."""
    if sort not in CITES_SORTS:
        raise ValueError(f"invalid --sort {sort!r}; choose one of: {', '.join(CITES_SORTS)}")
    year_f = _year_filters(since)
    rid = _resolve_id(ref)
    # For DOI/arxiv refs, _get already validates existence (404 → LookupError).
    # For a bare W-id we need an explicit existence check — filtering cites:W<bogus>
    # returns empty results silently, indistinguishable from a real zero-citation paper.
    wid = _work(_get(f"/works/{rid}")).openalex_id
    filters = [f"cites:{wid}", *year_f]
    if oa_only:
        filters.append("is_oa:true")
    data = _get(
        "/works",
        {
            "filter": ",".join(filters),
            "sort": CITES_SORTS[sort],
            "per_page": n,
            "select": _LIST_SELECT_LONG if with_abstract else _LIST_SELECT,
        },
    )
    return [_work(d) for d in data["results"]]


def refs(
    ref: str,
    n: int = DEFAULT_N,
    *,
    oa_only: bool = False,
    with_abstract: bool = False,
) -> list[Work]:
    """This paper's references, batch-resolved, most-cited first (batch cap: 100).

    Resolve up to 100 refs *then* take the top n — OpenAlex's referenced_works
    order is arbitrary, so slicing first would return an arbitrary n, not the
    most-cited n.
    """
    parent = _work(_get(f"/works/{_resolve_id(ref)}"))
    ids = parent.referenced_works[:100]
    if not ids:
        return []
    filters = ["openalex:" + "|".join(ids)]
    if oa_only:
        filters.append("is_oa:true")
    data = _get(
        "/works",
        {
            "filter": ",".join(filters),
            "sort": "cited_by_count:desc",
            "per_page": len(ids),
            "select": _LIST_SELECT_LONG if with_abstract else _LIST_SELECT,
        },
    )
    return [_work(d) for d in data["results"][:n]]


def _format_bibtex(w: Work) -> str:
    """Synthesize a clean BibTeX entry from OpenAlex metadata (fallback when doi.org can't)."""
    first_surname = (w.authors[0].split()[-1] if w.authors else "unknown").lower()
    first_surname = re.sub(r"[^a-z0-9]", "", first_surname) or "paper"
    title_word = next((re.sub(r"[^a-z0-9]", "", t.lower()) for t in w.title.split() if len(t) > 3), "work")
    key = f"{first_surname}{w.year or ''}{title_word}"
    lines = [f"@article{{{key},", f"  title = {{{w.title}}},"]
    if w.authors:
        lines.append(f"  author = {{{' and '.join(w.authors)}}},")
    if w.journal:
        lines.append(f"  journal = {{{w.journal}}},")
    if w.year:
        lines.append(f"  year = {{{w.year}}},")
    if w.doi:
        lines.append(f"  doi = {{{w.doi}}},")
    if w.doi_url or w.oa_url:
        lines.append(f"  url = {{{w.doi_url or w.oa_url}}},")
    lines.append("}")
    return "\n".join(lines)


def bibtex(ref: str) -> str:
    """BibTeX citation for any DOI, arXiv id, or OpenAlex W-id.
    Uses doi.org content negotiation when a DOI is available, else formats OpenAlex metadata."""
    import httpx2 as httpx

    rid = _resolve_id(ref)
    doi = rid.removeprefix("doi:") if rid.startswith("doi:") else ""
    if rid.startswith("arxiv:"):  # arXiv's own DOI: OpenAlex lists none for many new preprints
        doi = f"10.48550/arXiv.{rid.removeprefix('arxiv:')}"
    work: Work | None = None
    if not doi:
        work = _work(_get(f"/works/{rid}"))
        doi = work.doi
    if doi:
        try:
            resp = httpx.get(
                f"https://doi.org/{doi}",
                headers={"Accept": "application/x-bibtex"},
                timeout=15,
                follow_redirects=True,
            )
            if resp.status_code == 200 and resp.text.lstrip().startswith("@"):
                return resp.text.strip()
        except httpx.HTTPError:
            pass
    if work is None:
        work = _work(_get(f"/works/{rid}"))
    return _format_bibtex(work)


# --- Semantic Scholar (enrichment only) ---


def _s2_id(ref: str) -> str:
    """ref → an S2 paper id (`arXiv:{id}` or `DOI:{doi}`); W-ids resolve via OpenAlex."""
    if m := _ARXIV_RE.search(ref):
        return f"arXiv:{m.group(1)}"
    if m := _DOI_RE.search(ref):
        return f"DOI:{m.group(1)}"
    if _W_RE.search(ref.strip()):
        doi = _work(_get(f"/works/{_resolve_id(ref)}")).doi
        if doi:
            return f"DOI:{doi}"
    raise ValueError(f"no DOI or arxiv id found in {ref!r}")


def _s2_tldr(doi: str) -> str:
    """S2 tldr for a DOI; '' without a key (keyless S2 429s immediately) or on any error."""
    import httpx2 as httpx

    key = os.environ.get("S2_API_KEY")
    if not key or not doi:
        return ""
    try:
        resp = httpx.get(
            f"{S2}/graph/v1/paper/DOI:{doi}",
            params={"fields": "tldr"},
            headers={"x-api-key": key},
            timeout=15,
        )
        resp.raise_for_status()
        return ((resp.json().get("tldr") or {}).get("text")) or ""
    except httpx.HTTPError:
        return ""


def similar(ref: str, n: int = DEFAULT_SIMILAR_N) -> list[Work]:
    """S2 paper recommendations. Requires S2_API_KEY (free; keyless 429s immediately)."""
    import httpx2 as httpx

    key = config.require_key("S2_API_KEY", "`similar` needs it, free: https://www.semanticscholar.org/product/api")
    resp = httpx.get(
        f"{S2}/recommendations/v1/papers/forpaper/{_s2_id(ref)}",
        params={"fields": "title,year,externalIds,citationCount,venue", "limit": n},
        headers={"x-api-key": key},
        timeout=30,
    )
    resp.raise_for_status()
    out = []
    for d in resp.json().get("recommendedPapers") or []:
        ext = d.get("externalIds") or {}
        doi = ext.get("DOI") or (f"10.48550/arxiv.{ext['ArXiv']}" if ext.get("ArXiv") else "")
        out.append(
            Work(
                openalex_id="",
                doi=doi,
                title=" ".join((d.get("title") or "").split()),
                year=d.get("year") or 0,
                cited_by_count=d.get("citationCount") or 0,
                oa_status="",
                oa_url="",
                journal=d.get("venue") or "",
            )
        )
    return out
