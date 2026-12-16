"""Hugging Face papers & open-weight models (hf.co). No auth needed for public reads.

The AI-papers layer ko arxiv lacks: a community-curated daily/weekly/monthly feed
(upvotes ≈ HN points for AI papers), hybrid semantic search, per-paper links to code /
models / datasets, and open-weight model search (`models`). Paper ids match arxiv, so
results compose with `ko arxiv fetch`.

- `top` — Daily Papers feed, trending order (by day, week, or month)
- `search` — hybrid semantic + full-text paper search
- `info` — structured paper metadata (upvotes, github + stars, AI summary, linked artifacts)
- `get` — paper as markdown (only for papers indexed on hf.co/papers)
- `models` — open-weight models on Hugging Face (trending, downloads, likes, modified)
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import httpx2 as httpx

HF = "https://huggingface.co"
DEFAULT_TOP_N = 10
DEFAULT_SEARCH_N = 10

_ID_RE = re.compile(r"(\d{4}\.\d{4,5})(?:v\d+)?")
_BARE_ID_RE = re.compile(r"^(?:arxiv:)?(\d{4}\.\d{4,5})(?:v\d+)?$", re.IGNORECASE)
_PAPER_URL_RE = re.compile(
    r"^https?://(?:www\.)?(?:arxiv\.org/(?:abs|pdf|html)/|(?:huggingface\.co|hf\.co)/papers/)(\d{4}\.\d{4,5})(?:v\d+)?(?:\.(?:pdf|md))?(?:[/?#].*)?$"
)
_WEEK_RE = re.compile(r"^\d{4}-W(?:0[1-9]|[1-4]\d|5[0-3])$")
_MONTH_RE = re.compile(r"^\d{4}-(?:0[1-9]|1[0-2])$")

_MODEL_SORTS = {
    "trending": "trendingScore",
    "downloads": "downloads",
    "likes": "likes",
    "modified": "lastModified",
}


@dataclass
class Paper:
    id: str
    title: str
    upvotes: int
    published_at: datetime
    summary: str
    # metadata-only extras (info endpoint); empty for top/search hits
    ai_summary: str = ""
    github_repo: str = ""
    github_stars: int = 0
    project_page: str = ""
    linked_models: list[str] = field(default_factory=list)
    linked_datasets: list[str] = field(default_factory=list)
    linked_spaces: list[str] = field(default_factory=list)

    @property
    def hf_url(self) -> str:
        return f"https://huggingface.co/papers/{self.id}"


@dataclass
class HFModel:
    id: str
    downloads: int
    likes: int
    pipeline_tag: str = ""
    library: str = ""
    license: str = ""
    trending_score: float = 0.0
    last_modified: datetime | None = None
    gated: bool = False

    @property
    def hf_url(self) -> str:
        return f"https://huggingface.co/{self.id}"


def is_paper_ref(ref: str) -> bool:
    """True when `ref` is a standalone arxiv id or an arxiv/hf.co paper URL (not arbitrary text
    that happens to contain digits like `2026.12071`)."""
    s = ref.strip()
    return bool(_BARE_ID_RE.match(s) or _PAPER_URL_RE.match(s))


def paper_id(ref: str) -> str:
    """Extract the unversioned arxiv id from an id, arxiv URL, or hf.co/papers URL.

    HF indexes papers without `vN` suffixes (passing `2412.20138v1` returns 404).
    """
    m = _ID_RE.search(ref)
    if not m:
        raise ValueError(f"no arxiv id found in {ref!r}")
    return m.group(1)


def normalize_period(
    *,
    date: str | None = None,
    week: str | None = None,
    month: str | None = None,
    today: datetime | None = None,
) -> tuple[str | None, str | None, str | None]:
    """Validate and resolve relative `date`/`week`/`month` values (`today`, `yesterday`, `this`, `last`)."""
    if sum(bool(x) for x in (date, week, month)) > 1:
        raise ValueError("pass at most one of --date, --week, or --month")
    now = today or datetime.now(UTC)
    if date is not None:
        raw = date.strip().lower()
        if raw == "today":
            date = now.strftime("%Y-%m-%d")
        elif raw == "yesterday":
            date = (now - timedelta(days=1)).strftime("%Y-%m-%d")
        else:
            try:
                datetime.strptime(date, "%Y-%m-%d")
            except ValueError:
                raise ValueError(
                    f"bad --date {date!r} (want YYYY-MM-DD, 'today', or 'yesterday')"
                ) from None
    elif week is not None:
        raw = week.strip().lower()
        if raw == "this":
            iso = now.isocalendar()
            week = f"{iso.year}-W{iso.week:02d}"
        elif raw == "last":
            iso = (now - timedelta(days=7)).isocalendar()
            week = f"{iso.year}-W{iso.week:02d}"
        else:
            week = week.strip().upper()
            if not _WEEK_RE.match(week):
                raise ValueError(
                    f"bad --week {week!r} (want YYYY-Www like 2026-W49, 'this', or 'last')"
                )
    elif month is not None:
        raw = month.strip().lower()
        if raw == "this":
            month = now.strftime("%Y-%m")
        elif raw == "last":
            prev = now.replace(day=1) - timedelta(days=1)
            month = prev.strftime("%Y-%m")
        elif not _MONTH_RE.match(month.strip()):
            raise ValueError(
                f"bad --month {month!r} (want YYYY-MM like 2026-12, 'this', or 'last')"
            )
    return date, week, month


def check_model_sort(sort: str) -> str:
    """Validate `--sort` for `hf.models()` and return the HF API sort key."""
    api_sort = _MODEL_SORTS.get(sort)
    if not api_sort:
        valid = ", ".join(_MODEL_SORTS)
        raise ValueError(f"unknown --sort {sort!r} (want one of: {valid})")
    return api_sort


def _get(path: str, params: dict | None = None) -> httpx.Response:
    import httpx2 as httpx

    resp = httpx.get(f"{HF}{path}", params=params, timeout=30, follow_redirects=True)
    resp.raise_for_status()
    return resp


def _paper(d: dict) -> Paper:
    return Paper(
        id=str(d.get("id") or ""),
        title=(d.get("title") or "").replace("\n", " "),
        upvotes=d.get("upvotes") or 0,
        published_at=datetime.fromisoformat(d["publishedAt"]),
        summary=d.get("summary") or "",
        ai_summary=d.get("ai_summary") or "",
        github_repo=d.get("githubRepo") or "",
        github_stars=d.get("githubStars") or 0,
        project_page=d.get("projectPage") or "",
        linked_models=[m["id"] for m in d.get("linkedModels") or []],
        linked_datasets=[m["id"] for m in d.get("linkedDatasets") or []],
        linked_spaces=[m["id"] for m in d.get("linkedSpaces") or []],
    )


def _model(d: dict) -> HFModel:
    tags = d.get("tags") or []
    lic = next((t.removeprefix("license:") for t in tags if isinstance(t, str) and t.startswith("license:")), "")
    ts_raw = d.get("lastModified") or d.get("createdAt")
    try:
        ts = datetime.fromisoformat(ts_raw) if ts_raw else None
    except ValueError:
        ts = None
    return HFModel(
        id=str(d.get("id") or d.get("modelId") or ""),
        downloads=int(d.get("downloads") or 0),
        likes=int(d.get("likes") or 0),
        pipeline_tag=d.get("pipeline_tag") or "",
        library=d.get("library_name") or "",
        license=lic,
        trending_score=float(d.get("trendingScore") or 0.0),
        last_modified=ts,
        gated=bool(d.get("gated")),
    )


def top(
    n: int = DEFAULT_TOP_N,
    date: str | None = None,
    week: str | None = None,
    month: str | None = None,
) -> list[Paper]:
    """Daily Papers feed: the latest in trending order, a past period by upvotes. Pass at most one of `date` (YYYY-MM-DD / today / yesterday),
    `week` (YYYY-Www / this / last), or `month` (YYYY-MM / this / last); default is the latest feed."""
    date, week, month = normalize_period(date=date, week=week, month=month)
    params: dict = {"limit": n}
    if date:
        params["date"] = date
    elif week:
        params["week"] = week
    elif month:
        params["month"] = month
    else:
        params["sort"] = "trending"  # with a period, it makes the API ignore the period (2026-12-16)
    data = _get("/api/daily_papers", params).json()
    return [_paper(item["paper"]) for item in data]


def search(query: str, n: int = DEFAULT_SEARCH_N) -> list[Paper]:
    """Hybrid semantic + full-text search over title, authors, and content."""
    data = _get("/api/papers/search", {"q": query, "limit": n}).json()
    return [_paper(item["paper"]) for item in data]


def info(ref: str) -> Paper:
    """Structured metadata for one paper. Raises LookupError for papers not indexed on hf.co."""
    import httpx2 as httpx

    pid = paper_id(ref)
    try:
        return _paper(_get(f"/api/papers/{pid}").json())
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 404:
            raise LookupError(
                f"{pid} is not indexed on hf.co/papers — try `ko arxiv fetch {pid}`"
            ) from None
        raise


def get(ref: str) -> str:
    """Paper content as markdown (from the arxiv HTML version).

    For papers not indexed on hf.co/papers the endpoint silently serves the
    HTML page instead — we detect that and raise LookupError (use `ko arxiv fetch` there).
    """
    import httpx2 as httpx

    pid = paper_id(ref)
    try:
        text = _get(f"/papers/{pid}.md").text
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 404:
            raise LookupError(
                f"{pid} is not indexed on hf.co/papers — try `ko arxiv fetch {pid}`"
            ) from None
        raise
    # indexed papers without an arxiv HTML version fall back to the HF page HTML
    if text.lstrip()[:15].lower().startswith(("<!doctype", "<html")):
        raise LookupError(
            f"no markdown version for {pid} — try `ko arxiv fetch {pid}`"
        )
    return text


def models(
    query: str = "",
    n: int = DEFAULT_SEARCH_N,
    sort: str = "trending",
    author: str | None = None,
    task: str | None = None,
    library: str | None = None,
) -> list[HFModel]:
    """Open-weight models on Hugging Face (`huggingface.co/api/models`)."""
    api_sort = check_model_sort(sort)
    params: dict = {"sort": api_sort, "direction": "-1", "limit": n}
    if query:
        params["search"] = query
    if author:
        params["author"] = author
    if task:
        params["pipeline_tag"] = task
    if library:
        params["library"] = library
    data = _get("/api/models", params).json()
    return [_model(item) for item in data]
