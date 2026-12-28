"""Research/content cluster CLI commands: arxiv, exa, hf, hn, papers, x, plus root-level tv/fetch/doc."""

from __future__ import annotations

import json
import re
import sys
from dataclasses import asdict
from pathlib import Path

import typer

from ._cli_shared import (
    _BUGS,
    PANEL_EVERYDAY,
    PANEL_META,
    PANEL_WEB,
    _big,
    _die,
    _emit_json,
    _fmt_day,
    _link,
    _NetTyper,
    _no_results,
    _table,
    _tsv_cell,
    _write_doc,
    app,
    lazy,
)

arxiv_mod = lazy("arxiv")
doc_mod = lazy("doc")
exa_mod = lazy("exa")
flight_mod = lazy("flight")
fetch_mod = lazy("fetch")
hf_mod = lazy("hf")
hn_mod = lazy("hn")
llms_mod = lazy("llms")
papers_mod = lazy("papers")
pkg_mod = lazy("pkg")
polymarket_mod = lazy("polymarket")
reddit_mod = lazy("reddit")
tmdb_mod = lazy("tmdb")
book_mod = lazy("book")
x_mod = lazy("x")
yt_mod = lazy("yt")

# --- sub-apps ---

arxiv_app = _NetTyper(
    help="arXiv preprint search, metadata (`info`), and paper → markdown (`fetch`) (no auth). "
    "Bare `ko arxiv <id|url>` = `info`. "
    "See also: `ko hf` (trending AI papers + models), `ko papers` (cross-publisher + citations).",
    no_args_is_help=True,
)
app.add_typer(
    arxiv_app,
    name="arxiv",
    short_help="arXiv preprint search, metadata, and paper → markdown.",
    rich_help_panel=PANEL_WEB,
)

exa_app = _NetTyper(
    help="exa semantic web search + URL → markdown (EXA_API_KEY required). "
    "`search` --summary/--long/--type/--category/--max-age-hours; `ko prompt exa` for the guide.",
    no_args_is_help=True,
)
app.add_typer(
    exa_app,
    name="exa",
    short_help="Exa semantic web search + URL → markdown (EXA_API_KEY).",
    rich_help_panel=PANEL_WEB,
)

hf_app = _NetTyper(
    help="Hugging Face papers (daily/weekly/monthly feed, search, metadata, markdown) + open-weight models (no auth). "
    "Bare `ko hf` = `top`; `ko hf <arxiv-id>` = `info`. "
    "See also: `ko arxiv` (all preprints), `ko papers` (OpenAlex/S2 citations), `ko models` (hosted API models).",
)
app.add_typer(
    hf_app,
    name="hf",
    short_help="Hugging Face trending AI papers + open-weight models.",
    rich_help_panel=PANEL_WEB,
)

polymarket_app = _NetTyper(
    help="Prediction-market odds from Polymarket (no key).\n\n"
    "ko polymarket — what's trading now\n\n"
    "ko polymarket australia election — search: keywords, not questions\n\n"
    "ko polymarket tags elect — find tag names (site sections like politics, sports, crypto are tags)\n\n"
    "ko polymarket topic australia elections — every open event with all the tags, narrowest first\n\n"
    "ko polymarket show <url> — one event, every market",
)
app.add_typer(
    polymarket_app,
    name="polymarket",
    short_help="Prediction-market odds from Polymarket (alias: ko odds).",
    rich_help_panel=PANEL_EVERYDAY,
)
app.add_typer(polymarket_app, name="odds", hidden=True)  # the job's name; `polymarket` carries the help

reddit_app = _NetTyper(
    help="Reddit search + comment threads via official app-only OAuth (REDDIT_CLIENT_ID + REDDIT_CLIENT_SECRET). "
    "Bare `ko reddit <keywords>` = `search`; `ko reddit <reddit-url>` = `thread`.",
    no_args_is_help=True,
)
app.add_typer(
    reddit_app,
    name="reddit",
    short_help="Reddit search + threads via app-only OAuth.",
    rich_help_panel=PANEL_WEB,
)

hn_app = _NetTyper(
    help="Hacker News top stories, search (stories + comments), and discussions via Algolia (no auth). "
    "Bare `ko hn` = `top`; `ko hn <id|url>` = `item`.",
)
app.add_typer(
    hn_app,
    name="hn",
    short_help="Hacker News top stories, search (stories + comments), and threads.",
    rich_help_panel=PANEL_WEB,
)

papers_app = _NetTyper(
    help="Cross-publisher paper search + citation graph via OpenAlex (free "
    "OPENALEX_API_KEY: ~1,000 searches a day, ~100 without; S2_API_KEY adds tldr/similar). Takes DOIs, arxiv ids, or OpenAlex W-ids. "
    "See also: `ko hf` (daily AI papers), `ko arxiv` (raw arXiv search/markdown).",
    no_args_is_help=True,
)
app.add_typer(
    papers_app,
    name="papers",
    short_help="Cross-publisher paper search + citation graph (OpenAlex / S2).",
    rich_help_panel=PANEL_WEB,
)

_ENGINE_HELP = (
    "OCR engine: a gateway vision model id (`llm` = the default, DeepSeek v4.1 Flash; paid) | "
    "vision (Apple, free) | tesseract; else `\\[ocr] engine`"
)
ocr_app = _NetTyper(help="OCR server for liteparse (`ko doc` starts its own when none is up).", no_args_is_help=True)
app.add_typer(
    ocr_app,
    name="ocr",
    short_help="Local OCR HTTP server for liteparse.",
    rich_help_panel=PANEL_META,
)

pkg_app = _NetTyper(
    help="npm, PyPI, or GitHub (`owner/repo`) packages: `ko pkg <name>...` (or `info`) (no key).",
    no_args_is_help=True,
)
app.add_typer(
    pkg_app,
    name="pkg",
    short_help="npm / PyPI / GitHub repo versions, advisories, and release notes.",
    rich_help_panel=PANEL_WEB,
)

x_app = _NetTyper(
    help="X (Twitter) posts via the official XDK (X_BEARER_TOKEN required, paid tier for reads).",
    no_args_is_help=True,
)
app.add_typer(
    x_app,
    name="x",
    short_help="X (Twitter) posts, search, lists, and user timelines (X_BEARER_TOKEN).",
    rich_help_panel=PANEL_WEB,
)

yt_app = _NetTyper(
    help="YouTube: transcripts (no auth) and video/channel metadata (GOOGLE_CLOUD_API_KEY). "
    "`ko yt <url>` is the transcript.",
    no_args_is_help=True,
)
app.add_typer(
    yt_app,
    name="yt",
    short_help="YouTube transcripts, write-ups (-s), and channel uploads.",
    rich_help_panel=PANEL_WEB,
)


# --- arxiv commands ---


@arxiv_app.command("search")
def arxiv_search(
    query: list[str] | None = typer.Argument(
        None, help="arxiv search query (words joined with spaces; optional when --cat is set)"
    ),
    cat: list[str] | None = typer.Option(
        None, "--cat", "-c", help="arXiv category filter (e.g. cs.LG, physics.ao-ph); repeatable"
    ),
    recent: bool = typer.Option(
        False,
        "--recent",
        "-r",
        help="sort newest-first instead of by relevance (pair with --cat like 'cs.LG'). Applies an 18-month window.",
    ),
    since: int = typer.Option(
        None,
        "--since",
        "-s",
        help="restrict to the last N months (server-side submittedDate filter)",
    ),
    n: int = typer.Option(20, "--n", "-n", min=1, help="max results to return (up to 1000)"),
    long: bool = typer.Option(False, "--long", "-l", help="include abstract summary"),
    as_json: bool = typer.Option(False, "--json", help="emit JSON instead of text"),
) -> None:
    """Search arxiv, relevance-ranked (use --recent for newest-first, --cat to filter categories).
    Runs one request at a time across all ko processes; results are cached for 6 hours.
    For cross-publisher journal search + citations, `ko papers search`."""
    q = " ".join(query or []).strip()
    if not q and not cat:
        _die("give a search query or --cat category", as_json=as_json, code="usage")
    try:
        results = arxiv_mod.search(q, max_results=n, recent=recent, since_months=since, categories=cat)
    except ValueError as e:
        _die(str(e), as_json=as_json, code="usage")
    if not results:
        what = f" for '{q}'" if q else ""
        if cat:
            what += f" in {', '.join(cat)}"
        _no_results(f"No results{what}.", as_json)
    if as_json:
        _emit_json(results)
        return
    for r in results:
        date = r.published.strftime("%Y-%m-%d")
        tag = f"  [{r.primary_category}]" if r.primary_category else ""
        authors = ", ".join(r.authors[:3]) + (" et al." if len(r.authors) > 3 else "")
        typer.echo(f"{r.short_id}  {date}{tag}  {r.title}")
        meta = " · ".join(x for x in (authors, r.journal_ref or r.comment) if x)
        if meta:
            typer.echo(f"  {meta}")
        if long:
            typer.echo(f"  {r.summary[:400]}{'…' if len(r.summary) > 400 else ''}")
        typer.echo("")


@arxiv_app.command("info")
def arxiv_info(
    ref: str = typer.Argument(..., help="arXiv id, `arxiv:...`, or arXiv/HF URL"),
    as_json: bool = typer.Option(False, "--json", help="emit JSON object"),
) -> None:
    """Metadata and abstract for one arXiv paper (shortcut: `ko arxiv <id|url>`)."""
    try:
        pid = arxiv_mod.paper_id(ref)
    except ValueError as e:
        _die(str(e), as_json=as_json, code="usage")
    r = arxiv_mod.info(pid)
    if as_json:
        _emit_json(r)
        return
    date = r.published.strftime("%Y-%m-%d")
    cats = ", ".join(r.categories) if r.categories else r.primary_category
    typer.echo(f"{r.title}  ({r.short_id}, {date})")
    if r.authors:
        authors = ", ".join(r.authors[:8]) + (" et al." if len(r.authors) > 8 else "")
        typer.echo(authors)
    bits = [b for b in (cats, r.journal_ref, r.comment) if b]
    if bits:
        typer.echo(" · ".join(bits))
    typer.echo(r.abs_url)
    if r.doi:
        typer.echo(f"doi: {r.doi}")
    if r.summary:
        typer.echo(f"\n{r.summary}")


@arxiv_app.command("fetch")
def arxiv_fetch(
    arxiv_id: str = typer.Argument(
        ..., help="arxiv id or URL, e.g. 2604.02460, 2604.02460v1, or https://arxiv.org/abs/..."
    ),
    sections: list[str] | None = typer.Option(
        None,
        "--sections",
        "-s",
        help="only include named sections (comma-separated or repeatable, e.g. 'Abstract,Method,Results')",
    ),
    tree: bool = typer.Option(
        False, "--tree", help="prepend the paper's section outline tree (HTML render only)"
    ),
    out: Path = typer.Option(
        None,
        "--out",
        "-o",
        help="write markdown to this path; prints to stdout if omitted",
    ),
) -> None:
    """Fetch a paper as markdown (in-process arxiv2md HTML→ar5iv, then HF .md, then PDF fallback)."""
    try:
        pid = arxiv_mod.paper_id(arxiv_id)
    except ValueError as e:
        _die(str(e), code="usage")
    sec_list = [part.strip() for raw in (sections or []) for part in raw.split(",") if part.strip()]
    content = arxiv_mod.fetch(pid, sections=sec_list or None, include_tree=tree)
    if arxiv_mod.last_source and arxiv_mod.last_source != "arxiv-html":
        typer.echo(f"[fallback: {arxiv_mod.last_source}]", err=True)
    _write_doc(content, out)


# --- exa helpers ---


def _parse_domains(value: str | None) -> list[str] | None:
    if not value:
        return None
    return [d.strip() for d in value.split(",") if d.strip()]


# --- exa commands ---


def _print_hits(results: list, long: bool = False) -> None:
    """Exa hits as text: title · date, URL, then each highlight passage (or the summary /
    `long` text excerpt). Shared by `ko exa search`, `ko book` and `ko tv --reviews`."""
    for r in results:
        day = _fmt_day(r.published_date)
        title = " ".join((r.title or r.url).split())  # collapse stray newlines in the title
        typer.echo(f"{title}{'  ·  ' + day if day else ''}")
        typer.echo(f"  {r.url}")
        if r.highlights:  # render each highlight passage on its own line
            for h in r.highlights:
                typer.echo(f"  • {' '.join(h.split())}")
            typer.echo("")
            continue
        blurb = (r.text if long else None) or r.summary
        if blurb:
            if long and r.text:
                typer.echo(f"  {r.text.strip()}")
            else:
                excerpt = " ".join(blurb.split())
                if excerpt.startswith("Summary:"):  # Exa sometimes prefixes its summary
                    excerpt = excerpt[len("Summary:") :].lstrip(" -")
                typer.echo(f"  {excerpt[:240]}{'…' if len(excerpt) > 240 else ''}")
        typer.echo("")


@exa_app.command("search")
# Top-level alias under the name the whole ecosystem uses for this capability (Claude Code's
# WebSearch, the Anthropic API's web_search, every MCP server's web_search). `exa` names the
# vendor — right for the group, wrong as the only spelling of "search the web". Visible here
# because it lands in a different listing than `ko exa search`, not a duplicate of it.
@app.command(
    "websearch",
    short_help="Semantic web search via Exa (alias of ko exa search).",
    rich_help_panel=PANEL_WEB,
)
def exa_search(
    query: list[str] = typer.Argument(..., help="semantic search query (multiple words need no quotes)"),
    n: int = typer.Option(10, "--n", "-n", help="max results"),
    domains: str = typer.Option(
        None,
        "--domains",
        "-d",
        help="comma-separated include domains (e.g. '.edu' or 'unsw.edu.au,sydney.edu.au')",
    ),
    exclude: str = typer.Option(
        None, "--exclude", help="comma-separated exclude domains"
    ),
    days: int = typer.Option(
        None,
        "--days",
        help="ergonomic shortcut: results published within the last N days",
    ),
    since: int = typer.Option(
        None,
        "--since",
        "-s",
        help="ergonomic shortcut: results published within the last N months",
    ),
    start_date: str = typer.Option(
        None, "--start-date", help="publish date floor (YYYY-MM-DD)"
    ),
    end_date: str = typer.Option(
        None, "--end-date", help="publish date ceiling (YYYY-MM-DD)"
    ),
    objective: str = typer.Option(
        None, "--objective", help="goal for ranking/extracting passages (Exa's agent steering field)"
    ),
    search_type: str = typer.Option(
        None,
        "--type",
        "-t",
        help="search algorithm: auto (default), lite (cheapest, cached pages), deep-lite, deep, "
        "deep-reasoning; legacy: fast, instant, neural.",
    ),
    category: str = typer.Option(
        None,
        "--category",
        help="focus on a data category: 'research paper' (the scholarly index — upgrades the "
        "--domains .edu workflow), news, company, pdf, 'personal site', 'financial report', people.",
    ),
    max_age_hours: int = typer.Option(
        None,
        "--max-age-hours",
        help="freshness of cached content: 0 = always live-crawl, -1 = cached only, "
        "omitted = live-crawl only as a fallback.",
    ),
    summary: bool = typer.Option(
        False, "--summary", help="a short blurb per result instead of highlights (an LLM call each: ~$0.001 a result extra)"
    ),
    _highlights: bool = typer.Option(False, "--highlights", hidden=True),  # the default now; kept for old scripts
    no_text: bool = typer.Option(
        False, "--no-text", help="skip content entirely (fastest; title + url + date only)"
    ),
    long: bool = typer.Option(False, "--long", "-l", help="fetch the full page text excerpt, not just highlights"),
    as_json: bool = typer.Option(False, "--json", help="emit JSON instead of text"),
) -> None:
    """Semantic web search (Exa); each hit shows its query-relevant passages (--summary for a blurb,
    --long for full text, --no-text for none). Alias: `ko websearch`.

    Live data too: news within minutes of publication, and structured pages from Exa's library (weather, transit, sports, markets, flights, events) at the top, e.g. `ko exa search "Sydney weather this weekend"`.
    """
    if search_type is not None and search_type not in exa_mod.SEARCH_TYPES:
        _die(
            f"invalid --type {search_type!r}; choose one of: {', '.join(exa_mod.SEARCH_TYPES)}",
            as_json=as_json,
            code="usage",
        )
    if category is not None and category not in exa_mod.CATEGORIES:
        _die(
            f"invalid --category {category!r}; choose one of: {', '.join(exa_mod.CATEGORIES)}",
            as_json=as_json,
            code="usage",
        )
    if sum((no_text, summary, long)) > 1:  # each picks what a hit carries; refuse before spending a call
        _die("--no-text, --summary and --long each pick what a hit shows; use one", as_json=as_json, code="usage")
    if domains and exclude:  # Exa's API rejects both; catch it here so it's a usage error (2)
        _die(
            "--domains and --exclude are mutually exclusive — Exa's API rejects both at once",
            as_json=as_json,
            code="usage",
        )
    if days is not None and since is not None:
        _die("pass either --days or --since, not both", as_json=as_json, code="usage")
    q = " ".join(query)
    results = exa_mod.search(
        q,
        n=n,
        include_domains=_parse_domains(domains),
        exclude_domains=_parse_domains(exclude),
        since_days=days,
        since_months=since,
        start_published_date=start_date,
        end_published_date=end_date,
        type=search_type,
        category=category,
        max_age_hours=max_age_hours,
        objective=objective,
        with_text=long,
        with_highlights=not (no_text or summary or long),
        with_summary=summary and not no_text,
    )
    if note := exa_mod.cost_note():
        typer.echo(note, err=True)
    for notice in exa_mod.last_notices:
        typer.echo(f"[exa notice] {notice}", err=True)
    if not results:
        _no_results(f"No results for '{q}'.", as_json)
    if as_json:
        _emit_json(results)
        return
    _print_hits(results, long=long)


@app.command("news", short_help="Recent news on a topic, newest first (Exa).", rich_help_panel=PANEL_WEB)
def news(
    topic: list[str] = typer.Argument(..., help="what the news is about, in plain words"),
    days: int | None = typer.Option(None, "--days", "-d", min=1, help="how far back, in days (default 7)"),
    n: int = typer.Option(10, "--n", "-n", help="max articles"),
    as_json: bool = typer.Option(False, "--json", help="array of {url, title, published_date, highlights, …}, newest first"),
) -> None:
    """Recent news coverage of a topic: date, outlet, headline and the key passage, newest first.

    `ko exa search` worded for news, limited to the last --days. e.g. `ko news Exa funding -d 2`
    """
    from urllib.parse import urlparse

    q = " ".join(topic)
    days = days or exa_mod.NEWS_DAYS  # the module owns the default; reading it at import would load Exa
    results = exa_mod.news(q, days=days, n=n)
    if note := exa_mod.cost_note():
        typer.echo(note, err=True)
    for notice in exa_mod.last_notices:
        typer.echo(f"[exa notice] {notice}", err=True)
    span = "the last day" if days == 1 else f"the last {days} days"
    if not results:
        _no_results(f"No news on '{q}' from {span}.", as_json)
    typer.echo(f"[news: {len(results)} from {span}, newest first]", err=True)
    if as_json:
        _emit_json(results)
        return
    for r in results:
        outlet = urlparse(r.url).netloc.removeprefix("www.")
        title = " ".join((r.title or r.url).split())
        typer.echo(f"{_fmt_day(r.published_date) or 'undated'}  {outlet}  {title}")
        if r.highlights:
            passage = " ".join(re.sub(r"(?m)^#+\s", "", r.highlights[0]).split())
            typer.echo(f"  {passage[:240]}{'…' if len(passage) > 240 else ''}")
        typer.echo(f"  {r.url}\n")


@exa_app.command("get")
def exa_get(
    urls: list[str] = typer.Argument(..., help="one or more URLs to fetch"),
    out: Path = typer.Option(
        None, "--out", "-o", help="write combined markdown to this path"
    ),
    as_json: bool = typer.Option(False, "--json", help="emit JSON array of {url, text, status}"),
) -> None:
    """Fetch clean markdown for known URLs. Prints concatenated markdown to stdout by default."""
    result = exa_mod.get_contents(urls)
    if note := exa_mod.cost_note():
        typer.echo(note, err=True)
    # A URL can come back present-but-empty (Exa returns HTTP 200 with a per-URL status even
    # on failure); treat both "absent" and "empty text" as failed so agents see a partial run.
    got = {u: t for u, t in result.texts.items() if t}
    failed = [u for u in urls if u not in got]
    reasons = {s.url: s.status for s in result.statuses if s.status and s.status != "success"}
    if failed:  # don't let failed URLs vanish silently — an agent should know it's partial
        detail = ", ".join(f"{u} ({reasons[u]})" if u in reasons else u for u in failed)
        note = f"fetched {len(got)} of {len(urls)}; no content for: {detail}"
        typer.echo(f"[{note}]", err=True)
    if as_json:
        rows = [
            {"url": u, "text": result.texts.get(u, ""), "status": reasons.get(u, "success" if u in got else "empty")}
            for u in urls
        ]
        typer.echo(json.dumps(rows, ensure_ascii=False))
        if not got:
            raise typer.Exit(1)
        return
    if not got:  # all URLs failed → runtime error (no output to give)
        _die(f"no content returned for any of the {len(urls)} URL(s)")
    sections = [f"# {url}\n\n{text}" for url, text in got.items()]
    combined = "\n\n---\n\n".join(sections)
    _write_doc(combined, out)


# --- hf helpers ---


def _echo_papers(papers: list[hf_mod.Paper], as_json: bool, long: bool) -> None:
    if as_json:
        typer.echo(json.dumps([{**asdict(p), "hf_url": p.hf_url} for p in papers], default=str))
        return
    for p in papers:
        date = p.published_at.strftime("%Y-%m-%d")
        code_badge = ""
        if p.github_repo and not long:
            code_badge = f"  [★{_big(p.github_stars)}]" if p.github_stars else "  [code]"
        typer.echo(f"{p.id}  {p.upvotes:>4}▲  {date}  {p.title}{code_badge}")
        if long:
            if p.github_repo:
                stars = f"  ({p.github_stars:,}★)" if p.github_stars else ""
                typer.echo(f"  code: {p.github_repo}{stars}")
            if p.ai_summary or p.summary:
                raw = (p.ai_summary or p.summary).replace("\n", " ").strip()
                excerpt = raw[:400] + ("…" if len(raw) > 400 else "")
                typer.echo(f"  {excerpt}")
            typer.echo("")


def _echo_hf_models(models: list[hf_mod.HFModel], as_json: bool) -> None:
    if as_json:
        typer.echo(json.dumps([{**asdict(m), "hf_url": m.hf_url} for m in models], default=str))
        return
    for m in models:
        date = m.last_modified.strftime("%Y-%m-%d") if m.last_modified else ""
        meta = [
            p
            for p in (m.pipeline_tag, m.library, m.license, date, "gated" if m.gated else "")
            if p
        ]
        tail = f"  {' · '.join(meta)}" if meta else ""
        typer.echo(f"{m.id}  {_big(m.downloads):>6}↓  {_big(m.likes)}♥{tail}")
        typer.echo(f"  {m.hf_url}\n")


# --- hf commands ---


@hf_app.command("top")
def hf_top(
    n: int = typer.Option(10, "--n", "-n", min=1, help="how many papers"),
    date: str | None = typer.Option(
        None, "--date", "-d", help="YYYY-MM-DD, 'today', or 'yesterday' (default: latest)"
    ),
    week: str | None = typer.Option(
        None, "--week", "-w", help="YYYY-Www (e.g. 2026-W49), 'this', or 'last'"
    ),
    month: str | None = typer.Option(
        None, "--month", "-m", help="YYYY-MM (e.g. 2026-12), 'this', or 'last'"
    ),
    long: bool = typer.Option(False, "--long", "-l", help="include summary excerpt and code link"),
    as_json: bool = typer.Option(False, "--json", help="emit JSON instead of text"),
) -> None:
    """Daily Papers by upvotes (trending). Supports `--date`, `--week`, or `--month`. First column is the arxiv id."""
    try:
        date, week, month = hf_mod.normalize_period(date=date, week=week, month=month)
    except ValueError as e:
        _die(str(e), as_json=as_json, code="usage")
    papers = hf_mod.top(n=n, date=date, week=week, month=month)
    if not papers:
        period = date or week or month or "latest"
        _no_results(f"No Hugging Face papers for {period}.", as_json)
    _echo_papers(papers, as_json, long)


@hf_app.command("search")
def hf_search(
    query: list[str] = typer.Argument(..., help="search query (semantic + full-text; words joined)"),
    n: int = typer.Option(10, "--n", "-n", min=1, help="max results"),
    long: bool = typer.Option(False, "--long", "-l", help="include summary excerpt and code link"),
    as_json: bool = typer.Option(False, "--json", help="emit JSON instead of text"),
) -> None:
    """Search AI papers on hf.co/papers (covers title, authors, content)."""
    q = " ".join(query).strip()
    if not q:
        _die("query cannot be empty", as_json=as_json, code="usage")
    results = hf_mod.search(q, n=n)
    if not results:
        _no_results(f"No results for '{q}'.", as_json)
    _echo_papers(results, as_json, long)


@hf_app.command("info")
def hf_info(
    ref: str = typer.Argument(..., help="arxiv id, arxiv URL, or hf.co/papers URL"),
    as_json: bool = typer.Option(False, "--json", help="emit JSON instead of text"),
) -> None:
    """One paper's metadata: upvotes, github + stars, AI summary, linked models/datasets/spaces."""
    try:
        pid = hf_mod.paper_id(ref)
    except ValueError as e:
        _die(str(e), as_json=as_json, code="usage")
    p = hf_mod.info(pid)
    if as_json:
        typer.echo(json.dumps({**asdict(p), "hf_url": p.hf_url}, default=str))
        return
    typer.echo(f"{p.title}  ({p.upvotes}▲, {p.published_at.strftime('%Y-%m-%d')})")
    typer.echo(p.hf_url)
    if p.github_repo:
        typer.echo(f"code: {p.github_repo}  ({p.github_stars:,}★)")
    if p.project_page:
        typer.echo(f"project: {p.project_page}")
    for label, ids in [
        ("models", p.linked_models),
        ("datasets", p.linked_datasets),
        ("spaces", p.linked_spaces),
    ]:
        if ids:
            typer.echo(f"{label}: {', '.join(ids)}")
    if p.ai_summary or p.summary:
        typer.echo(f"\n{p.ai_summary or p.summary}")


@hf_app.command("get")
def hf_get(
    ref: str = typer.Argument(..., help="arxiv id, arxiv URL, or hf.co/papers URL"),
    out: Path = typer.Option(
        None,
        "--out",
        "-o",
        help="write markdown to this path; prints to stdout if omitted",
    ),
) -> None:
    """Fetch a paper as markdown. Only papers indexed on hf.co/papers; else use `ko arxiv fetch`."""
    try:
        pid = hf_mod.paper_id(ref)
    except ValueError as e:
        _die(str(e), code="usage")
    _write_doc(hf_mod.get(pid), out)


@hf_app.command("models")
def hf_models(
    query: list[str] | None = typer.Argument(None, help="search query (omit for trending models)"),
    n: int = typer.Option(10, "--n", "-n", min=1, help="max models"),
    sort: str = typer.Option(
        "trending", "--sort", "-s", help="trending, downloads, likes, or modified"
    ),
    author: str | None = typer.Option(
        None, "--author", "-a", help="filter by org/user (e.g. Qwen, google, meta-llama)"
    ),
    task: str | None = typer.Option(
        None, "--task", "-t", help="pipeline tag (e.g. text-generation, image-text-to-text)"
    ),
    library: str | None = typer.Option(
        None, "--library", "-L", help="weight format/library (e.g. gguf, mlx, transformers, vllm)"
    ),
    as_json: bool = typer.Option(False, "--json", help="emit JSON instead of text"),
) -> None:
    """Open-weight models on Hugging Face: trending by default, or search by name/author/task/library.
    For hosted API models usable with `-m`, see `ko models`."""
    try:
        hf_mod.check_model_sort(sort)
    except ValueError as e:
        _die(str(e), as_json=as_json, code="usage")
    q = " ".join(query or []).strip()
    results = hf_mod.models(query=q, n=n, sort=sort, author=author, task=task, library=library)
    if not results:
        what = f" for '{q}'" if q else ""
        _no_results(f"No Hugging Face models{what}.", as_json)
    _echo_hf_models(results, as_json)


# --- papers helpers ---


def _echo_works(works: list[papers_mod.Work], as_json: bool, long: bool = False) -> None:
    if as_json:
        _emit_json(works)
        return
    if long:
        for w in works:
            ref = w.doi or w.openalex_id or "—"
            authors = ", ".join(w.authors[:3]) + (" et al." if len(w.authors) > 3 else "")
            meta = " · ".join(
                b for b in (str(w.year or "—"), f"{w.cited_by_count} cites", w.oa_status or "—", w.journal) if b
            )
            typer.echo(f"{w.marked_title}")
            typer.echo(f"  {meta}  [{ref}]")
            if authors:
                typer.echo(f"  {authors}")
            if w.abstract:
                excerpt = w.abstract[:360] + ("…" if len(w.abstract) > 360 else "")
                typer.echo(f"  {excerpt}")
            typer.echo("")
        return
    for w in works:
        typer.echo(
            f"{w.year}\t{w.cited_by_count}\t{w.oa_status or '—'}\t"
            f"{w.marked_title}\t{w.doi or w.openalex_id or '—'}\t{w.journal or '—'}"
        )


def _echo_work_card(w: papers_mod.Work) -> None:
    authors = ", ".join(w.authors[:6]) + (" et al." if len(w.authors) > 6 else "")
    typer.echo(f"{w.marked_title}  ({w.year})")
    if authors:
        typer.echo(authors)
    bits = [b for b in (w.journal, f"cited by {w.cited_by_count}", w.oa_status) if b]
    typer.echo(" · ".join(bits))
    if w.doi:
        typer.echo(f"doi: {w.doi}  {w.doi_url}")
    if w.oa_url:
        typer.echo(f"oa: {w.oa_url}")
    if w.tldr:
        typer.echo(f"\ntldr: {w.tldr}")
    if w.abstract:
        typer.echo(f"\n{w.abstract}")


# --- papers commands ---


@papers_app.command("search")
def papers_search(
    query: list[str] = typer.Argument(..., help='matches title, abstract and keywords; OR, NOT, ( ) and "phrases" work'),
    n: int = typer.Option(10, "--n", "-n", min=1, help="max results"),
    since: int | None = typer.Option(None, "--since", "-s", help="only papers published from this year on (e.g. 2022)"),
    until: int | None = typer.Option(None, "--until", help="only papers published up to this year (e.g. 2026)"),
    sort: str = typer.Option("relevance", "--sort", help="relevance (default), cited, or recent"),
    oa: bool = typer.Option(False, "--oa", help="open-access papers only"),
    kind: str | None = typer.Option(None, "--type", "-t", help="article, preprint, review, conference-paper, book-chapter, book, report or dissertation"),
    semantic: bool = typer.Option(False, "--semantic", help="match by meaning: a plain question or a pasted abstract, up to 1,500 characters (max 50 results)"),
    long: bool = typer.Option(False, "--long", "-l", help="cards with authors and abstract excerpt"),
    as_json: bool = typer.Option(False, "--json", help="emit JSON instead of TSV"),
) -> None:
    """Search papers, books, reports and theses across all publishers; retracted ones are left out.
    TSV: year, cites, oa_status, title, doi/W-id, journal (`--long` adds authors + abstract)."""
    q = " ".join(query).strip()
    if not q:
        _die("query cannot be empty", as_json=as_json, code="usage")
    try:
        results = papers_mod.search(
            q,
            n=n,
            since=since,
            until=until,
            sort=sort,
            oa_only=oa,
            kind=kind,
            with_abstract=long or as_json,
            semantic=semantic,
        )
    except ValueError as e:
        _die(str(e), as_json=as_json, code="usage")
    if not results:
        _no_results(f"No results for '{q}'.", as_json)
    _echo_works(results, as_json, long=long)


_FULL_PAPER_CHARS = 10_000  # an abstract page or a preview is well under this, a paper well over


@papers_app.command("get")
def papers_get(
    ref: str = typer.Argument(..., help="DOI, doi.org URL, arxiv id, or OpenAlex W-id"),
    info: bool = typer.Option(
        False, "--info", "-i", help="metadata card only, skip the full-text fetch"
    ),
    out: Path = typer.Option(
        None, "--out", "-o", help="write full text to this path; stdout if omitted"
    ),
    as_json: bool = typer.Option(
        False, "--json", help="emit metadata as JSON (implies --info)"
    ),
) -> None:
    """One paper: full text if an open-access copy exists, else a metadata card
    (title, authors, journal, tldr, abstract). Paywalled ≠ error — the card is the answer."""
    try:
        w = papers_mod.get(ref)
    except ValueError as e:
        _die(str(e), as_json=as_json, code="usage")
    if as_json:
        _emit_json(w)
        return
    if w.is_retracted and not info:
        typer.echo(f"[{fetch_mod.RETRACTED}]", err=True)
    if not info:
        # try each OA candidate in turn — direct PDFs first, landing page last;
        # a direct PDF often works where the landing page bot-blocks (MDPI etc.)
        copy = None  # (url, what was fetched, its warning)
        for url in w.full_text_urls:
            try:
                r = fetch_mod.fetch(url, save=out is None)
            except doc_mod.SpendLimit as e:
                _die(str(e), code="usage")
            except Exception:  # noqa: S112 — dead/blocked → try the next candidate
                continue
            warning = r.warning.removeprefix(fetch_mod.RETRACTED).removeprefix(" · ")  # already shown
            # a landing page or a preview, not the paper; but some publishers mark a whole one as paid
            if warning and not (warning == fetch_mod.PAID and len(r.text) >= _FULL_PAPER_CHARS):
                typer.echo(f"[skipped {url}: {warning}]", err=True)
                continue
            if warning and copy:
                continue
            copy = (url, r, warning)
            if not warning:
                break  # else a later copy may be free of doubt
        if copy:
            url, r, warning = copy
            note = f"oa copy: {url}" + "".join(f"; {b}" for b in (r.note, warning) if b)
            typer.echo(f"[{note}]", err=True)
            _write_doc(r.text, out)
            return
        if w.full_text_urls:  # had OA links but none yielded text — card is the fallback
            typer.echo("[no OA copy fetched — metadata card instead]", err=True)
    _echo_work_card(w)


@papers_app.command("cites")
def papers_cites(
    ref: str = typer.Argument(..., help="DOI, doi.org URL, arxiv id, or OpenAlex W-id"),
    n: int = typer.Option(10, "--n", "-n", min=1, help="max results"),
    since: int | None = typer.Option(None, "--since", "-s", help="only citing papers from this year on"),
    sort: str = typer.Option("cited", "--sort", help="cited (default) or recent"),
    oa: bool = typer.Option(False, "--oa", help="open-access papers only"),
    long: bool = typer.Option(False, "--long", "-l", help="cards with authors and abstract excerpt"),
    as_json: bool = typer.Option(False, "--json", help="emit JSON instead of TSV"),
) -> None:
    """Papers citing this one — 'who built on it?' (`--since 2024 --sort recent` for fresh follow-ups).
    A retracted paper's title starts with RETRACTED (`is_retracted` in `--json`)."""
    try:
        results = papers_mod.cites(
            ref, n=n, since=since, sort=sort, oa_only=oa, with_abstract=long or as_json
        )
    except ValueError as e:
        _die(str(e), as_json=as_json, code="usage")
    if not results:
        _no_results(f"No citing works for {ref}.", as_json)
    _echo_works(results, as_json, long=long)


@papers_app.command("refs")
def papers_refs(
    ref: str = typer.Argument(..., help="DOI, doi.org URL, arxiv id, or OpenAlex W-id"),
    n: int = typer.Option(10, "--n", "-n", min=1, help="max results (of the first 100 references)"),
    oa: bool = typer.Option(False, "--oa", help="open-access papers only"),
    long: bool = typer.Option(False, "--long", "-l", help="cards with authors and abstract excerpt"),
    as_json: bool = typer.Option(False, "--json", help="emit JSON instead of TSV"),
) -> None:
    """This paper's references, most-cited first — 'what does it build on?'"""
    try:
        results = papers_mod.refs(ref, n=n, oa_only=oa, with_abstract=long or as_json)
    except ValueError as e:
        _die(str(e), as_json=as_json, code="usage")
    if not results:
        _no_results(f"No resolvable references for {ref}.", as_json)
    _echo_works(results, as_json, long=long)


@papers_app.command("bib")
def papers_bib(
    ref: str = typer.Argument(..., help="DOI, doi.org URL, arxiv id, or OpenAlex W-id"),
) -> None:
    """BibTeX citation entry (via doi.org content negotiation, with OpenAlex fallback)."""
    try:
        typer.echo(papers_mod.bibtex(ref))
    except ValueError as e:
        _die(str(e), code="usage")


@papers_app.command("similar")
def papers_similar(
    ref: str = typer.Argument(..., help="DOI, doi.org URL, arxiv id, or OpenAlex W-id"),
    n: int = typer.Option(5, "--n", "-n", min=1, help="max results"),
    as_json: bool = typer.Option(False, "--json", help="emit JSON instead of TSV"),
) -> None:
    """Related papers via Semantic Scholar recommendations (needs S2_API_KEY, free)."""
    try:
        results = papers_mod.similar(ref, n=n)
    except ValueError as e:
        _die(str(e), as_json=as_json, code="usage")
    if not results:
        _no_results(f"No recommendations for {ref}.", as_json)
    _echo_works(results, as_json)


# --- hn helpers ---


def _echo_stories(stories: list[hn_mod.Story], as_json: bool) -> None:
    if as_json:
        # asdict() misses @property fields (url is a field; hn_url is a property) —
        # inject hn_url explicitly so JSON consumers get the HN discussion link too.
        typer.echo(json.dumps([{**asdict(s), "hn_url": s.hn_url} for s in stories], default=str))
        return
    for s in stories:
        date = s.created_at.strftime("%Y-%m-%d")
        typer.echo(f"{s.id}  {s.points:>4}pts  {s.num_comments:>4}c  {date}  {s.title}")
        typer.echo(f"  {s.url or s.hn_url}")
        typer.echo("")


# --- hn commands ---


@hn_app.command("top")
def hn_top(
    ctx: typer.Context,
    n: int = typer.Option(
        10, "--n", "-n", min=1, help="how many stories (10 or 20, hckrnews-style)"
    ),
    days: int = typer.Option(
        1, "--days", "-d", min=1, help="window: top stories of the last N days"
    ),
    now: bool = typer.Option(
        False, "--now", help="the live front page (right now) instead of top-by-points"
    ),
    as_json: bool = typer.Option(False, "--json", help="emit JSON instead of text"),
) -> None:
    """Top stories by points, last 24h by default (`--now` = the live front page). First column is the id for `ko hn item`."""
    days_src = ctx.get_parameter_source("days")
    if now and days_src is not None and days_src.name == "COMMANDLINE":
        _die("--now and --days are mutually exclusive", as_json=as_json, code="usage")
    stories = hn_mod.front_page(n=n) if now else hn_mod.top(n=n, days=days)
    if not stories:
        _no_results("No Hacker News stories returned.", as_json)
    _echo_stories(stories, as_json)


def _echo_comment_hits(hits: list[hn_mod.CommentHit], as_json: bool) -> None:
    if as_json:
        typer.echo(
            json.dumps(
                [
                    {**asdict(c), "hn_url": c.hn_url, "story_hn_url": c.story_hn_url}
                    for c in hits
                ],
                default=str,
            )
        )
        return
    for c in hits:
        date = c.created_at.strftime("%Y-%m-%d")
        on = f"  on {c.story_title} ({c.story_id})" if c.story_title else (f"  on #{c.story_id}" if c.story_id else "")
        typer.echo(f"{c.id}  {date}  [{c.author}]{on}")
        excerpt = " ".join(c.text.split())
        if len(excerpt) > 300:
            excerpt = excerpt[:299] + "…"
        typer.echo(f"  {excerpt}")
        typer.echo(f"  {c.hn_url}\n")


@hn_app.command("search")
def hn_search(
    query: list[str] = typer.Argument(..., help="search query (words joined with spaces)"),
    n: int = typer.Option(10, "--n", "-n", min=1, help="max results"),
    years: int | None = typer.Option(
        None, "--years", "-y", min=0, help="only from the last N years (default: 1; 0 = all time)"
    ),
    days: int | None = typer.Option(
        None, "--days", "-d", min=1, help="only from the last N days (instead of --years)"
    ),
    new: bool = typer.Option(False, "--new", help="newest first instead of by points (no points floor)"),
    min_comments: int = typer.Option(
        0, "--min-comments", "-c", min=0, help="only stories with at least N comments"
    ),
    show: bool = typer.Option(False, "--show", help="Show HN stories only"),
    ask: bool = typer.Option(False, "--ask", help="Ask HN stories only"),
    comments: bool = typer.Option(False, "--comments", help="search comments instead of stories"),
    as_json: bool = typer.Option(False, "--json", help="emit JSON instead of text"),
) -> None:
    """Search HN stories (last year by default: 20+ pt title matches by points, then weaker matches),
    or comments with `--comments`. A URL searches all time for its submissions."""
    q = " ".join(query).strip()
    if not q:
        _die("query cannot be empty", as_json=as_json, code="usage")
    if days is not None and years is not None:
        _die("--days and --years are mutually exclusive", as_json=as_json, code="usage")
    if sum(bool(f) for f in (show, ask, comments)) > 1:
        _die("--show, --ask, and --comments are mutually exclusive", as_json=as_json, code="usage")
    if comments and min_comments:
        _die("--min-comments applies to stories, not --comments", as_json=as_json, code="usage")
    eff_years = hn_mod.DEFAULT_YEARS if years is None else years
    tag = "show_hn" if show else "ask_hn" if ask else None
    if comments:
        hits = hn_mod.search_comments(q, n=n, years=eff_years, days=days, by_date=new)
        if not hits:
            window = (
                f" in the last {days} day(s)"
                if days is not None
                else ("" if not eff_years else f" in the last {eff_years} year(s) (use -y 0 for all time)")
            )
            _no_results(f"No comments for '{q}'{window}.", as_json)
        _echo_comment_hits(hits, as_json)
        return
    results = hn_mod.search(
        q,
        n=n,
        years=eff_years,
        by_date=new,
        min_comments=min_comments,
        days=days,
        tag=tag,
    )
    if not results:
        all_time = (days is None and not eff_years) or hn_mod._is_url(q)
        window = (
            ""
            if all_time
            else (
                f" in the last {days} day(s)"
                if days is not None
                else f" in the last {eff_years} year(s) (use -y 0 for all time)"
            )
        )
        _no_results(f"No results for '{q}'{window}.", as_json)
    _echo_stories(results, as_json)


@hn_app.command("item")
def hn_item(
    item_id: str = typer.Argument(..., help="story id (first column of top/search) or its HN URL"),
    n: int = typer.Option(
        50, "--n", "-n", min=0, help="max comments to show (0 = all)"
    ),
    depth: int | None = typer.Option(
        None, "--depth", "-d", min=0, help="max reply depth (0 = top-level only, 1 = + direct replies)"
    ),
    chars: int = typer.Option(
        0, "--chars", min=0, help="stop at this many characters of comment text, whole comments only (0 = no cap)"
    ),
    as_json: bool = typer.Option(False, "--json", help="emit JSON instead of text"),
) -> None:
    """One story + its comment tree (as readable indented text, or `{story, comments}` JSON)."""
    try:
        parsed_id = hn_mod.parse_item_id(item_id)
    except ValueError as e:
        _die(str(e), as_json=as_json, code="usage")
    story, comments = hn_mod.item(parsed_id, max_comments=n, max_depth=depth, max_chars=chars)
    if as_json:
        typer.echo(
            json.dumps(
                {
                    "story": {**asdict(story), "hn_url": story.hn_url},
                    "comments": [asdict(c) for c in comments],
                },
                default=str,
            )
        )
        return
    date = story.created_at.strftime("%Y-%m-%d")
    by = f", by {story.author}" if story.author else ""
    lines = [f"{story.title}  ({story.points}pts, {date}{by})"]
    if story.url:
        lines.append(story.url)
    lines.append(story.hn_url)
    if story.text:
        lines.append(f"\n{story.text}")
    for c in comments:
        pad = "  " * (c.depth + 1)
        op = " (OP)" if story.author and c.author == story.author else ""
        lines.append(f"\n{pad}[{c.author}{op}]")
        for line in c.text.splitlines():
            lines.append(f"{pad}{line}" if line else "")
    body = "\n".join(lines)
    toks = max(1, len(body) // 4)
    if len(comments) < story.num_comments:
        cap = f" (depth <= {depth})" if depth is not None else ""
        hint = "/".join(f for f, on in (("--n", True), ("--depth", depth is not None), ("--chars", chars)) if on)
        typer.echo(
            f"[showing {len(comments)} of {story.num_comments} comments{cap} · ~{toks:,} tokens — raise {hint} for more]",
            err=True,
        )
    elif comments:
        typer.echo(f"[{len(comments)} comments · ~{toks:,} tokens]", err=True)
    typer.echo(body)


# --- doc command (root-level) ---


@app.command(
    "doc",
    short_help="PDF/Office/image → text with page markers + OCR; shortcut: ko <file>.",
    rich_help_panel=PANEL_WEB,
)
def doc(
    file: Path = typer.Argument(
        ...,
        exists=True,
        dir_okay=False,
        help="PDF, Office doc, or image (.docx reads directly; other Office files need LibreOffice; images use OCR)",
    ),
    pages: str = typer.Option(
        None, "--pages", "-p", help="page range, e.g. '1-5' or '3'"
    ),
    out: Path = typer.Option(
        None, "--out", "-o", help="write text to this path; prints to stdout if omitted"
    ),
    ocr: bool = typer.Option(
        None, "--ocr/--no-ocr", help="OCR every page / none (default: only pages with no text layer)"
    ),
    md: bool = typer.Option(False, "--md", help="markdown per page (tables as pipe tables)"),
    as_json: bool = typer.Option(False, "--json", help="emit [{page, label, text}]"),
    deep: bool = typer.Option(
        False, "--deep", help="docling: reads multi-column layouts in order; figures saved beside -o (slow, ~3 s a page)"
    ),
    describe: bool = typer.Option(False, "--describe", help="with --deep: a Gemini description under each figure (paid)"),
    engine: str = typer.Option(None, "--engine", "-e", help=_ENGINE_HELP),
    yes: bool = typer.Option(False, "--yes", "-y", help="OCR past the spend stop (`\\[ocr] max_pages`, `max_usd`)"),
) -> None:
    """Document → text via liteparse, each page under a `<!-- page N -->` line so claims can cite
    it. A .docx reads directly as markdown (no pages); `--pages`/`--json` lay it out via
    LibreOffice instead. OCR only for pages with no text layer (`-e`). Shortcut: `ko <file>`."""
    if describe and not deep:
        _die("--describe needs --deep", as_json=as_json, code="usage")
    if deep:
        if as_json or md:
            _die("--deep already writes markdown; drop --json/--md", as_json=as_json, code="usage")
        assets = out.with_name(out.stem + "_assets") if out else None
        typer.echo(f"docling: converting {file.name} (first run downloads ~1 GB of models)…", err=True)
        parsed, figures = doc_mod.deep(file, pages=pages, assets_dir=assets, describe=describe)
        _write_doc(doc_mod.marked(parsed), out)
        if figures and assets:
            kept = len(list(assets.glob("*.png")))
            typer.echo(f"{figures} figure(s), {kept} distinct, saved to {assets}", err=True)
        elif figures:
            typer.echo(f"{figures} figure(s) left as placeholders — pass -o to save them", err=True)
        return
    if file.suffix.lower() == ".docx" and pages is None and not as_json:
        head, body = doc_mod.docx_markdown(file)
        _write_doc(f"{head}\n\n{body}", out)
        return
    try:
        parsed = doc_mod.parse_pages(file, pages=pages, ocr=ocr, markdown=md, engine=engine, confirm_spend=yes)
    except doc_mod.SpendLimit as e:
        fix = "--yes spends it, -e vision reads it for free on a Mac, --no-ocr keeps text layers only."
        _die(f"{file.name}: {e.facts} {fix}", as_json=as_json, code="usage")
    if as_json:
        text = json.dumps([{"page": p.num, "label": p.label, "text": p.text} for p in parsed.pages])
    else:
        text = doc_mod.marked(parsed)
    _write_doc(text, out)


@ocr_app.command("serve")
def ocr_serve(
    engine: str = typer.Option(None, "--engine", "-e", help=_ENGINE_HELP),
    port: int = typer.Option(8828, "--port", help="localhost port"),
) -> None:
    """Serve liteparse's OCR API on 127.0.0.1 until Ctrl-C; prints the --ocr-server-url to use."""
    from . import ocr

    name = ocr.engine(engine)
    if name == "tesseract":
        _die("tesseract runs inside liteparse; it has no server", code="usage")
    read = ocr.reader(name)
    try:
        srv = ocr.server(name, port=port, read=read)
    except OSError as e:
        _die(f"port {port}: {e.strerror}", code="usage")
    typer.echo(f"--ocr-server-url http://127.0.0.1:{port}/ocr --num-workers {ocr.workers(name)}")
    paid = "" if name in ocr.LOCAL else ", paid per image with no limit"
    typer.echo(f"[ocr: {name.removeprefix('vercel:')} on 127.0.0.1:{port}{paid}; Ctrl-C stops]", err=True)
    import signal

    def _stop(*_):
        raise KeyboardInterrupt  # `kill` stops it like Ctrl-C: cost note, port freed

    signal.signal(signal.SIGTERM, _stop)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
        if isinstance(srv.reader, ocr.Model) and (note := srv.reader.note()):
            typer.echo(note, err=True)


@app.command(
    "pdf",
    short_help="Markdown → print-ready A4 PDF (alias: ko md-to-pdf).",
    rich_help_panel=PANEL_WEB,
)
# Spelled-out alias for when `pdf` alone reads ambiguous. Hidden from the listing so one
# function prints one line — the name still works, and the docstring names it.
@app.command("md-to-pdf", hidden=True)
def pdf(
    file: Path = typer.Argument(
        ..., exists=True, dir_okay=False, help="Input .md file (YAML front matter honoured)"
    ),
    out: Path = typer.Option(
        None,
        "--out",
        "-o",
        help="output .pdf (default: a pdf/ dir beside the input if one exists, else next to it)",
    ),
    style: str = typer.Option(
        None,
        "--style",
        "-s",
        help="note (default: typography + page footer) | report (+ letterhead, Contents, "
        "numbered sections) | bare (typography only) | any ~/.config/ko/pdf/<name>.css",
    ),
    letterhead: bool = typer.Option(
        None, "--letterhead/--no-letterhead", help="force the page-1 letterhead on/off"
    ),
    brand: str = typer.Option(
        None,
        "--brand",
        help="which identity to send as: a name in ~/.config/ko/brands/ (or a path to a "
        "brand.yml); else $KO_BRAND or `\\[pdf] brand`",
    ),
) -> None:
    """Markdown → print-ready PDF (A4, code highlighting, page footer). Prints the path it
    wrote to stdout, so `-a "$(ko pdf doc.md)"` composes. Alias: `ko md-to-pdf`."""
    from . import pdf as pdf_mod

    try:
        written, used_brand = pdf_mod.render(
            file, out, style=style, letterhead=letterhead, brand_file=brand
        )
    except ValueError as e:  # unknown --style / --brand: a usage error, not a runtime one
        _die(str(e), code="usage")
    except FileNotFoundError as e:
        _die(f"{e.filename}: no such file")
    # The ops script's recurring bug: forgetting --brand shipped a PDF footed
    # "yourbrand.dev". Only worth saying when the document actually shows the brand.
    # `--brand ""` is an explicit "render unbranded" — warning about a choice you just made is noise.
    if brand != "" and pdf_mod.is_placeholder(used_brand) and pdf_mod.last_shows_brand:
        typer.echo(
            f"note: no brand.yml found, so this reads '{pdf_mod.BRAND['name']}' — "
            f"drop one in {pdf_mod.brand_dir()}/ or set `[pdf] brand` in config.toml",
            err=True,
        )
    typer.echo(written)


# --- x helpers ---


def _echo_posts(posts: x_mod.Posts, as_json: bool, *, long: bool = False) -> None:
    typer.echo(f"[x · {len(posts)} post(s) · ~${posts.cost:.3f}]", err=True)
    if as_json:
        # asdict() misses @property fields — inject url explicitly so JSON consumers
        # get the post link (text path already shows it via the property directly).
        rows = [asdict(p) | {"url": p.url} for p in posts]
        typer.echo(json.dumps(rows, default=str))
        return
    for p in posts:
        date = p.created_at.strftime("%Y-%m-%d")
        if long:
            text = p.text.strip()
        else:
            text = " ".join(p.text.split())  # collapse newlines for scanability
            if len(text) > 200:
                text = text[:200] + "…"
        relation = f"{p.relation.replace('_', ' ')}: " if p.relation else ""
        typer.echo(f"{relation}@{p.author}  {date}  {p.likes}♥ {p.reposts}rt")
        if p.note:
            typer.echo(f"  {p.note}")
        for line in text.splitlines() or [""]:
            typer.echo(f"  {line}")
        typer.echo(f"  {p.url}")
        typer.echo("")


# --- x commands ---


@x_app.command("post")
def x_post(
    ref: str = typer.Argument(..., help="a post link (x.com/<handle>/status/<id>) or post id"),
    as_json: bool = typer.Option(False, "--json", help="emit JSON instead of text"),
) -> None:
    """One post in full, with what it quotes or replies to (up to 1.5¢ each): `ko x <post-url>`."""
    _echo_posts(x_mod.get(ref), as_json, long=True)


@x_app.command("search")
def x_search(
    query: list[str] = typer.Argument(
        ..., help="X search query (supports operators like from:user, list:<id>, -is:retweet)"
    ),
    scope_list: str = typer.Option(
        None, "--list", "-l", help="restrict to a list (name/id/url) — adds list:<id> to the query"
    ),
    n: int = typer.Option(
        10,
        "--n", "-n", min=1,
        help="max posts; API minimum 10 per read (X bills per post read) — smaller --n just truncates the display",
    ),
    days: int = typer.Option(
        7,
        "--days",
        "-d",
        help="how far back; >7 switches to full-archive search (years back, costs credits/read)",
    ),
    top: bool = typer.Option(
        False, "--top", help="sort by relevancy instead of newest first (≤7-day only)"
    ),
    no_rt: bool = typer.Option(False, "--no-rt", help="exclude retweets (adds -is:retweet)"),
    long: bool = typer.Option(False, "--long", help="show full post text without 200-char clipping"),
    as_json: bool = typer.Option(False, "--json", help="emit JSON instead of text"),
) -> None:
    """Search X posts. ≤7 days uses the recent index; >7 uses full-archive.
    `--list ai` scopes to a list; `ko x search "claude code" --list ai --days 90`."""
    raw_q = " ".join(query)
    q = raw_q
    if no_rt and "-is:retweet" not in q:
        q = f"{q} -is:retweet"
    if scope_list:
        lid = x_mod._resolve_list(scope_list, x_mod._default_handle())
        q = f"{q} list:{lid}"
    if days > 7:
        note = f"full-archive search, {days}d back — costs credits per read"
        if top:
            note += "; --top ignored (relevancy is recent-index only)"
        typer.echo(f"[{note}]", err=True)
    posts = x_mod.search(q, n=n, days=days, top=top)
    if not posts:
        _no_results(f"No posts for '{raw_q}' in the last {days} days.", as_json)
    _echo_posts(posts, as_json, long=long)


@x_app.command("list")
def x_list(
    name: str = typer.Argument(
        ...,
        help="list name (yours, e.g. 'ai'; shortcut `ko x ai`), a bare list id, "
        "or an x.com/i/lists/<id> URL — id/URL read any public list",
    ),
    n: int = typer.Option(
        20,
        "--n", "-n", min=1,
        help="max posts; API minimum 10 per read (X bills per post read) — smaller --n just truncates the display",
    ),
    long: bool = typer.Option(False, "--long", help="show full post text without 200-char clipping"),
    as_json: bool = typer.Option(False, "--json", help="emit JSON instead of text"),
) -> None:
    """Recent posts from an X list, newest first. By your list name, a list id, or a list URL."""
    posts = x_mod.list_posts(name, n=n)
    if not posts:
        _no_results(f"No recent posts in list '{name}'.", as_json)
    _echo_posts(posts, as_json, long=long)


@x_app.command("user")
def x_user(
    handle: str = typer.Argument(
        ..., help="@handle, bare handle, or an x.com/<handle> profile URL"
    ),
    n: int = typer.Option(
        10,
        "--n", "-n", min=1,
        help="max posts; API minimum 5 per read (X bills per post read) — smaller --n just truncates the display",
    ),
    long: bool = typer.Option(False, "--long", help="show full post text without 200-char clipping"),
    as_json: bool = typer.Option(False, "--json", help="emit JSON instead of text"),
) -> None:
    """Recent posts from one user's timeline, newest first (their tweets + retweets).
    Goes back further than search's ~7-day window. `ko x user bcherny`."""
    posts = x_mod.user_posts(handle, n=n)
    if not posts:
        _no_results(f"No recent posts for {handle!r}.", as_json)
    _echo_posts(posts, as_json, long=long)


@x_app.command("lists")
def x_lists(
    as_json: bool = typer.Option(False, "--json", help="emit JSON instead of TSV"),
) -> None:
    """Your X lists, biggest first. TSV: id, name, members, description.
    (Shows lists you own; lists you only *follow* need a higher API tier.)"""
    lists = x_mod.my_lists()
    if not lists:
        _no_results("no lists found (or your API tier can't read them)", as_json)
    lists = sorted(lists, key=lambda lst: lst.member_count, reverse=True)
    if as_json:
        _emit_json(lists)
        return
    for lst in lists:
        typer.echo(f"{lst.id}\t{lst.name}\t{lst.member_count}\t{_tsv_cell(lst.description)}")


# --- fetch command (root-level) ---


def _tokens(r: fetch_mod.Fetched) -> int:
    return len(r.text) // 4


def _fetch_banner(r: fetch_mod.Fetched) -> str:
    """One consistent stderr note per fetched doc: source, ~token estimate, and any detail
    (saved path, wayback timestamp). ~4 chars/token — the heuristic used across ko — so a
    caller can decide read-vs-pipe-into-llm on every fetch, not just some."""
    bits = [r.source, f"~{_tokens(r):,} tokens"]
    if r.detail:
        bits.append(r.detail)
    return "[" + " · ".join(bits) + "]"


@app.command(
    "fetch",
    short_help="URL → clean markdown (articles, PDFs, arxiv, YouTube, paywalls); shortcut: ko <url>.",
    rich_help_panel=PANEL_WEB,
)
# The WebFetch/web_fetch spelling, for the same reason as `ko websearch`. Hidden from the
# listing so one function prints one line — the name still works, and the docstring names it.
@app.command("webfetch", hidden=True)
def fetch_cmd(
    urls: list[str] = typer.Argument(
        ...,
        help="one or more URLs (article, PDF, or arxiv link). With several, each document is "
        "printed under a `# <url>` header, separated by a `---` rule; a per-URL failure is "
        "noted on stderr and skipped.",
    ),
    archive: bool = typer.Option(
        False, "--archive", "-a", help="fetch from the Wayback Machine instead of live"
    ),
    archive_is: bool = typer.Option(
        False,
        "--archive-is",
        help="fetch the latest archive.today snapshot (best for hard paywalls)",
    ),
    date: str = typer.Option(
        None, "--date", help="preferred Wayback snapshot date, YYYYMMDD"
    ),
    no_save: bool = typer.Option(
        False, "--no-save", help="don't keep downloaded PDFs in ~/Downloads"
    ),
    out: Path = typer.Option(
        None, "--out", "-o", help="write to this path; prints to stdout if omitted"
    ),
    as_json: bool = typer.Option(
        False, "--json", help="array of {url, title, source, tokens, note, warning, text}, or {url, error, code} per failed URL: "
        "blocked, not_found, network, not_public, timeout, usage, config, upstream or error"
    ),
    fresh: bool = typer.Option(False, "--fresh", help="skip the local cache (default: reuse a fetch < 1 h old)"),
    public_only: bool = typer.Option(
        False,
        "--public-only",
        help="for a URL you didn't choose: refuse local and private addresses on every redirect, "
        "skip the browser fallback and the cache, save no PDF",
    ),
    live_only: bool = typer.Option(
        False,
        "--live-only",
        help="for a link shared privately: if its site fails, stop; never send the URL to Exa, "
        "archives, a browser or a mirror, nor a scanned PDF's pages to OCR; ignores the cache",
    ),
    timeout: float = typer.Option(
        None, "--timeout", min=0.1, help="seconds allowed per URL, fallbacks included (code `timeout`)"
    ),
) -> None:
    """URL → clean markdown, routed by host (arxiv, YouTube, PDF, reddit, wikipedia), with
    archive.today for paywalls and Wayback for dead links. Takes several URLs.
    X post links use the paid X API (up to 1.5¢ a post, 3¢ with a quoted one).
    Warns when a page is marked paid (you may have only the preview); leaves out Substack comments.
    Shortcut: `ko <url>`. Alias: `ko webfetch`."""
    # Sequential fetch, mirroring `ko exa get`: per-URL failures go to stderr and are skipped;
    # exit 0 if any URL succeeded, 1 if all failed.
    if live_only and (archive or archive_is):
        _die("--live-only keeps the URL off the archives; drop one of them", as_json=as_json, code="usage")
    if public_only:
        fetch_mod.public_only()
    if live_only:
        fetch_mod.live_only()
    kwargs = {"archive": archive, "archive_is": archive_is, "date": date, "save": not no_save, "fresh": fresh}
    docs: list[tuple[str, fetch_mod.Fetched]] = []
    rows: list[dict] = []  # --json: one per URL, failures included, in the order asked
    for u in urls:
        try:
            r = fetch_mod.fetch_within(timeout, u, **kwargs) if timeout else fetch_mod.fetch(u, **kwargs)
        except Exception as e:
            if len(urls) > 1:  # a single URL's reason is the command's error, below
                typer.echo(f"[failed: {u} — {e}]", err=True)
            rows.append({"url": u, "error": str(e), "code": getattr(e, "code", "error")})
            continue
        docs.append((u, r))
        rows.append({"url": u, "title": r.title, "source": r.source, "tokens": _tokens(r), "note": r.note, "warning": r.warning, "text": r.text})
        typer.echo(_fetch_banner(r), err=True)  # one token banner per document
    if len(urls) > 1 and (errors := [f"{r['code']}: {r['url'][:60]}" for r in rows if "error" in r]):
        from . import logs

        logs.add(fetch_errors=" | ".join(errors))  # for `ko logs --json`; one URL's reason is its error_msg
    if not docs:  # nothing succeeded → runtime error
        if as_json:  # same array shape as a partial run, so a caller parses one thing
            typer.echo(json.dumps(rows))
        _die(
            rows[0]["error"] if len(rows) == 1 else f"no content returned for any of the {len(urls)} URL(s)",
            as_json=as_json,
            code=codes.pop() if len(codes := {r.get("code") for r in rows}) == 1 and None not in codes else "error",
        )
    if as_json:
        typer.echo(json.dumps(rows))
        return
    # Single URL stays byte-identical on stdout (it's piped everywhere): raw text, no header.
    if len(urls) == 1:
        combined = docs[0][1].text
    else:
        combined = "\n\n---\n\n".join(f"# {u}\n\n{r.text}" for u, r in docs)
    _write_doc(combined, out)


# --- tv command (root-level) ---


def _nice_date(iso: str) -> str:
    from datetime import date

    return f"{date.fromisoformat(iso):%-d %b %Y}" if iso else "—"


def _title_card(t, country: str) -> list[str]:
    """The `ko tv` / `ko movie` card: headline, people, overview, release or series status,
    where to watch (your own services first, marked ✓), trailer."""
    facts = [f"★{t.rating:.1f}", t.kind, t.certification, f"{t.runtime} min" if t.runtime else "", ", ".join(t.genres[:3])]
    out = [f"{t.title} ({t.year or '—'})  " + " · ".join(f for f in facts if f)]
    who = ("Dir. " if t.kind == "movie" else "Created by ") + ", ".join(t.people) if t.people else ""
    if who or t.cast:
        out.append("  " + " · ".join(x for x in (who, ", ".join(t.cast[:3])) if x))
    if t.overview:
        out.append(f"  {t.overview[:300]}{'…' if len(t.overview) > 300 else ''}")
    if t.kind == "movie" and (t.cinema_date or t.digital_date):
        out.append(f"  {country}: cinemas {_nice_date(t.cinema_date)} · digital {_nice_date(t.digital_date)}")
    if t.kind == "tv" and t.status:
        seasons = f"{t.seasons} season{'s' if t.seasons != 1 else ''}" if t.seasons else ""
        out.append("  " + " · ".join(x for x in (t.status, seasons, f"next {t.next_episode}" if t.next_episode else "") if x))
    yours = set(tmdb_mod.mine(t))
    if t.providers:
        out.append("  " + " · ".join(
            f"{tmdb_mod.OFFER_LABELS[o]}: " + ", ".join(f"{n} ✓" if n in yours else n for n in names)
            for o, names in t.providers.items()
        ))
    else:
        out.append(f"  not streaming in {country}")
    if t.trailer:
        out.append(f"  trailer: {t.trailer}")
    return out


@app.command(
    "tv",
    short_help="Movie/TV ratings, where to watch, and critics' reviews (alias: ko movie).",
    rich_help_panel=PANEL_EVERYDAY,
)
def tv(
    query: str = typer.Argument(..., help="movie or TV title to look up"),
    tv: bool = typer.Option(False, "--tv", help="TV shows only"),
    movie: bool = typer.Option(False, "--movie", help="movies only"),
    year: int = typer.Option(None, "--year", "-y", help="release year filter"),
    country: str = typer.Option(
        "AU", "--country", "-c", help="watch-provider region"
    ),
    n: int = typer.Option(3, "--n", "-n", help="how many runner-up matches to list"),
    reviews: bool = typer.Option(False, "--reviews", "-r", help="add critics' reviews (Exa, ~$0.007)"),
    as_json: bool = typer.Option(False, "--json", help="emit JSON instead of text"),
) -> None:
    """Movie/TV quick check: rating, overview, and where to watch (AU by default); `-r` adds critics' reviews. Alias: `ko movie` (= --movie)."""
    if tv and movie:
        # via _die so --json gets the {error, code} object AGENTS.md promises
        _die("--tv and --movie are mutually exclusive", as_json=as_json, code="usage")
    kind = "tv" if tv else "movie" if movie else None
    top, rest = tmdb_mod.lookup(query, kind=kind, year=year, country=country)
    if top is None:
        if as_json:  # keep the {top, matches} shape valid for a downstream parser
            typer.echo(json.dumps({"top": None, "matches": []} | ({"reviews": []} if reviews else {})))
        typer.echo(f"No matches for '{query}'.", err=True)
        raise typer.Exit(0)
    critics = []
    if reviews:
        critics = tmdb_mod.reviews(top)
        if note := exa_mod.cost_note():
            typer.echo(note, err=True)
    if as_json:
        out = {"top": asdict(top), "matches": [asdict(t) for t in rest[:n]]}
        if reviews:
            out["reviews"] = [asdict(r) for r in critics]
        _emit_json(out)
        return
    for line in _title_card(top, country):
        typer.echo(line)
    typer.echo(f"  {top.watch_link or top.url}")
    if rest[:n]:
        others = " · ".join(
            f"{t.title} ({t.year or '—'}, {t.kind}) ★{t.rating:.1f}" for t in rest[:n]
        )
        typer.echo(f"\nOther matches: {others}")
    if reviews:
        if critics:
            typer.echo(f"\nReviews ({tmdb_mod.reviews_query(top)}):\n")
            _print_hits(critics)
        else:
            typer.echo("No reviews found.", err=True)


@app.command("movie", hidden=True)
def movie(
    query: str = typer.Argument(None, help="movie title to look up"),
    now: bool = typer.Option(False, "--now", help="films in AU cinemas now (TMDB's now-playing list), not a title"),
    year: int = typer.Option(None, "--year", "-y", help="release year filter"),
    country: str = typer.Option("AU", "--country", "-c", help="watch-provider region"),
    n: int = typer.Option(None, "--n", "-n", help="how many: runner-up matches (3), or films with --now (20)"),
    reviews: bool = typer.Option(False, "--reviews", "-r", help="add critics' reviews (Exa, ~$0.007)"),
    as_json: bool = typer.Option(False, "--json", help="emit JSON instead of text"),
) -> None:
    """`ko tv --movie`: a film's card and where to watch; `-r` adds critics' reviews; `--now` lists what's in cinemas."""
    if now:
        if query or reviews:
            _die("--now lists what's in cinemas: no title and no -r with it", as_json=as_json, code="usage")
        films = tmdb_mod.now_playing(country, n=n or 20)
        if not films:
            _no_results(f"nothing listed as now playing in {country}", as_json)
        if as_json:
            _emit_json(films)
            return
        for f in films:
            typer.echo(f"{f.title} ({f.year or '—'})  ★{f.rating:.1f}\t{f.url}")
        return
    if not query:
        _die("give a title, or --now for what's in cinemas", as_json=as_json, code="usage")
    tv(query, tv=False, movie=True, year=year, country=country, n=3 if n is None else n, reviews=reviews, as_json=as_json)


# --- book command (root-level) ---


@app.command(
    "book",
    short_help="Book lookup (Open Library) + critics' reviews.",
    rich_help_panel=PANEL_EVERYDAY,
)
def book(
    query: str = typer.Argument(..., help="book title, optionally with the author"),
    n: int = typer.Option(5, "--n", "-n", help="how many reviews"),
    as_json: bool = typer.Option(False, "--json", help="emit JSON instead of text"),
) -> None:
    """Critical reviews of a book: which book (Open Library), then reviews via Exa (~$0.007)."""
    try:
        found = book_mod.find(query)
    except Exception as e:
        if isinstance(e, _BUGS):
            raise
        found, failed = None, e
    else:
        failed = None
    as_typed = "searching reviews for the title as typed"
    if failed:
        typer.echo(f"[Open Library lookup failed ({failed}); {as_typed}]", err=True)
    elif found is None:
        typer.echo(f"[no Open Library match for {query!r}; {as_typed}]", err=True)
    elif not book_mod.matches(query, found):
        typer.echo(f"[Open Library's best match is {found.title!r}, not obviously this book; {as_typed}]", err=True)
    if found:
        try:
            book_mod.details(found)
        except Exception as e:  # the description is a nicety: keep the match and its author
            if isinstance(e, _BUGS):
                raise
            typer.echo(f"[Open Library description unavailable ({e})]", err=True)
    hits = book_mod.reviews(query, found, n=n)
    if note := exa_mod.cost_note():
        typer.echo(note, err=True)
    if as_json:
        _emit_json({"book": {**asdict(found), "url": found.url} if found else None, "reviews": [asdict(r) for r in hits]})
        return
    if found:
        by = ", ".join(found.authors) or "unknown author"
        typer.echo(f"{found.title} by {by} ({found.year or '—'})  {found.url}")
        if found.description:
            text = " ".join(found.description.split())
            typer.echo(f"  {text[:300]}{'…' if len(text) > 300 else ''}")
        if found.subjects:
            typer.echo(f"  {' · '.join(found.subjects)}")
        typer.echo("")
    if not hits:
        typer.echo("No reviews found.", err=True)
        return
    _print_hits(hits)


# --- flight command (root-level) ---


def _flight_time(iso: str | None, day: str) -> str:
    """'2026-11-14T05:45:00+05:00' -> '05:45 +05:00', with '+1' when it lands on a later local day."""
    if not iso:
        return "—"
    from datetime import date as _date
    from datetime import datetime

    t = datetime.fromisoformat(iso)
    shift = (t.date() - _date.fromisoformat(day)).days if day else 0
    return f"{t:%H:%M} {t:%:z}" + (f" {shift:+d}d" if shift else "")


def _flight_card(f) -> list[str]:
    from datetime import date as _date

    status = f.status.replace("_", " ").capitalize()
    # lateness the card leads with: arrival's once known, else departure's
    if f.delay_min and f.delay_min > 0 and f.status != "cancelled":
        status += f" · {f.delay_min}m late"
    day = _date.fromisoformat(f.date).strftime("%a %d %b") if f.date else ""
    head = "  ".join(x for x in (f.flight, f.airline.name or "", day, status) if x)
    places = " → ".join(f"{a.iata} {a.city or ''}".strip() for a in [f.legs[0].departure.airport] + [leg.arrival.airport for leg in f.legs])
    dur = f"{f.duration_min // 60}h {f.duration_min % 60:02d}m" if f.duration_min else ""
    route = "  ".join(x for x in (places, dur, f.aircraft or "") if x)
    lines = [head, route]
    if f.operated_by:
        lines.append(f"operated by {f.operated_by}")
    if others := [c for c in f.codeshares if c != f.flight]:
        lines.append(f"also sold as {', '.join(others)}")
    if f.diverted_to:
        lines.append(f"diverted to {f.diverted_to}")
    rows = [["", "", "sched", "est/actual", "term", "gate"]]
    for leg in f.legs:
        for label, s in (("Depart", leg.departure), ("Arrive", leg.arrival)):
            now = _flight_time(s.actual, f.date) + " actual" if s.actual else _flight_time(s.estimated, f.date)
            rows.append([label, s.airport.iata, _flight_time(s.scheduled, f.date), now, s.terminal or "—", s.gate or "—"])
    lines += _table(rows)
    if belt := f.legs[-1].arrival.baggage:
        lines.append(f"baggage belt {belt}")
    return lines


flight_app = _NetTyper(
    help="Flights from Exa's live flight data ($0.001 a page; `EXA_API_KEY`).\n\n"
    "ko flight EK414 [date] — one flight: every leg, gates, delays, baggage belt\n\n"
    "ko flight SYD — the departures board, from 30 min ago to 3 hours ahead\n\n"
    "ko flight board SYD tomorrow --from 6-9 --arrivals — another day or hours\n\n"
    "ko flight trip SYD MEL [date] --nonstop — the flights between two places, nonstops with fares",
)
app.add_typer(
    flight_app,
    name="flight",
    short_help="Flight status, airport boards, flights between places (Exa).",
    rich_help_panel=PANEL_EVERYDAY,
)


def _flight_day(text: str | None, as_json: bool, airport: str | None = None):
    """A day argument; today/tomorrow count from the airport's date when given (a board), else this machine's."""
    from datetime import UTC, datetime

    if not text:
        return None
    today = flight_mod._airport_today(airport, datetime.now(UTC)).date() if airport else datetime.now().date()
    try:
        return flight_mod.parse_date(text, today)
    except ValueError as e:
        _die(str(e), as_json=as_json, code="usage")


def _flight_cost() -> None:
    if flight_mod.spent:
        typer.echo(f"[exa · ${flight_mod.spent:.3f}]", err=True)


def _flight_json(result) -> None:
    out = asdict(result)
    out.pop("text", None)
    _emit_json(out)


@flight_app.command("status")
def flight_status(
    args: list[str] = typer.Argument(..., metavar="CODE [DATE]", help="flight number (EK414, QF8414 for a codeshare) and optional departure date: YYYY-MM-DD, today, tomorrow, yesterday"),
    as_json: bool = typer.Option(False, "--json", help="one JSON object (`[]` when there's no such flight)"),
) -> None:
    """One flight's card: every leg, scheduled/estimated/actual local times, terminal, gate, baggage belt.

    No date = the flight in progress or next to leave. Shortcut: `ko flight EK414`.
    """
    if len(args) >= 2 and args[1].isdigit():  # `ko flight EK 604`
        args = [args[0] + args[1], *args[2:]]
    if len(args) > 2:
        _die(f"too many arguments: {' '.join(args[2:])}", as_json=as_json, code="usage")
    try:
        carrier, _, _ = flight_mod.parse_code(args[0])
    except ValueError as e:
        _die(str(e), as_json=as_json, code="usage")
    on = _flight_day(args[1] if len(args) == 2 else None, as_json)
    f = flight_mod.lookup(args[0], on)
    _flight_cost()
    if f is None:
        when = f"on {on}" if on else "today or next"
        hint = "; Exa knows flights by their IATA code (EK414, not UAE414)" if len(carrier) == 3 else ""
        _no_results(f"No {args[0].upper()} {when}{hint}.", as_json)
    if as_json:
        _emit_json(f)
        return
    typer.echo("\n".join(_flight_card(f)))


@flight_app.command("board")
def flight_board(
    airport: str = typer.Argument(..., help="IATA airport code, or several: SYD,WSI"),
    day: str | None = typer.Argument(None, metavar="[DATE]", help="YYYY-MM-DD, today, tomorrow, yesterday (default: today there)"),
    arrivals: bool = typer.Option(False, "--arrivals", "-a", help="arrivals instead of departures"),
    hours: str | None = typer.Option(None, "--from", "-f", help="local hours, e.g. 6-9, 18:30-21, or 7 (three hours). Default: from 30 min ago for three hours today, the whole day otherwise"),
    as_json: bool = typer.Option(False, "--json", help="one object: {title, summary, url, total, rows, notes}; rows keep Exa's columns"),
) -> None:
    """An airport's departures or arrivals: time, flight, airline, where, terminal/gate, status, codeshares.

    Exa lists the first 100 in the window. Shortcut: `ko flight SYD`.
    """
    try:
        codes = flight_mod.parse_airports(airport)
        window = flight_mod.parse_hours(hours) if hours else None
    except ValueError as e:
        _die(str(e), as_json=as_json, code="usage")
    b = flight_mod.board(codes, _flight_day(day, as_json, codes), arrivals=arrivals, hours=window)
    _flight_cost()
    if b is None:
        _no_results(f"No board for {codes}{f' on {day}' if day else ''} (an unknown airport, or a day out of range).", as_json)
    for note in b.notes:
        typer.echo(f"[flight] {note}", err=True)
    if as_json:
        _flight_json(b)
        return
    typer.echo(b.text.rstrip())


@flight_app.command("trip")
def flight_trip(
    origin: str = typer.Argument(..., help="IATA code(s) to fly from, e.g. SYD or SYD,WSI"),
    dest: str = typer.Argument(..., help="IATA code(s) to fly to"),
    day: str | None = typer.Argument(None, metavar="[DATE]", help="YYYY-MM-DD, today, tomorrow (default: today)"),
    nonstop: bool = typer.Option(False, "--nonstop", "-n", help="nonstop only (these carry the lowest one-way economy fare seen, USD; ~ = an older price)"),
    as_json: bool = typer.Option(False, "--json", help="one object: {title, summary, url, options: [{title, rows, notes}]}"),
) -> None:
    """The flights between two places on one day: nonstop or up to two stops, with times and layovers."""
    try:
        a, z = flight_mod.parse_airports(origin), flight_mod.parse_airports(dest)
    except ValueError as e:
        _die(str(e), as_json=as_json, code="usage")
    t = flight_mod.trip(a, z, _flight_day(day, as_json), nonstop=nonstop)
    _flight_cost()
    if t is None or not t.options:
        _no_results(f"No flights {a} → {z}{f' on {day}' if day else ''}{' nonstop' if nonstop else ''}.", as_json)
    if as_json:
        _flight_json(t)
        return
    typer.echo(t.text.rstrip())


# --- yt command (root-level) ---


def _yt_models() -> list[str]:
    """Lazy model completion — cli_web doesn't import llm at module load."""
    from . import models as models_mod

    return models_mod.available_models()


_REFRESH_HELP = "ignore the cache: fetch the transcript again (and re-run -s, which costs again)"


def _say_condensed(c) -> None:
    """stderr: who wrote it, from what, what it cost — or that it came from the cache."""
    cost = f"${c.usd:.4f}" if c.usd is not None else "cost unknown"
    when = f"cached {c.created[:10]}" if c.cached else cost
    typer.echo(f"[condensed by {c.model} from the {c.input} · {c.input_tokens:,}→{c.output_tokens:,} tok · {when}]", err=True)


@yt_app.command("transcript")
def yt_transcript(
    url_or_id: str = typer.Argument(..., help="YouTube URL or 11-char video id"),
    condense: bool = typer.Option(
        False, "--summarize", "-s", help="a model watches the video and writes up every point, filler cut (costs; cached)"
    ),
    model: str = typer.Option(None, "--model", "-m", help="model for -s (default Gemini Flash)", autocompletion=_yt_models),
    as_json: bool = typer.Option(False, "--json", help="emit [{start, text, duration}] snippets (with -s: the write-up and its cost)"),
    refresh: bool = typer.Option(False, "--refresh", help=_REFRESH_HELP),
) -> None:
    """Video → transcript as plain text (`ko yt <url>` is short for this). Free, cached; `-s` for a write-up."""
    try:
        vid = yt_mod.video_id(url_or_id)
    except ValueError as e:
        _die(str(e), as_json=as_json, code="usage")
    if condense:
        c = yt_mod.condense(vid, model=model, refresh=refresh)
        _say_condensed(c)
        typer.echo(json.dumps(asdict(c), ensure_ascii=False) if as_json else c.text)
        return
    try:
        segs = yt_mod.snippets(vid, refresh=refresh)
    except yt_mod.YtError as e:
        paid = f" — `-s` has a model watch the video instead ({yt_mod.WRITEUP_COST})" if e.code in ("ip_blocked", "no_captions") else ""
        _die(f"{e}{paid}", as_json=as_json, code=e.code)
    text = yt_mod.join(segs)
    if as_json:
        _emit_json(segs)
        return
    typer.echo(f"[{vid}  ~{len(text) // 4:,} tokens]", err=True)
    typer.echo(text)


_MAX_WRITEUPS = 5  # `info -s` pays per uncached video; past this, ask again on purpose


@yt_app.command("info")
def yt_info(
    urls: list[str] = typer.Argument(..., help="YouTube URLs or 11-char video ids (many in one call)"),
    full: bool = typer.Option(False, "--full", help="the whole transcript instead of an excerpt"),
    condense: bool = typer.Option(False, "--summarize", "-s", help="add the `-s` write-up for each video (costs; cached)"),
    as_json: bool = typer.Option(False, "--json", help="emit a JSON list, one object per video"),
) -> None:
    """Videos' metadata plus their transcript (fetched free per video): an excerpt, --full, or why there's none."""
    try:
        uncached = [u for u in urls if condense and not yt_mod.is_condensed(u)]
        if len(uncached) > _MAX_WRITEUPS:
            raise ValueError(
                f"-s would pay for {len(uncached)} new write-ups ({yt_mod.WRITEUP_COST} each); ask for {_MAX_WRITEUPS} or fewer "
                "at a time, or one by one with `ko yt <url> -s`"
            )
        videos, missing = yt_mod.infos(urls)
    except ValueError as e:
        _die(str(e), as_json=as_json, code="usage")
    out = []
    for v in videos:
        row = asdict(v) | {"url": v.url, "transcript": yt_mod.transcript_status(v.id, full=full)}
        if condense:
            try:
                c = yt_mod.condense(v.id)
                _say_condensed(c)
                row["condensed"] = c.text
            except Exception as e:
                row["condensed"] = None
                typer.echo(f"[{v.id}: write-up failed: {e}]", err=True)
        out.append(row)
    if not videos:
        _die("none of those videos exist or are public", as_json=as_json, code="not_found")
    out += [{"id": m, "error": "no such video, or it is private", "code": "not_found"} for m in missing]
    if missing:
        typer.echo(f"[not found or private: {', '.join(missing)}]", err=True)
    if as_json:
        typer.echo(json.dumps(out, ensure_ascii=False))
        return
    for i, r in enumerate(row for row in out if "error" not in row):
        views = f"{r['views']:,}" if r["views"] is not None else "hidden"
        t = r["transcript"]
        tx = (t.get("text") or t.get("excerpt")) if t["available"] else f"(none: {t['code']})"
        typer.echo(
            ("\n---\n" if i else "")
            + f"{r['title']}\n{r['channel']}  ·  {r['published_at']}  ·  {r['duration']}  ·  {views} views  ·  "
            f"{r['language'] or 'language not set'}  ·  uploaded captions {'yes' if r['uploaded_captions'] else 'no'}\n{r['url']}\n\n{r['description']}\n\n## Transcript\n{tx}"
            + (f"\n\n## Write-up\n{r['condensed']}" if r.get("condensed") else "")
        )


@yt_app.command("channel")
def yt_channel(
    ref: str = typer.Argument(..., help="@handle, channel id (UC…), or channel URL"),
    last: int = typer.Option(None, "--last", "--n", "-n", help="how many of the newest uploads (default 10; all of them with --since)"),
    since: str = typer.Option(None, "--since", help="only uploads from this date/time on: 2026-10-01 or 2026-10-01T09:00:00Z"),
    shorts: bool = typer.Option(False, "--shorts", help="include Shorts (left out by default)"),
    as_json: bool = typer.Option(False, "--json", help="emit JSON with full descriptions"),
) -> None:
    """A channel's newest uploads, newest first, Shorts left out: publish time, duration, URL, title (TSV)."""
    try:
        ch = yt_mod.channel(ref, last, since, shorts=shorts)
    except ValueError as e:
        _die(str(e), as_json=as_json, code="usage")
    if ch.hidden:
        typer.echo(f"[{ch.title}: skipped {ch.hidden} private, deleted or not-yet-live uploads]", err=True)
    if ch.shorts_skipped:
        typer.echo(f"[{ch.title}: left out {ch.shorts_skipped} Shorts — --shorts to include them]", err=True)
    if ch.unchecked:
        typer.echo(f"[{ch.title}: couldn't check {ch.unchecked} short uploads for being Shorts; kept them (is_short: null)]", err=True)
    if ch.more:
        typer.echo(f"[{ch.title}: showing the newest {len(ch.uploads)}; there are more — raise -n or use --since]", err=True)
    if as_json:
        uploads = [asdict(u) | {"url": u.url} for u in ch.uploads]
        typer.echo(json.dumps({"id": ch.id, "title": ch.title, "uploads": uploads}, ensure_ascii=False))
        return
    if not ch.uploads:
        _no_results(f"{ch.title} has no public uploads" + (f" since {since}" if since else ""), as_json=False)
    for u in ch.uploads:
        typer.echo(f"{u.published_at}\t{u.duration}\t{u.url}\t{_tsv_cell(u.title)}")


# --- pkg ---


@pkg_app.command("info")
def pkg_info(
    names: list[str] = typer.Argument(
        ..., help="package names (`npm:x`, `pypi:x`, or GitHub `owner/repo`); several = a comparison table"
    ),
    as_json: bool = typer.Option(False, "--json", help="an array, one object per package found; {query, error, code} for a miss"),
) -> None:
    """Latest version and date (and what the release-age floor picks), this repo's locked version, advisories, stars, last push, release notes."""
    from concurrent.futures import ThreadPoolExecutor

    if not all(n.strip() for n in names):
        _die("a package name can't be empty", as_json=as_json, code="usage")

    def one(q: str):
        try:
            return pkg_mod.info(q, notes=len(names) == 1)
        except LookupError as e:
            return {"query": q, "error": str(e), "code": "not_found"}
        except _BUGS:
            raise  # our bug, not the upstream's: surface it
        except Exception as e:
            return {"query": q, "error": f"package lookup failed: {e}", "code": "upstream"}

    with ThreadPoolExecutor() as pool:
        results = list(pool.map(one, names))
    found = [p for r in results if isinstance(r, list) for p in r]
    for r in results:
        if isinstance(r, dict) and not as_json:
            typer.echo(f"[{r['query']}: {r['error']}]", err=True)
    if as_json:
        rows = [row for r in results for row in ([r] if isinstance(r, dict) else [asdict(p) for p in r])]
        typer.echo(json.dumps(rows, default=str))
    elif found:  # nothing on stdout when every name missed
        links = sys.stdout.isatty()
        lines = _pkg_lines(found[0], links) if len(names) == 1 and len(found) == 1 else _pkg_table(found)
        for line in lines:
            typer.echo(line)
    if not found:
        _die(f"none of {len(names)} names is an npm or PyPI package", as_json=as_json, code="not_found")


def _pkg_activity(p) -> str:
    return " · ".join(
        x
        for x in [
            f"{_big(p.stars)}★" if p.repo else "no GitHub repo",
            f"last push {p.pushed}" if p.pushed else "",
            f"{p.releases_1y} releases in a year" if p.releases_1y or p.system != "github" else "",
            (
                f"{_big(p.downloads_week)}/week"
                if p.downloads_week is not None
                else ("" if p.system == "github" else "downloads unavailable")
            ),
        ]
        if x
    )


def _pkg_lines(p, links: bool) -> list[str]:
    head = f"{p.name} ({p.system})  {p.latest}  {p.released or 'date not indexed yet'}"
    if p.floor_pick:
        head += f"  under the {pkg_mod.FLOOR_DAYS}-day floor, {'npm' if p.system == 'npm' else 'uv'} picks {p.floor_pick}"
    out = [head]
    if p.description:
        out.append(p.description)
    if p.deprecated:
        out.append(f"DEPRECATED: {p.deprecated}")
    out.append(_pkg_activity(p))
    out.append(
        " · ".join(
            x
            for x in [
                ", ".join(p.licenses) or "no licence listed",
                f"scorecard {p.scorecard:g}" if p.scorecard is not None else "",
                "provenance verified" if p.provenance else ("" if p.system == "github" else "no provenance"),
                f"{p.open_issues} open issues" if p.open_issues is not None else "",
            ]
            if x
        )
    )
    if p.locked:
        out.append(f"in this repo: {p.locked}" + ("  (latest)" if p.locked == p.latest else ""))
    for label, advs in [("advisories on " + p.latest, p.advisories), ("advisories on your " + p.locked, p.locked_advisories if p.locked != p.latest else [])]:
        if advs:
            out.append(f"{label}: {len(advs)}")
            out += [f"  {a.cvss if a.cvss is not None else '–':>4}  {_link(a.title or a.id, a.url, links)}" for a in advs[:5]]
    if p.recent:
        out.append("earlier: " + " · ".join(f"{v} {d}" for v, d in p.recent))
    if p.dist_tags:
        out.append("tags   " + " · ".join(f"{k}={v}" for k, v in list(p.dist_tags.items())[:6]))
    if p.peer_dependencies:
        out.append("peers  " + " · ".join(f"{k} {v}" for k, v in list(p.peer_dependencies.items())[:6]))
    if p.repo:
        out.append(f"repo   {p.repo}")
    if p.homepage and p.homepage.rstrip("/") != p.repo:
        out.append(f"home   {p.homepage}")
    if p.notes_url:
        out.append(f"notes  {p.notes_url}")
        out += [f"       {line}" for line in p.notes]
    return out


def _pkg_table(pkgs: list) -> list[str]:
    rows = [["package", "latest", "released", "in repo", "stars", "last push", "releases/yr", "downloads/wk", "advisories"]]
    for p in pkgs:
        rows.append([
            f"{p.system}:{p.name}",
            p.latest + (f" (floor: {p.floor_pick})" if p.floor_pick else ""),
            p.released or "–",
            p.locked or "–",
            _big(p.stars) if p.repo else "no repo",
            p.pushed or "–",
            str(p.releases_1y),
            _big(p.downloads_week),
            str(len(p.advisories)) + (f" (yours {len(p.locked_advisories)})" if p.locked != p.latest and p.locked_advisories else ""),
        ])
    return _table(rows)


@app.command(
    "llms",
    short_help="Discover and fetch /llms.txt for a docs site, package, repo, or local project.",
    rich_help_panel=PANEL_WEB,
)
def llms_cmd(
    target: str = typer.Argument(
        ".",
        help="domain/URL (svelte.dev), package (npm:ai, pypi:pydantic-ai), GitHub owner/repo, or local repo dir (default: '.')",
    ),
    full: bool = typer.Option(False, "--full", help="prefer /llms-full.txt over /llms.txt"),
    grep: str | None = typer.Option(None, "--grep", "-g", help="filter llms.txt lines/links matching this text"),
    links: bool = typer.Option(False, "--links", "-l", help="emit TSV of links (title, url, description) instead of raw markdown"),
    out: Path | None = typer.Option(None, "--out", "-o", help="write output to this path"),
    as_json: bool = typer.Option(False, "--json", help="emit JSON"),
) -> None:
    """Fetch `/llms.txt` for a docs site, package, or GitHub repo — or pass a local directory
    (e.g. `ko llms .`) to probe `/llms.txt` across its `package.json` / `pyproject.toml` deps."""
    p = Path(target).expanduser()
    if p.is_dir():
        found = llms_mod.scan_deps(p)
        if not found:
            _no_results(f"No llms.txt endpoints found for dependencies in {p}.", as_json)
        if as_json:
            _emit_json(found)
            return
        typer.echo(f"[{len(found)} dep(s) with llms.txt in {p}]", err=True)
        for item in found:
            typer.echo(f"{item.dep}\t{item.ecosystem}\t{item.url}")
        return

    doc = llms_mod.fetch(target, full=full)
    if links:
        rows = doc.links
        if grep:
            needle = grep.lower()
            rows = [
                lk
                for lk in rows
                if needle in lk.title.lower() or needle in lk.url.lower() or needle in lk.description.lower()
            ]
        if not rows:
            _no_results(f"No matching links in {doc.url}.", as_json)
        if as_json:
            _emit_json(rows)
            return
        typer.echo(f"[{doc.url} · {len(rows)} link(s)]", err=True)
        for lk in rows:
            typer.echo(f"{_tsv_cell(lk.title)}\t{lk.url}\t{_tsv_cell(lk.description)}")
        return

    text = llms_mod.filter_text(doc.text, grep) if grep else doc.text
    if grep and not text.strip():
        _no_results(f"No lines matching {grep!r} in {doc.url}.", as_json)
    if as_json:
        _emit_json({
            "target": doc.target,
            "url": doc.url,
            "full_url": doc.full_url,
            "tokens": len(text) // 4,
            "links": [asdict(lk) for lk in doc.links],
            "text": text,
        })
        return
    typer.echo(f"[{doc.url} · ~{len(text) // 4:,} tokens · {len(doc.links)} links]", err=True)
    _write_doc(text, out)


# --- polymarket commands ---


def _pct(p: float | None) -> str:
    """A probability as people read odds: whole percents, one decimal under 1% and over 99%,
    and never a bare 0% or 100% for a price that isn't exactly 0 or 1."""
    if p is None:
        return "–"
    if 0 < p < 0.001:
        return "<0.1%"
    if 0.999 < p < 1:
        return ">99.9%"
    return f"{p * 100:.1f}%" if 0 < p < 0.01 or 0.99 < p < 1 else f"{p * 100:.0f}%"


def _usd(v: float) -> str:
    for size, unit in ((1e9, "B"), (1e6, "M"), (1e3, "k")):
        if round(v / size, 1) >= 1:
            return f"${v / size:.1f}{unit}"
    return f"${v:.0f}"


def _market_line(m) -> str:
    if m.yes is not None:
        return f"{_pct(m.yes):>5}  {m.label}"
    odds = " · ".join(f"{o} {_pct(p)}" for o, p in m.outcomes) or "no prices"
    return f"       {m.label}: {odds}" if m.label else f"       {odds}"


def _echo_events(events, as_json: bool, per_event: int | None = 5) -> None:
    """Each event: its open markets, most likely first (`per_event` of them; None = all)."""
    if as_json:
        _emit_json([
            {**asdict(e), "url": e.url, "markets": [{**asdict(m), "yes": m.yes} for m in e.open_markets]}
            for e in events
        ])
        return
    for e in events:
        typer.echo(e.title)
        live = e.open_markets
        shown = live if per_event is None else live[:per_event]
        for m in shown:
            typer.echo(f"  {_market_line(m)}")
        facts = [f"{_usd(e.volume)} vol"]
        if len(live) > len(shown):
            facts.insert(0, f"+{len(live) - len(shown)} more")
        if not live:
            facts.insert(0, "no open markets")
        if e.end_date:
            facts.append(f"closes {_fmt_day(e.end_date)}")
        typer.echo(f"  {' · '.join(facts)}")
        typer.echo(f"  {e.url}")
        typer.echo("")


_PM_N = typer.Option(10, "--n", "-n", min=1, help="how many events")
_PM_JSON = typer.Option(False, "--json", help="emit JSON instead of text")


@polymarket_app.command("top")
def polymarket_top(n: int = _PM_N, as_json: bool = _PM_JSON) -> None:
    """What's trading now: active events by 24-hour volume."""
    _echo_events(polymarket_mod.top(n=n), as_json)


@polymarket_app.command("search")
def polymarket_search(
    query: list[str] = typer.Argument(..., help="keywords, e.g. australia election"),
    n: int = _PM_N,
    as_json: bool = _PM_JSON,
) -> None:
    """Active markets matching keywords, with each outcome's probability."""
    q = " ".join(query)
    events = polymarket_mod.search(q, n=n)
    if not events:
        _no_results(f"No active markets for '{q}'. Try fewer, plainer keywords, or `ko polymarket tags <word>`.", as_json)
    _echo_events(events, as_json)


@polymarket_app.command("tags")
def polymarket_tags(
    word: str = typer.Argument(..., help="one word, e.g. elect, pakistan, cricket"),
    as_json: bool = _PM_JSON,
) -> None:
    """Tag names containing a word, to pass to `topic` (some have no open markets now)."""
    found = polymarket_mod.tags(word)
    if not found:
        _no_results(f"No Polymarket tag contains '{word}'.", as_json)
    if as_json:
        _emit_json(found)
        return
    for t in found:
        typer.echo(f"{t.slug}\t{t.label}")


@polymarket_app.command("topic")
def polymarket_topic(
    tags: list[str] = typer.Argument(..., help="one or more tags, narrowest first: pakistan elections"),
    n: int = _PM_N,
    as_json: bool = _PM_JSON,
) -> None:
    """Every open event carrying all the tags, biggest first: `topic australia elections`."""
    events = polymarket_mod.topic(tags, n=n)
    if not events:
        _no_results(f"No active events tagged {' + '.join(tags)}. Check names with `ko polymarket tags <word>`.", as_json)
    _echo_events(events, as_json)


@polymarket_app.command("show")
def polymarket_show(
    ref: str = typer.Argument(..., help="event slug or polymarket.com URL"),
    as_json: bool = _PM_JSON,
) -> None:
    """One event with every open market and its probability."""
    _echo_events([polymarket_mod.event(ref)], as_json, per_event=None)


# --- reddit commands ---


@reddit_app.command("search")
def reddit_search(
    query: list[str] = typer.Argument(..., help="search query (multiple words need no quotes)"),
    sub: str = typer.Option(None, "--sub", "-r", help="limit to one subreddit (e.g. LocalLLaMA or r/LocalLLaMA)"),
    sort: str = typer.Option("relevance", "--sort", help="relevance | top | new | comments"),
    days: int = typer.Option(None, "--days", "-d", help="only posts from the last N days"),
    months: int = typer.Option(None, "--months", "-m", help="only posts from the last N months"),
    n: int = typer.Option(15, "--n", "-n", min=1, max=100, help="max results"),
    as_json: bool = typer.Option(False, "--json", help="emit JSON array instead of TSV"),
) -> None:
    """Search Reddit posts (TSV: date, score, comments, subreddit, title, url). Composes with `ko fetch` / `ko reddit thread`."""
    q = " ".join(query)
    posts = reddit_mod.search(q, sub=sub, sort=sort, days=days, months=months, n=n)
    if not posts:
        scope = f" in r/{sub.removeprefix('r/')}" if sub else ""
        _no_results(f"No Reddit posts for '{q}'{scope}.", as_json)
    if as_json:
        _emit_json(posts)
        return
    for p in posts:
        typer.echo(
            "\t".join(
                (
                    p.date or "-",
                    str(p.score),
                    str(p.num_comments),
                    f"r/{p.subreddit}",
                    _tsv_cell(p.title),
                    p.url,
                )
            )
        )


@reddit_app.command("thread")
def reddit_thread(
    ref: str = typer.Argument(..., help="Reddit thread URL, redd.it/<id>, or bare post id"),
    sort: str = typer.Option("top", "--sort", help="top | best | new | controversial | old | qa"),
    n: int = typer.Option(50, "--n", "-n", min=0, help="max comments to show"),
    depth: int = typer.Option(6, "--depth", min=1, help="max comment nesting depth"),
    as_json: bool = typer.Option(False, "--json", help="emit JSON {post, comments}"),
) -> None:
    """Read a Reddit post and its comment tree as clean Markdown."""
    t = reddit_mod.thread(ref, sort=sort, limit=max(n, 1), depth=depth)
    if as_json:
        typer.echo(json.dumps(asdict(t), ensure_ascii=False))
        return
    typer.echo(reddit_mod.render_thread_md(t, max_comments=n).rstrip())
