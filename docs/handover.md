# Handover — 2026-12-28

Read CLAUDE.md first, then this. History lives in WORKLOG; this is only what's open.

## Just done

- **v2026.12.14 released** (tag, GitHub release, PyPI). It needs Python 3.15: on 3.14, uv resolves the broken 2026.7.27, so the README and `install-check.yml` use `--python 3.15`. The README has a section on Google's 1 Feb 2027 MCP rule.
- **Review round on drive/gsheets:** `drive pull` skips names that differ only in case, and the summary says so. `gsheets changes` never diffs against a missing revision. Tests were added for push-file, move and `_any_id`.
- **Mentions tested:** `+email` and `--assign` comments both email people who have access, batched about 5 minutes later. The test sheet "ko style test" is still shared between two of KO's accounts.
- **`ko publish` fixes from a Gemini review** (2026-12-15):
   - `rm` deletes only sites in ko's registry unless `--force`; the gate is in `delete_worker()`.
   - Custom-domain sites set `workers_dev: false`.
   - `cf_creds()` takes the token and account id from one source.
   - The registry is written with `write_atomic`, and a corrupt one fails loud.
   - `ko doctor` flags a missing account id.
   - The stale `ko prompt publish` brief is deleted.
- **Packages upgraded** (2026-12-16): 22 in `uv.lock`, wrangler 4.152 → 4.173 in `package-lock.json`. Suite passes (1,377); live checks on llm (text, audio, schema), decide, sum, ai, arXiv fetch, exa, x, gmail, drive, cal, pdf, doc, `yt -s` through the gateway, and a wrangler dry run. google-genai is now 3.x: it defaults to API `v1`, but pydantic-ai sets `v1beta`, so ko is unaffected. Its free-tier route was only tested as far as a key error (no key set).
- **One X post by link** (2026-12-22): `ko x <url>` and `ko fetch <url>`, up to 1.5 cents a post, half a cent once the author is known. Author names are kept 30 days in `x_cache.json`, for every `ko x` read. Reviewed by Gemini and two Sonnet agents (2026-12-25), findings fixed. X's author charge is close to its 1-cent list price: six lookups took $0.05 off the balance. Long retweets in `ko x` lists still end in "…" (full text is one more read each). X Articles (long-form) are untested. Packages upgraded the same day (pydantic-ai 2.83, xdk 0.18.1, wrangler 4.176).
- **Substack in `ko fetch`** (2026-12-25): paid articles warn that the text may be only the preview (any site with `isAccessibleForFree: false`), and reader comments are left out. The warning doesn't reach archive.today or Exa text.
- **Packages upgraded again** (2026-12-18): 21 in `uv.lock` (pydantic-ai 2.82, google-genai 3.11, liteparse 2.25, sse-starlette 4.0), wrangler 4.175. Suite passes (1,436); live checks on llm (text, schema), decide, ai, sum, cal, drive, exa, pdf, doc, `yt -s` and `brief --raw`. Not run: a wrangler deploy or dry run.
- **Paper tools fixed** (2026-12-16; WORKLOG has the why): `ko arxiv` queues across processes and caches, `ko papers` takes KO's OpenAlex key (in `~/.zshrc.local`, $1 a day) and searches titles and abstracts of every work type, `--semantic` searches by meaning, retracted papers are marked, `ko hf top` respects its period, `ko fetch` warns on short pages. Reviewed by Gemini, then the arXiv queue was rewritten from its findings, and reviewed again by `/ko-review` and Gemini. An Opus big-picture review (2026-12-16) then cleared the push.
- **Sheets** (2026-12-27): `info` shows each tab's shape, `get` reads several ranges in one call.
- **Push check for private names** (2026-12-17): `scripts/pre-push`, installed in this clone only. The list, `~/.config/ko/private-words.txt`, is not in dotfiles, so it has no backup yet.

## Next, in order

1. **Paper tools: leftovers.** `ko fetch` on a JSON API URL opens a browser and wraps the JSON in backticks. OpenReview has no route (its page and API both refuse scripts): look for an arXiv copy, or download by hand and use `ko doc`. `papers bib` and `papers similar` don't say when a paper is retracted.
2. **`ko publish` follow-ups.** The key fixes from the Gemini review are done (CHANGELOG Unreleased). Only KO runs `ko publish`, for quick throwaway sites, so the `khalido.dev` default stays. Still open:
   - The overwrite guard `worker_exists()` passes when it can't tell (no token). KO has the `KO_CLOUDFLARE_*` pair, so it works here.
   - `list --cf` never flags Workers that were deleted on Cloudflare; `worker_domains()` keeps one hostname per Worker.
   - Existing site configs keep `*.workers.dev` on. Only new sites get `workers_dev: false`.
   - Prototype on its own: `wrangler deploy --assets <dir> --name <n>` for `ko publish report.html`, with no config file (check the flag exists first). Also a plain Worker for PIN-only sites, so they need no Hono or `npm install`.
3. **Google MCP rule: KO takes this on in January, deadline 1 Feb 2027 — [issue #4](https://github.com/khalido/kotools/issues/4):** evaluate Google's MCP servers against every ko Google command (does MCP do all we need, and how well?), then decide how ko serves both callers: KO at a shell on REST, agents through an agentic client. Evaluation by mid-January. Plan and sources: `docs/google-mcp.md`. KO's leaning: keep the ko commands and have them call Google's MCP servers when an agent is the caller. Check that against the terms first.
4. **`ko wa` follow-ups:** a read-only `wa` toolset for `ko ai`; `send --reply-to` in a group is untested (may need wacli's `--reply-to-sender`); a cross-chat unread digest is the one case for reading `wacli.db` directly.
5. **The Pi:** v2026.12.14 is on PyPI (12-14); `uv tool install --python 3.15 kotools`, keys in `~/.config/ko/config.toml` `[keys]` over ssh, and `[commands] enabled`. `ko doctor` still prints the Google accounts block there, and `sum`'s LLM key has no row when `llm` isn't listed.
6. **One agent follow-ups** (`docs/ideas.md` "One agent: follow-ups"): KO's call on tool overlap; prompt caching. Also proposed, not built: `gmail draft send` refuses a draft with Gmail-only image links (gate in the module).
7. **`ko drive share <id> <email> --role`** (always confirmed): deferred by KO 2026-12-13, the browser does it. `mv` into a shared drive: a Sheet moved from another account's My Drive folder into a shared drive with the same addParents/removeParents call (2026-12-13; id and link kept). A folder and a file another account owns are untested.
8. **Key registry:** one table of API keys that `ko doctor` rows are generated from.
9. **`ko brief`: make it a daily habit** (KO wants to use it). Run and fixed 2026-12-16; about 35 s and $0.004. Open: how it reaches KO each morning (a note to self on WhatsApp doesn't notify; Chota could send it), TickTick tasks due today, and speed (mail is fetched one thread at a time).
10. `ko decided "<question>"`: a Jev judge over WORKLOG, CLAUDE.md files and `docs/` so agents check before asking (KO wants it; sketch first).
11. **`ko decide --each`** cuts rows over 1,600 characters and doesn't say so (`_EACH_ROW_MAX_CHARS`, `llm.py`). That breaks fail-loud. `ko decide` has been on Jev 1.16 since 2026-12-16 (it asks for `jev-latest`); the 20 rows per request were measured in November on an older version, so re-measure when touching this.
12. From the Opus review: one cache helper in `dirs.py` (near-copies in fetch, arxiv, flight, polymarket; polymarket crashes on a corrupt file), and a `live` marker so the test suite stops making small paid calls.
13. `ko fetch`: each route adds its own page warnings, so a new warning can miss one; build the page in one shared helper next time a warning is added. `--date` had no uses in 1,269 logged fetches: KO's call to remove it.
14. Later: `lazy import` (PEP 810) in place of imports inside functions, if exa-py#306 stalls; move the live-network test out of the default suite (`test_get_info_on_public_sheet`).
15. **`ko gsheets set` splits quoted TSV cells:** a polars/pandas/Excel TSV with a tab or line break inside a cell lands in the wrong cells, with no warning. `_parse_cells` splits on raw tabs and newlines; Python's `csv` reader with a tab delimiter handles quoting. JSON input is fine.
16. **Six unused `gsheets.py` functions stay for now** (KO, 2026-12-27): `get_ranges`, `write_row`, `write_column`, `write_df`, `add_chart`, `set_conditional_rules`. Existing commands do each job; don't raise it again without new evidence.
17. **Saved links from jaldi** (KO asked 2026-12-16; proposed, not built): an optional, read-only command over `item`, `item_tag` and `item_fts` in `~/Library/Application Support/jaldi/content.db`. Open it with `mode=ro`, read named columns only, stay out of the way where the file is missing, and print the age of the last X sync. X bookmarks need a user sign-in, which jaldi has, so ko needs no X OAuth of its own.

## `ko wa`: things the code can't tell you

- wacli (`brew install openclaw/tap/wacli`, v0.31.0) is linked to KO's account. Its store is `~/.wacli`. KO sometimes runs `wacli sync --follow` in the Rex session named "wacli"; while it runs, ko never syncs and sends go through it.
- wacli never syncs on its own. ko syncs before a read when wacli's `last_sync_at` is over `[whatsapp] sync_after` minutes old (default 15, ~8 s).
- wacli #580 (a send with no sync running lost the offline backlog) is fixed since 0.30, and its docs now say a send needs no sync first. `send`/`me` still do one; dropping it would cut a send's ~12 s, but it needs one real test send, KO's call.
- Tagging (`ko wa send <group> "@Name …"`, `ko wa who`) is built and checked against tags made on the phone, but no tag has been sent through ko yet: KO's call.
- WhatsApp deletes files after a few weeks and the phone can't re-send them (WORKLOG 2026-12-28). Voice notes nobody fetched in time are lost to ko.
- Notes to self (`ko wa me`) don't notify on KO's phone: a record, not an alert. Chota sending would be the alert route.
- `GatewayChatModel` overrides private pydantic-ai methods (video and audio parts): recheck on upgrades with `ko yt -s` and `ko wa get … -t`.
- Per-project use: a CLAUDE.md line naming the exact chat, e.g. `WhatsApp: group "SFL MES"; check with ko wa "SFL MES" --since 1d`.

## Waiting on KO

- **`GEMINI_FREE_API_KEY` is commented out** in `~/.config/ko/config.toml`, so `ko yt -s` pays the gateway. Uncomment it, or say it was deliberate.
- **jaldi's X sign-in has expired**, so no new bookmarks arrive: jaldi Settings ▸ Accounts ▸ X ▸ Reconnect. `ko x` uses its own bearer token and works.
- **Yank kotools 2026.7.14 and 2026.7.27 on PyPI** (KO's login). They break on mcp 2.x, and uv picks them on Python 3.14.
- Refresh the docs site's command list (`~/code/labs/kotools-site`, last updated 5 Nov).

- exa-labs/exa-py#306 (import time): drop nothing in ko until upstream answers.

- Telemetry check: set `POSTHOG_API_KEY` and `[telemetry] enabled = true`, run `ko llm "hi"` and `ko ai`, check `$ai_generation` events land in PostHog, close issue #2.
- Keys: `REDDIT_CLIENT_ID` + `REDDIT_CLIENT_SECRET` (app "kotools"; until set, `ko reddit` fails and `ko fetch` Reddit falls back to mirrors, which are down), `OMDB_API_KEY` (OMDb scores); set `[tmdb] my_providers`.
- Gmail: delete test draft `r-39674769328854445` and everx's "OLD, delete" drafts (`ko gmail draft delete --yes`).
- `ko google auth kd` / `sfl` to add the YouTube and Contacts scopes; whether the OAuth app is still in Testing (7-day tokens).
- Delete "ko nb test verified (safe to delete)" in notebook.google.com.
- Unpushed release-age commits in thinker and koevguide (main) and everx (branch `deps/release-age-1-day`).
- `ruff format` repo-wide in one commit, or never (rewrites 43 files; don't run it inside other work).
- Issue #1 (opencode app plus secrets).
- The `ko publish` PIN patch in `ops/proposals/uts-tmos-robot-arm/src/index.ts` is uncommitted in ops.

## Where things stand

- Python 3.15, pydantic-ai 2.83. The installed `ko` is a uv tool env that ignores `uv lock`; reinstall against the lock: `uv export --frozen --no-hashes --no-dev --no-emit-project -o /tmp/c.txt && uv tool install --reinstall --compile-bytecode -e . -c /tmp/c.txt` (keep `--compile-bytecode`: agent shells set `PYTHONDONTWRITEBYTECODE=1`).
- koevguide calls `ko yt channel --json`; shape changes there break it.
- ko vs jaldi split stands: no new gmail/cal features in ko.
- ops/.venv is Python 3.14 with kotools editable by hand; it breaks on its next rebuild.
