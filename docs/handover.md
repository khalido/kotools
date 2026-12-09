# Handover — 2026-12-09

Read CLAUDE.md first, then this. History lives in WORKLOG; this is only what's open.

## Just done (2026-12-09)

- **`ko wa`: WhatsApp via wacli.** Chats, read one or several chats or one sender, search, `get` a file (`-t` transcribes a voice note, Urdu → English), `send` (opt-in, confirmed), `me` (message KO, headed with project and agent), `sync`. Reads sync first when the archive is over 15 min old. Why and how: WORKLOG 2026-12-09.
- **`[commands] only = [...]`**: a box (the family Pi) registers just some commands; `doctor` and `logs` always on. WORKLOG 2026-12-09.
- **Audio through the gateway:** `GatewayChatModel` sends audio as a `file` part, so `ko llm -f x.oga` works for any format.

## Next, in order

1. **Google MCP rule, deadline 1 Feb 2027:** agents must reach Workspace through Google's MCP servers, and agents calling `ko gmail`/`cal`/`drive` over bash are in scope. Plan and sources: `docs/google-mcp.md`. Step 1 (read the MCP tool reference) and step 2 (prototype the Gmail MCP with an `is_agentic` client) come first.
2. **`ko wa` follow-ups:** a read-only `wa` toolset for `ko ai`; `send --reply-to` in a group is untested (may need wacli's `--reply-to-sender`); a cross-chat unread digest is the one case for reading `wacli.db` directly.
3. **The Pi:** install ko with `[commands] only`. `ko doctor` still prints the Google accounts block there, and `sum`'s LLM key has no row when `llm` isn't listed.
4. **One agent follow-ups** (`docs/ideas.md` "One agent: follow-ups"): KO's call on tool overlap; prompt caching. Also proposed, not built: `gmail draft send` refuses a draft with Gmail-only image links (gate in the module).
5. **Key registry:** one table of API keys that `ko doctor` rows are generated from.
6. Decide `ko brief`'s future (keep, fold into `ko ai`, or drop).
7. `ko decided "<question>"`: a Jev judge over WORKLOG, CLAUDE.md files and `docs/` so agents check before asking (KO wants it; sketch first).
8. Later: `lazy import` (PEP 810) for `_cli_shared.lazy()`; move the live-network test out of the default suite (`tests/test_gsheets.py:494`); retire `docs/assistant.md` and `docs/yaad.md`.

## `ko wa`: things the code can't tell you

- wacli (`brew install openclaw/tap/wacli`, v0.28.0) is linked to KO's account. Its store is `~/.wacli`. KO sometimes runs `wacli sync --follow` in the Rex session named "wacli"; while it runs, ko never syncs and sends go through it.
- wacli never syncs on its own. ko syncs before a read when wacli's `last_sync_at` is over `[whatsapp] sync_after` minutes old (default 15, ~8 s).
- wacli issue #580 (open): a send with no sync running acks the offline backlog without storing it. That's why `send`/`me` sync first. `get` fetches files without a WhatsApp connection, so it's safe.
- Notes to self (`ko wa me`) don't notify on KO's phone: a record, not an alert. Chota sending would be the alert route.
- `GatewayChatModel` overrides private pydantic-ai methods (video and audio parts): recheck on upgrades with `ko yt -s` and `ko wa get … -t`.
- Per-project use: a CLAUDE.md line naming the exact chat, e.g. `WhatsApp: group "SFL MES"; check with ko wa "SFL MES" --since 1d`.

## Waiting on KO

- Telemetry check: set `POSTHOG_API_KEY` and `[telemetry] enabled = true`, run `ko llm "hi"` and `ko ai`, check `$ai_generation` events land in PostHog, close issue #2.
- Keys: `REDDIT_CLIENT_ID` + `REDDIT_CLIENT_SECRET` (app "kotools"; until set, `ko reddit` fails and `ko fetch` Reddit falls back to mirrors, which are down), `OMDB_API_KEY` (OMDb scores), AeroDataBox (`ko flight` fallback, designed in `docs/flight.md`); set `[tmdb] my_providers`.
- Gmail: delete test draft `r-39674769328854445` and everx's "OLD, delete" drafts (`ko gmail draft delete --yes`).
- `ko google auth kd` / `sfl` to add the YouTube and Contacts scopes; whether the OAuth app is still in Testing (7-day tokens).
- Delete "ko nb test verified (safe to delete)" in notebook.google.com.
- Unpushed release-age commits in thinker and koevguide (main) and everx (branch `deps/release-age-1-day`).
- `ruff format` repo-wide in one commit, or never (rewrites 43 files; don't run it inside other work).
- Issue #1 (opencode app plus secrets).
- The `ko publish` PIN patch in `ops/proposals/uts-tmos-robot-arm/src/index.ts` is uncommitted in ops.

## Where things stand

- Python 3.15, pydantic-ai 2.79. The installed `ko` is a uv tool env that ignores `uv lock`; reinstall against the lock: `uv export --frozen --no-hashes --no-dev --no-emit-project -o /tmp/c.txt && uv tool install --reinstall --compile-bytecode -e . -c /tmp/c.txt` (keep `--compile-bytecode`: agent shells set `PYTHONDONTWRITEBYTECODE=1`).
- koevguide calls `ko yt channel --json`; shape changes there break it.
- ko vs jaldi split stands: no new gmail/cal features in ko.
- ops/.venv is Python 3.14 with kotools editable by hand; it breaks on its next rebuild.
