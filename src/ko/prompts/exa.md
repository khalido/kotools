---
name: exa
description: When to reach for semantic search vs fetch/papers, plus the agent defaults
---
# Searching the web with `ko exa`

Exa is a **neural/semantic** search engine — it matches on meaning, not keywords, and can
return clean page content in the same call. Reach for it when you want *pages about an idea*
(labs, faculty, blog posts, company/people pages), not a known URL. Docs: https://exa.ai/docs

## exa vs the neighbours
- **`ko exa search "<idea>"`** — find pages by meaning. The seed-finder for web research.
- **`ko fetch <url>`** — you already have the URL; want the markdown. (arxiv/PDF/YouTube-aware.)
- **`ko papers search`** — scholarly literature + citation graph (OpenAlex). Prefer it for papers;
  Exa's `--category 'research paper'` is the web-flavoured alternative.

## Agent defaults (what to actually type)
- Default is each hit's **highlights**: the passages most relevant to the query, sized by Exa
  (~2,500 chars a hit). `--summary` gives a short blurb instead (an LLM call per hit, ~$0.001 each: doubles a 10-hit search).
- **`--long`** pulls a full-text excerpt when you need to read, not just triage.
- **`--type`**: `auto` (default, let Exa pick) is right almost always. `lite` costs about half
  and serves cached pages only, fine for triage when freshness doesn't matter; `deep`/`deep-reasoning`
  for hard multi-hop research (slower, pricier). `fast`/`instant`/`neural` are legacy.
- Each search prints its cost on stderr (`[exa · $0.007]`).
- **Name the kind of page in the query** ("The Wager review", "H100 pricing page"): on `auto`
  that steers results far more than anything else. Reviews of a book or film have their own
  commands with the recipe baked in: `ko book "<title>"` and `ko tv "<title>" -r`.
- **Primary sources:** for a question an official source should settle (a regulation, a filing,
  a guideline, official statistics), start the query with "Prefer a specific primary or official
  answer page." Leave it off lookups, how-tos and quick facts: there it swaps the page that answers
  for a generic official one.
- **Exact phrases:** straight double quotes favour pages with the phrase but don't guarantee it;
  check the text. If a `site:` or quoted phrase matches nothing, Exa drops it and says so on
  stderr (`[exa notice] …`): those results ignored the restriction.
- **`--category`**: focus the index — `'research paper'`, `news`, `company`, `pdf`, `'personal site'`,
  `'financial report'`, `people`. `--category 'research paper'` upgrades the old `--domains .edu` trick.
- **`--domains .edu`** / `--domains <uni>` still works for labs/faculty/admissions pages.

## Freshness (`--max-age-hours`)
Controls how stale a *cached* page may be before Exa re-crawls it live:
`0` = always live-crawl (freshest, slowest), `-1` = cached only (fastest), omitted = live-crawl
only as a fallback. Pair with `--category news` for "what happened today".

## Fetching known URLs
`ko exa get <url> …` → clean markdown for URLs you already have. A dead/blocked URL is reported on
stderr (`no content for: … (error)`) and skipped — exit 0 if *any* URL succeeded, exit 1 if none do.

## Notes
- `--json` on `search` for structured hits (url, title, score, date, summary/highlights/text).
- `score` is 0.0 unless `--type neural`; `text` is null unless `--long` — both by design, not bugs.
- Needs `EXA_API_KEY` (`ko doctor` checks it). Deep-search types and large `--long` fetches cost more.
