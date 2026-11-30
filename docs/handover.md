# Handover — 2026-11-26

Read CLAUDE.md first, then this. History lives in WORKLOG; this is only what's open.

## Just done

- **One agent (2026-11-17, merged to main and pushed 2026-11-18).** `ko ai` absorbed `agent research|repo|tv` as on-demand capabilities; the old names are hidden aliases. Terminal `ko ai` no longer stops at the first narration, piped output keeps the whole answer. Guardrails: $1 budget per run (`--budget`) and big tool results spilled to disk; smart research $12.58 (old agent) → $0.71. Trial and numbers: WORKLOG 2026-11-17.
- **Gmail inline images (2026-11-18).** ko-built image emails now survive a send from Gmail's web UI: images are named parts with `X-Attachment-Id`. Before, Gmail turned them into links only KO could open, and six Everx emails went out with broken images. Inline images display at most 800px wide. `draft show` prints Markdown (html-to-markdown, as thinker uses), lists inline images apart from attachments, and warns on Gmail-only image links. Tested round trip to KO: Gmail send, ko send, and an edit in Gmail. WORKLOG 2026-11-18.
- **`ko ai` loop guard:** harness `DetectLoops` at its defaults, with a stderr note.
- **Packages (2026-11-26):** pydantic-ai 2.73 / harness 0.73. 2.70 needed the wrap-up and loop notes as typed capability parts (`WrapUpPart`, harness `LoopNudgePart`). 2.74/2.75 wait on the one-day floor. Keep the floor (KO agreed 2026-11-18); exempt one package with `--exclude-newer-package` when a fix matters.

## Next, in order

0. **`ko nb` (Gemini Notebook) and `ko contacts`: KO is building these with Antigravity.** The brief is below, under "Brief: notebook + contacts".
1. **Google MCP rule, deadline 1 Feb 2027:** agents must reach Workspace through Google's MCP servers, and agents calling `ko gmail`/`cal`/`drive` over bash are in scope. Plan and sources: `docs/google-mcp.md`. Step 1 (read the MCP tool reference) and step 2 (prototype the Gmail MCP with an `is_agentic` client) come first.
2. **Closed stdout exits 1 and logs an error for every command** (`ko --help | head`, the commonest agent call). One handler in `cli.py` `main()`: exit 0, skip the error log. Typer/click's EPIPE path is `typer/core.py:359`.
3. **One agent follow-ups** (`docs/ideas.md` "One agent: follow-ups"): KO's call on tool overlap; prompt caching. Also proposed, not built: `gmail draft send` refuses a draft with Gmail-only image links (gate in the module); silence trafilatura's urllib3 SOCKS DependencyWarning, which prints on every `ko` command.
4. **Small pre-push leftovers:**
   - `ko fetch ::1` gives `InvalidURL` (code `error`) and `ko fetch https://` (no host) goes to the paid fallbacks; both should be `usage`.
   - Tighten `test_decide_each_raises_a_missing_key_once` to count calls.
   - AGENTS.md's destructive list is missing `gmail draft delete`.
   - `ko prompt decide`: "use `--json` to threshold" (a text `error` cell passes `awk` thresholds).
   - List the real error codes in AGENTS.md.
5. **Key registry:** one table of API keys that `ko doctor` rows are generated from (advisor's one medium-sized build).
6. Decide `ko brief`'s future (keep, fold into `ko ai`, or drop).
7. Reddit in `ko fetch` is down (mirrors churn); the durable fix is Reddit's OAuth API (app "kotools" registered, see `fetch.py`).
8. `ko decided "<question>"`: a Jev judge over WORKLOG, CLAUDE.md files and `docs/` so agents check before asking (KO wants it; sketch first).
9. Later: `lazy import` (PEP 810) for `_cli_shared.lazy()`; move the live-network test out of the default suite (`tests/test_gsheets.py:494`); retire `docs/assistant.md` and `docs/yaad.md`.

## Brief: notebook + contacts

Done already (2026-11-30): KO enabled the Gemini Notebook API and the People API in `kotools-500611`. `google_auth.py` requests `contacts.readonly` and `notebook` (`notebook.readonly` under `--readonly`), and `describe_scopes` reports both. No commands exist yet.

**Before testing**
- The Notebook API rejects Workspace accounts with 403 `WORKSPACE_ACCOUNT_NOT_SUPPORTED`. Both signed-in accounts (`kd`, `sfl`) are on a company domain, so sign in KO's personal Gmail under a new tag: `ko google auth <tag>`.
- That account must have opened notebook.google.com once.
- If the OAuth app is External and in Testing, its tokens die after 7 days. Add the account as a test user, or publish the app.
- Contacts work on every account once it re-consents.
- On the console's Data Access page, adding the two scopes is optional for a Testing app.

**`ko nb` (alias for `notebook`), new module `src/ko/notebook.py`**
- **Calls.** REST at `https://notebook.googleapis.com/v1` through `google.auth.transport.requests.AuthorizedSession(google_auth.get_credentials(readonly, account))`.
  - There's no discovery doc in the client library, so don't add it to `_APIS`.
  - `x-goog-user-project` is only needed for gcloud ADC tokens; ko's own client doesn't need it.
- **Docs.** https://developers.google.com/notebook/docs (each page has a `.md.txt` twin).
  - Methods: notebooks create, get, list (`filter=notebook.is_owner = true`), patch the display name; sources create, upload, get, list.
  - No delete, no Drive URLs and no querying yet (roadmap).
- **Commands, basic first:**
  - `ko nb ls`: notebooks (title, created, id).
  - `ko nb show <notebook>`: sources (title, type, URL, state).
  - `ko nb new "<title>"`.
  - `ko nb add <notebook> <url|file|->...`:
    - a public URL goes in as `web_content` (YouTube too);
    - a local file goes through `UploadSource` at `/upload/v1/{parent}/sources:upload`, up to 200 MiB;
    - `-` takes stdin as `text_content` Markdown;
    - add `--fetch` to push a walled page through `ko fetch` and add the Markdown, since Notebook can't read logins or paywalls;
    - skip a URL already in the notebook (`originalUrl`);
    - poll `GET {source}` every 2s until `ACTIVE` or `FAILED`, and name every failure.
- **Lookup.** `<notebook>` takes a name or an id, matched like `gsheets` aliases.
- **Limits** (fail loud, don't clamp):
  - 20 source adds a minute per user; retry 429 with backoff.
  - Sources per notebook: 50 free, 300 Pro.
  - 1 MB of inline text.
- **Agent rule.** The Workspace MCP rule doesn't cover personal Notebook. Notebook also has its own MCP server at `https://notebook.googleapis.com/mcp` if an agent wants it directly.

**`ko contacts`, new module `src/ko/contacts.py`**
- **Calls.** People API through `google_auth.service("people", ...)`: add `"people": ("people", "v1")` to `_APIS`.
- **Commands, basic first:**
  - `ko contacts <query>`: `people.searchContacts` with `readMask=names,emailAddresses,phoneNumbers,organizations`. Google recommends sending one warm-up request with an empty query first.
  - `ko contacts ls`: `people.connections.list`.
  - `--json`; `-a <tag>` picks the account.
- **Later.** "Other contacts" (people you've emailed but never saved) need `contacts.other.readonly`, a new scope and a re-consent. jaldi's contacts sync asked about this on 2026-11-21.
- **Privacy.** Output holds personal data, so no LLM calls and no caching to disk.

**For both:** follow CLAUDE.md "Adding a subcommand". `_die_from` maps a 403 to a clean error naming the fix (personal account, opened notebook.google.com, re-consent). Smoke tests skip without a token. Each command needs a CHANGELOG line and a row in CLAUDE.md's command table.

## Waiting on KO

- Telemetry check: set `POSTHOG_API_KEY` and `[telemetry] enabled = true`, run `ko llm "hi"` and `ko ai`, check `$ai_generation` events land in PostHog, close issue #2.
- Keys: `OMDB_API_KEY` (OMDb scores), AeroDataBox (`ko flight` fallback, designed in `docs/flight.md`); set `[tmdb] my_providers`.
- Gmail: delete test draft `r-39674769328854445` and everx's "OLD, delete" drafts (`ko gmail draft delete --yes`).
- `ko google auth kd` / `sfl` to add the YouTube scope; whether the OAuth app is still in Testing (7-day tokens).
- Unpushed release-age commits in thinker and koevguide (main) and everx (branch `deps/release-age-1-day`).
- `ruff format` repo-wide in one commit, or never (rewrites 43 files; don't run it inside other work).
- Issue #1 (opencode app plus secrets).
- The `ko publish` PIN patch in `ops/proposals/uts-tmos-robot-arm/src/index.ts` is uncommitted in ops.

## Where things stand

- Python 3.15, pydantic-ai 2.73. The installed `ko` is a uv tool env that ignores `uv lock`; reinstall against the lock: `uv export --frozen --no-hashes --no-dev --no-emit-project -o /tmp/c.txt && uv tool install --reinstall --compile-bytecode -e . -c /tmp/c.txt` (keep `--compile-bytecode`: agent shells set `PYTHONDONTWRITEBYTECODE=1`).
- koevguide calls `ko yt channel --json`; shape changes there break it.
- ko vs jaldi split stands: no new gmail/cal features in ko.
- ops/.venv is Python 3.14 with kotools editable by hand; it breaks on its next rebuild.
