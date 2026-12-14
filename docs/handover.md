# Handover — 2026-12-10

Read CLAUDE.md first, then this. History lives in WORKLOG; this is only what's open.

## Just done (2026-12-10 to 12-13, uncommitted until KO approves)

- **`ko flight` rebuilt on Exa's flight library:** status card, airport board (`ko flight SYD`), `trip A B` with fares; `--json` reshaped (breaking). OAG only as a fallback when its key is set. Design: `docs/flight.md`.
- **`ko news <topic> --days N`:** an Exa search worded for news with a hard date floor, newest first.
- **`ko fetch`:** archive.today's captcha page and Wayback's Cloudflare captures are refused, not returned as the article.
- **`[commands] only` renamed `[commands] enabled`;** the old key fails loud. A turned-off command says so instead of "no such command".
- **Startup:** Google and liteparse imported lazily; `test_commands_load_no_heavy_sdk_until_used` guards it. `ko hn --help` 333 → 205 ms. The rest is exa-py (~230 ms on every Exa call): filed exa-labs/exa-py#306.
- **`ko drive` + `ko gsheets`:** `find`, `ls -1`, `info`, `mkdir`, `mv`, one-file `push`, parallel listing and downloads; `gsheets style`, `batch`, `new --folder`. From two persona tests and sfl-mes's feedback. WORKLOG 2026-12-13.
- **Deps upgraded** (`uv lock --upgrade`); Exa's legacy `score` dropped from `--json`.
- `ko wa` (2026-12-09) is committed but not pushed.

## Next, in order

1. **Google MCP rule, deadline 1 Feb 2027 — [issue #4](https://github.com/khalido/kotools/issues/4):** evaluate Google's MCP servers against every ko Google command (does MCP do all we need, and how well?), then decide how ko serves both callers: KO at a shell on REST, agents through an agentic client. Evaluation by mid-January. Plan and sources: `docs/google-mcp.md`.
2. **`ko wa` follow-ups:** a read-only `wa` toolset for `ko ai`; `send --reply-to` in a group is untested (may need wacli's `--reply-to-sender`); a cross-chat unread digest is the one case for reading `wacli.db` directly.
3. **The Pi:** release first (PyPI's 2026.11.13 predates `ko wa`, `[commands] enabled` and the Exa flight), then `uv tool install --python 3.15 kotools`, keys in `~/.config/ko/config.toml` `[keys]` over ssh, and `[commands] enabled`. `ko doctor` still prints the Google accounts block there, and `sum`'s LLM key has no row when `llm` isn't listed.
4. **One agent follow-ups** (`docs/ideas.md` "One agent: follow-ups"): KO's call on tool overlap; prompt caching. Also proposed, not built: `gmail draft send` refuses a draft with Gmail-only image links (gate in the module).
5. **`ko drive share <id> <email> --role`** (always confirmed): deferred by KO 2026-12-13, the browser does it. `mv` into a shared drive: sfl-mes moved a Sheet sfl owns, from another account's My Drive folder into a shared drive, with the same addParents/removeParents call (2026-12-13; id and link kept). A folder and a file another account owns are untested; sfl-mes doesn't need them (they copy the lab's files).
6. **Key registry:** one table of API keys that `ko doctor` rows are generated from.
7. Decide `ko brief`'s future (keep, fold into `ko ai`, or drop).
8. `ko decided "<question>"`: a Jev judge over WORKLOG, CLAUDE.md files and `docs/` so agents check before asking (KO wants it; sketch first).
9. Later: `lazy import` (PEP 810) in place of imports inside functions, if exa-py#306 stalls; move the live-network test out of the default suite (`tests/test_gsheets.py:494`); retire `docs/assistant.md` and `docs/yaad.md`.

## `ko wa`: things the code can't tell you

- wacli (`brew install openclaw/tap/wacli`, v0.28.0) is linked to KO's account. Its store is `~/.wacli`. KO sometimes runs `wacli sync --follow` in the Rex session named "wacli"; while it runs, ko never syncs and sends go through it.
- wacli never syncs on its own. ko syncs before a read when wacli's `last_sync_at` is over `[whatsapp] sync_after` minutes old (default 15, ~8 s).
- wacli issue #580 (open): a send with no sync running acks the offline backlog without storing it. That's why `send`/`me` sync first. `get` fetches files without a WhatsApp connection, so it's safe.
- Notes to self (`ko wa me`) don't notify on KO's phone: a record, not an alert. Chota sending would be the alert route.
- `GatewayChatModel` overrides private pydantic-ai methods (video and audio parts): recheck on upgrades with `ko yt -s` and `ko wa get … -t`.
- Per-project use: a CLAUDE.md line naming the exact chat, e.g. `WhatsApp: group "SFL MES"; check with ko wa "SFL MES" --since 1d`.

## Waiting on KO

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

- Python 3.15, pydantic-ai 2.80. The installed `ko` is a uv tool env that ignores `uv lock`; reinstall against the lock: `uv export --frozen --no-hashes --no-dev --no-emit-project -o /tmp/c.txt && uv tool install --reinstall --compile-bytecode -e . -c /tmp/c.txt` (keep `--compile-bytecode`: agent shells set `PYTHONDONTWRITEBYTECODE=1`).
- koevguide calls `ko yt channel --json`; shape changes there break it.
- ko vs jaldi split stands: no new gmail/cal features in ko.
- ops/.venv is Python 3.14 with kotools editable by hand; it breaks on its next rebuild.
