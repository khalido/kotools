"""Reusable agent toolsets — agentic wrappers over ko's CLI modules.

Declared once as `FunctionToolset`s; agents compose the subset they need
(`Agent(toolsets=[web, papers])`). A toolset is stateless and shareable across
any number of agents. Each toolset carries its own `instructions=` so usage
guidance travels with the tools and only appears when the toolset is attached.

Tools return an error note instead of raising — one flaky source (rate limit,
timeout) shouldn't abort a whole run; the model just routes to another source.
"""

from __future__ import annotations

import sys
from typing import Literal

from pydantic_ai.toolsets import FunctionToolset

from ko import arxiv as arxiv_mod
from ko import book as book_mod
from ko import doc as doc_mod
from ko import exa as exa_mod
from ko import hf as hf_mod
from ko import hn as hn_mod
from ko import papers as papers_mod
from ko import tmdb as tmdb_mod
from ko._cli_shared import _BUGS, lazy
from ko.agents import _files as _files_mod
from ko.arxiv import SearchResult as ArxivResult
from ko.config import MissingKeyError
from ko.exa import Category as ExaCategory
from ko.exa import ExaResult
from ko.hf import HFModel, Paper
from ko.hn import CommentHit, Story
from ko.papers import Work

fetch_mod = lazy("fetch")  # defers trafilatura (~78 ms) until fetch_url actually runs


def _try(label: str, fn, *args, **kwargs):
    """Call a source, returning an error note instead of raising — so one flaky source
    doesn't abort a run. Programming errors (TypeError/AttributeError/NameError/ImportError)
    are re-raised, not disguised as 'unavailable': those are our bugs and should surface
    loudly, not send the agent routing around a code defect forever.

    MissingKeyError re-raises for the same reason from the other direction: an unset
    key is *config*, which no amount of model cleverness fixes. Swallowed, the agent
    quietly routes around the tool for the whole run and Ko never learns the key is
    missing — so it aborts the run and lands as one clear line on stderr instead."""
    try:
        return fn(*args, **kwargs)
    except (*_BUGS, MissingKeyError):
        raise
    except Exception as e:
        return f"{label} unavailable ({type(e).__name__}: {e}). Note this and try another source."


# --- web ---
web = FunctionToolset(
    instructions="Web: exa_search finds sources and returns the query-relevant passages of "
    "each hit — enough to judge relevance and pull facts, never the whole page. Search "
    "wide, then read narrow: pass the 1-3 URLs that actually matter to exa_get (several at "
    "once, clean markdown) or fetch_url (any URL, incl. PDFs/arxiv/Wayback). Quote from a "
    "page you read in full, not from a highlight fragment."
)


@web.tool_plain
def exa_search(
    query: str,
    objective: str,
    n: int = 5,
    category: ExaCategory | None = None,
    include_domains: list[str] | None = None,
    exclude_domains: list[str] | None = None,
    since_months: int | None = None,
    start_published_date: str | None = None,
    end_published_date: str | None = None,
) -> list[ExaResult] | dict:
    """Semantic web search. Returns title, URL, date, and `highlights` — the passages most
    relevant to the query, sized by relevance (~2,500 chars a result on average). Highlights
    are for TRIAGE and facts: to read a page in full, pass its URL to exa_get or fetch_url.
    `text` and `summary` come back null here by design. Results cover all time and all
    categories unless you narrow them. It is live: news is searchable within minutes, and
    questions about weather, transit, sports, markets, flights or events get a structured page
    from Exa's library (a table, generated from data, no LLM) at the top. When Exa changed the search (a `site:` or quoted
    phrase matched nothing, so it was dropped), you get {"notices": [...], "results": [...]}
    instead: the results did not honour that restriction.

    Args:
        query: what to retrieve; describe the pages you want, not a bag of keywords, and name the kind of page in it (e.g. 'The Wager book reviews'): that steers results more than the objective does. For a question an official source should settle (a regulation, a filing, a guideline, official statistics), start the query with "Prefer a specific primary or official answer page." Leave it off lookups, how-tos and quick facts, where it swaps the answering page for a generic official one. A phrase in straight double quotes is favoured, not guaranteed: check the page.
        objective: Goal for this search turn; say which documents should rank first, which should be excluded, and what specific facts or figures to pull from them.
        n: how many results (default 5).
        category: focus Exa's index; 'research paper' is the scholarly index.
        include_domains: only these domains, e.g. ['.edu'] or ['github.com']; not with exclude_domains. (Exa does not index reddit.com — use reddit_search for Reddit.)
        exclude_domains: never these domains; not with include_domains (passing both is an error).
        since_months: only pages published in the last N months (shortcut for start_published_date).
        start_published_date: earliest publish date, YYYY-MM-DD; overrides since_months.
        end_published_date: latest publish date, YYYY-MM-DD.
    """
    results = _try(
        "exa_search",
        exa_mod.search,
        query,
        n=n,
        objective=objective,
        category=category,
        include_domains=include_domains,
        exclude_domains=exclude_domains,
        since_months=since_months,
        start_published_date=start_published_date,
        end_published_date=end_published_date,
        with_text=False,
        with_highlights=True,
        with_summary=False,
    )
    if isinstance(results, list) and exa_mod.last_notices:
        return {"notices": exa_mod.last_notices, "results": results}
    return results


@web.tool_plain
def exa_get(urls: list[str]) -> dict[str, str]:
    """Fetch full markdown content for known URLs (via Exa) — the deep-read step after
    exa_search's highlights. Takes several URLs in one call. Untruncated; a URL that
    failed comes back with empty text."""
    result = _try("exa_get", exa_mod.get_contents, urls)
    return result.texts if isinstance(result, exa_mod.Contents) else result


@web.tool_plain
def fetch_url(url: str) -> str:
    """Fetch any URL as clean markdown (articles, PDFs, arxiv, Wayback fallback). Read a page found via search.
    An X post link returns the post and what it quotes or replies to; each costs up to 1.5 cents.
    Substack reader comments are left out. A paid article ends with a note that it may be only the preview.
    A big scan isn't read: over the OCR spend limit, the result says what it would cost, for you to report."""

    def read() -> str:
        try:
            r = fetch_mod.fetch(url, save=False)
            if r.paid_note:  # not in the run's $ budget, which counts model calls
                print(f"[{url}: {r.paid_note}]", file=sys.stderr)
            return f"{r.text}\n\n[{r.warning}]" if r.warning else r.text
        except doc_mod.SpendLimit as e:
            return f"Not read: {e.facts} That spend needs KO's OK; say so in your answer."

    return _try("fetch_url", read)


@web.tool_plain
def reddit_search(
    query: str,
    sub: str | None = None,
    sort: str = "relevance",
    days: int | None = None,
    months: int | None = None,
    n: int = 10,
) -> list[dict] | dict:
    """Search Reddit posts via official app-only OAuth (Exa does not index reddit.com).
    Returns title, subreddit, score, comments, date, and URL; pass a URL to fetch_url to read the thread."""
    from dataclasses import asdict

    from ko import reddit as reddit_mod

    return _try(
        "reddit_search",
        lambda: [asdict(p) for p in reddit_mod.search(query, sub=sub, sort=sort, days=days, months=months, n=n)],
    )


# --- papers ---
papers = FunctionToolset(
    instructions="Papers: arxiv (broad academic) + Hugging Face Daily Papers (trending ML) + "
    "OpenAlex (papers_search covers every publisher, not just arxiv; papers_cites walks the "
    "citation graph). Use the *_fetch/*_get tools to read a paper in full."
)


@papers.tool_plain
def arxiv_search(
    query: str,
    n: int = 5,
    recent: bool = False,
    since_months: int | None = None,
    categories: list[str] | None = None,
) -> list[ArxivResult]:
    """Search arxiv for academic papers by topic. Relevance-ranked by default (`recent=True`
    sorts newest-first; `since_months` filters server-side; `categories` e.g. `['cs.LG']`).
    Searches run one at a time, 3 s apart, and results are cached for 6 hours."""
    return _try(
        "arxiv_search",
        arxiv_mod.search,
        query,
        max_results=n,
        recent=recent,
        since_months=since_months,
        categories=categories,
    )


@papers.tool_plain
def arxiv_fetch(arxiv_id: str, sections: list[str] | None = None) -> str:
    """Read an arxiv paper as markdown by id or URL (HTML→ar5iv, then HF .md, then PDF fallback).
    Pass `sections=['Abstract', 'Methodology', 'Results']` to pull only specific sections."""
    return _try("arxiv_fetch", arxiv_mod.fetch, arxiv_id, sections=sections)


@papers.tool_plain
def papers_search(
    query: str,
    n: int = 5,
    since: int | None = None,
    sort: str = "relevance",
    oa_only: bool = False,
    with_abstract: bool = False,
    semantic: bool = False,
) -> list[Work]:
    """Cross-publisher paper search via OpenAlex: journals, conferences, preprints, books, reports, theses.
    Matches title, abstract and keywords, not full text. Words are ANDed; OR, NOT, ( ) and "phrases" work.
    `semantic=True` matches by meaning instead: give it a plain question or an abstract,
    up to 1,500 characters (max n=50, no `sort`).
    Retracted papers and datasets are left out.
    Filter with `since` (4-digit year), `sort` ('relevance'|'cited'|'recent'), `oa_only=True`,
    or `with_abstract=True` to triage abstracts in one call."""
    return _try(
        "papers_search",
        papers_mod.search,
        query,
        n=n,
        since=since,
        sort=sort,
        oa_only=oa_only,
        with_abstract=with_abstract,
        semantic=semantic,
    )


@papers.tool_plain
def papers_cites(
    ref: str,
    n: int = 10,
    since: int | None = None,
    sort: str = "cited",
    oa_only: bool = False,
) -> list[Work]:
    """Papers citing a given paper (by DOI or arxiv id) — walk the citation graph forward.
    Use `since` (year) + `sort='recent'` to avoid old mega-surveys. Check `is_retracted` before relying on one."""
    return _try("papers_cites", papers_mod.cites, ref, n=n, since=since, sort=sort, oa_only=oa_only)


@papers.tool_plain
def papers_refs(ref: str, n: int = 10) -> list[Work]:
    """A paper's own references (by DOI or arxiv id), most-cited first — walk the citation graph backward
    for foundational work. The other half of snowballing, paired with papers_cites. Drawn from the
    paper's first 100 references, so a long bibliography isn't fully covered."""
    return _try("papers_refs", papers_mod.refs, ref, n=n)


@papers.tool_plain
def papers_get(ref: str) -> Work:
    """Metadata for any paper by DOI/arxiv id (title, authors, year, journal, citations, open-access url, tldr, abstract, is_retracted). Works for journal papers that arxiv_fetch/hf_get can't reach; use to verify a citation is real."""
    return _try("papers_get", papers_mod.get, ref)


@papers.tool_plain
def hf_top(
    n: int = 10,
    date: str | None = None,
    week: str | None = None,
    month: str | None = None,
) -> list[Paper]:
    """Trending Hugging Face Daily Papers by upvotes. Pass at most one of `date` (YYYY-MM-DD),
    `week` (YYYY-Www), or `month` (YYYY-MM); omit all for the latest daily feed."""
    return _try("hf_top", hf_mod.top, n=n, date=date, week=week, month=month)


@papers.tool_plain
def hf_search(query: str, n: int = 5) -> list[Paper]:
    """Search Hugging Face Daily Papers (trending ML research). Only papers featured on hf.co/papers
    are indexed — zero results ≠ the paper doesn't exist (fall back to arxiv_search/papers_search).
    Returns title, upvotes, id, summaries, linked repos/models."""
    return _try("hf_search", hf_mod.search, query, n=n)


@papers.tool_plain
def hf_info(ref: str) -> Paper:
    """Metadata for one Hugging Face paper by arxiv id or url: upvotes, GitHub repo + stars,
    AI summary, and linked models/datasets/spaces."""
    return _try("hf_info", hf_mod.info, ref)


@papers.tool_plain
def hf_get(ref: str) -> str:
    """Read a Hugging Face paper page as markdown by id or url. Use after hf_search for depth."""
    return _try("hf_get", hf_mod.get, ref)


@papers.tool_plain
def hf_models(
    query: str = "",
    n: int = 10,
    sort: Literal["trending", "downloads", "likes", "modified"] = "trending",
    author: str | None = None,
    task: str | None = None,
    library: str | None = None,
) -> list[HFModel]:
    """Search open-weight models on Hugging Face (trending by default, or filter by query, author,
    pipeline task, or library such as gguf/mlx/transformers/vllm). Returns id, downloads, likes,
    pipeline_tag, library, license, last_modified."""
    return _try(
        "hf_models",
        hf_mod.models,
        query=query,
        n=n,
        sort=sort,
        author=author,
        task=task,
        library=library,
    )


# --- news (Hacker News) ---
news = FunctionToolset(
    instructions="Hacker News: practitioner signal — comments carry deployment caveats and "
    "failure reports that papers and blog posts omit, so use hn_discussion to sanity-check "
    "claims found via web/paper search. hn_top for what's hot now, hn_search for a topic's "
    "discussion history."
)


@news.tool_plain
def hn_top(n: int = 10, days: int = 1) -> list[Story]:
    """Top Hacker News stories by points over the last `days` days (days=1 ≈ today's front page). The 'what's hot on HN' tool."""
    return _try("hn_top", hn_mod.top, n=n, days=days)


@news.tool_plain
def hn_front_page(n: int = 10) -> list[Story]:
    """The HN front page *right now* (live), in HN's rank order. Use for 'on HN at this moment'; hn_top instead for a points-ranked window over past days."""
    return _try("hn_front_page", hn_mod.front_page, n=n)


@news.tool_plain
def hn_search(
    query: str,
    n: int = 10,
    years: int = 1,
    by_date: bool = False,
    min_comments: int = 0,
    days: int | None = None,
    tag: Literal["show_hn", "ask_hn"] | None = None,
) -> list[Story]:
    """Search Hacker News stories by keyword. Returns title, url, points, comment count, date.

    Covers the last year by default — pass `days` for recent windows (e.g. days=14) or `years`
    for older topics (0 = all time); an empty result under the default window does NOT mean HN
    never discussed it. `tag` restricts to 'show_hn' or 'ask_hn'.
    Title matches with 20+ points first, by points; if fewer than n, matches anywhere (body, url)
    at any points fill in after them. by_date=True for newest first, any field, no floor.
    min_comments skips stories with no discussion; it narrows on top of the window, so
    start without it and add it only to cut a long list.
    A query starting with http(s):// is a lookup: every submission of that URL (any scheme/www), all time —
    answers 'has this been discussed on HN?'."""
    return _try(
        "hn_search",
        hn_mod.search,
        query,
        n=n,
        years=years,
        by_date=by_date,
        min_comments=min_comments,
        days=days,
        tag=tag,
    )


@news.tool_plain
def hn_search_comments(
    query: str,
    n: int = 10,
    years: int = 1,
    days: int | None = None,
    by_date: bool = False,
) -> list[CommentHit]:
    """Search Hacker News comments directly (useful for practitioner sentiment when no story has
    the topic in its title). Returns comment id, author, text, story_id, story_title, created_at."""
    return _try(
        "hn_search_comments",
        hn_mod.search_comments,
        query,
        n=n,
        years=years,
        days=days,
        by_date=by_date,
    )


@news.tool_plain
def hn_discussion(
    story_id: str, max_comments: int = 30, max_depth: int | None = None
) -> dict:
    """Fetch a Hacker News story + its comment thread (community discussion) by story id.
    Returns the first `max_comments` comments in thread order (0 = the whole thread); ~25 is
    plenty for the gist, since each comment costs tokens. Set `max_depth=1` on huge threads to
    keep top-level comments and direct replies instead of burning the budget on one subthread.
    An empty `comments` list means nobody commented: don't retry. Link a story as
    https://news.ycombinator.com/item?id=<id>."""

    def _do():
        story, comments = hn_mod.item(story_id, max_comments=max_comments, max_depth=max_depth)
        out: dict = {
            "title": story.title,
            "url": story.url,
            "author": story.author,
            "points": story.points,
            "comments": [
                {"author": c.author, "depth": c.depth, "text": c.text} for c in comments
            ],
        }
        if story.text:
            out["text"] = story.text
        return out

    return _try("hn_discussion", _do)


# --- files (read-only, confined to ~/code — the repo-explorer's tools) ---
files = FunctionToolset(
    instructions="Files: read-only access under the code root. Survey cheap first "
    "(list_dir/glob), grep to locate, read_file the few files that matter. Listings "
    "show ≈token sizes — a small file (under ~2k tok) is cheaper to read whole in one "
    "call than to grep. All paths are relative to the code root; .git and hidden dirs "
    "are off-limits."
)


@files.tool_plain
def list_dir(path: str = ".") -> str:
    """List a directory under the code root: subdirs first ('name/'), then files with
    sizes. Hidden entries skipped; capped at 200. Start here to orient in a repo."""
    return _files_mod.list_dir(path)


@files.tool_plain
def read_file(path: str, offset: int = 0, limit: int = 400) -> str:
    """Read a file's text with line numbers (cite findings as file:line). Returns at
    most `limit` lines from `offset` — a continuation pointer appears when truncated.
    Binary files return a placeholder."""
    return _files_mod.read_file(path, offset=offset, limit=limit)


@files.tool_plain
def grep(
    pattern: str,
    path: str = ".",
    glob: str | None = None,
    limit: int = 100,
    context: int = 0,
    files_only: bool = False,
) -> str:
    """Regex-search file CONTENTS (ripgrep: smart-case, .gitignore respected) under
    `path`. Returns `file:line: text`, at most `limit` matches (default 100, max 200).
    `context=N` shows N lines around each match (max 10) — often saves a read_file.
    `files_only=True` returns just the matching file paths (survey mode). Narrow with
    `glob` (e.g. '*.py') or a deeper path when truncated."""
    return _files_mod.grep(
        pattern,
        path=path,
        glob=glob,
        limit=limit,
        context=context,
        files_only=files_only,
    )


@files.tool_plain
def glob(pattern: str, path: str = ".") -> str:
    """Find files by NAME glob pattern (e.g. '*.md', '**/agent*.py') under `path`;
    .gitignore respected, hidden dirs (.git/.venv, installed packages) excluded,
    capped at 200. Use to map a repo's shape before reading anything."""
    return _files_mod.glob(pattern, path=path)


# --- AI models (Vercel AI Gateway catalog + HN) ---
ai_models = FunctionToolset(
    instructions="For a question about an AI model (a release, its price, speed, or reception), "
    "call model_info first: it resolves the newest version and gives facts, hosts and HN threads; "
    "then dig with hn_discussion, papers/hf, and reddit_search or exa_search for "
    "hands-on reports)."
)


@ai_models.tool_plain
def model_info(name: str, years: int = 1) -> dict:
    """Look up an AI model by name, fuzzy ('sonnet', 'glm flash', 'kimi'): the NEWEST matching
    model on Vercel AI Gateway with release date, $/M-token prices (the cheapest host's listed
    price), context, every host's last-hour speed (first-token latency, tokens/s), other matching
    ids, and up to 3 HN threads from the last `years` (0 = all time) by points, each with its
    top-ranked comment and reply (full text). Deterministic, no LLM."""
    from dataclasses import asdict

    from ko import models as models_mod

    def _do():
        info = asdict(models_mod.info(name, years=years))
        info.pop("description", None)  # marketing copy; the facts are in the fields
        return info

    return _try("model_info", _do)


# --- packages (npm / PyPI via deps.dev + GitHub) ---
packages = FunctionToolset(
    instructions="For a question about an npm or PyPI package (is it maintained, safe, worth "
    "using, what changed), call pkg_info first. Few GitHub stars, no releases in a year, or "
    "advisories on the version in use are the warning signs to report."
)


@packages.tool_plain
def pkg_info(name: str) -> list[dict]:
    """Look up an npm or PyPI package by exact name ('npm:x' / 'pypi:x' to pick; '@scope/x' is
    npm; else both are tried and every match returned): the registry's latest version and date,
    the version uv/npm would pick under KO's release-age floor (a day), the version locked in the
    current repo, advisories on latest and on the locked version, licence, GitHub stars, last
    push, releases in the last year, weekly downloads, and the first lines of the latest release
    notes with their link. Deterministic, no LLM."""
    from dataclasses import asdict

    from ko import pkg as pkg_mod

    return _try("pkg_info", lambda: [asdict(p) for p in pkg_mod.info(name)])


# --- tmdb (movies / TV) + books ---
tmdb = FunctionToolset(
    instructions="Movies/TV/books: tv_lookup gives a title's card (rating, Australian classification, "
    "cast, Australian cinema dates or series status, trailer) and where to stream in Australia, "
    "KO's own services marked; tv_reviews and book_lookup bring critics' reviews; "
    "now_in_cinemas lists what's showing in Australia."
)


def _card(t) -> dict:
    return {
        "title": t.title, "year": t.year, "kind": t.kind, "rating": t.rating,
        "certification_au": t.certification, "runtime_min": t.runtime, "genres": t.genres,
        "director_or_creators": t.people, "cast": t.cast, "overview": t.overview,
        "au_cinema_release": t.cinema_date, "au_digital_release": t.digital_date,
        "series_status": t.status, "seasons": t.seasons, "next_episode": t.next_episode,
        "providers_au": t.providers, "kos_services": tmdb_mod.mine(t),
        "trailer": t.trailer, "imdb_id": t.imdb_id, "url": t.url, "watch_link": t.watch_link,
    }


@tmdb.tool_plain
def tv_lookup(title: str, kind: str | None = None, year: int | None = None) -> dict:
    """Look up a movie or TV show: its card and Australian watch providers. The top match
    (most popular across movies and TV) gets the full card; others are listed by name.

    Args:
        title: the movie or show's title.
        kind: 'movie' or 'tv' to disambiguate.
        year: release year, to pin one of several with the same name.
    """

    def _do():
        top, others = tmdb_mod.lookup(title, kind=kind, year=year)
        if not top:
            return {"found": False, "query": title}
        return {"found": True, **_card(top),
                "other_matches": [{"title": t.title, "year": t.year, "kind": t.kind} for t in others[:5]]}

    return _try("tv_lookup", _do)


@tmdb.tool_plain
def tv_reviews(title: str, kind: str | None = None, year: int | None = None, n: int = 5) -> dict:
    """Critics' reviews of a movie or TV show: finds the title on TMDB, then searches the web
    for reviews of that exact title and year. Each review comes with its relevant passages.

    Args:
        title: the movie or show's title.
        kind: 'movie' or 'tv' to disambiguate.
        year: release year, to pin one of several with the same name.
        n: how many reviews (default 5).
    """

    def _do():
        top, _ = tmdb_mod.lookup(title, kind=kind, year=year)
        if not top:
            return {"found": False, "query": title}
        return {"found": True, "title": top.title, "year": top.year, "kind": top.kind,
                "reviews": tmdb_mod.reviews(top, n=n)}

    return _try("tv_reviews", _do)


@tmdb.tool_plain
def now_in_cinemas() -> list[dict]:
    """Films TMDB lists as now playing in Australian cinemas, most popular first (20). It's a
    release-date window, not a screenings list: say "probably still showing", not "showing"."""

    def _do():
        return [{"title": t.title, "year": t.year, "rating": t.rating, "url": t.url}
                for t in tmdb_mod.now_playing()]

    return _try("now_in_cinemas", _do)


@tmdb.tool_plain
def book_lookup(title: str, n: int = 5) -> dict:
    """A book: which one it is (Open Library: authors, year, description, subjects) and its
    critical reviews from the web, each with its relevant passages.

    Args:
        title: the book's title, optionally with the author.
        n: how many reviews (default 5).
    """

    from dataclasses import asdict

    def _do():
        found = book_mod.find(title)
        book = None
        if found:
            details = _try("book_details", book_mod.details, found)  # a failure keeps the match
            book = {**asdict(found), "url": found.url}
            if isinstance(details, str):
                book["details_note"] = details
        return {"book": book, "reviews": book_mod.reviews(title, found, n=n)}

    return _try("book_lookup", _do)


# --- command allowlist: a tool is offered only when the ko command it mirrors is enabled ---
# (`[commands] enabled` in config.toml; config.command_enabled owns the answer). `files` has no
# command twin: it belongs to `ko ai` itself. tests/test_commands_enabled.py checks every tool is here.
TOOL_COMMAND = {
    "exa_search": "exa", "exa_get": "exa", "fetch_url": "fetch", "reddit_search": "reddit",
    "arxiv_search": "arxiv", "arxiv_fetch": "arxiv",
    "papers_search": "papers", "papers_cites": "papers", "papers_refs": "papers", "papers_get": "papers",
    "hf_top": "hf", "hf_search": "hf", "hf_info": "hf", "hf_get": "hf", "hf_models": "hf",
    "hn_top": "hn", "hn_front_page": "hn", "hn_search": "hn", "hn_search_comments": "hn", "hn_discussion": "hn",
    "model_info": "models", "pkg_info": "pkg",
    "tv_lookup": "tv", "tv_reviews": "tv", "now_in_cinemas": "tv", "book_lookup": "book",
}


def gated(toolset: FunctionToolset) -> FunctionToolset:
    """`toolset` minus the tools whose command the allowlist turned off."""
    from ko import config

    return toolset.filtered(lambda _ctx, tool: config.command_enabled(TOOL_COMMAND[tool.name]))
