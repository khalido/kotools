# Handover — 2026-12-02

Read CLAUDE.md first, then this. History lives in WORKLOG; this is only what's open.

## Just done

- **One agent (2026-11-17, merged to main and pushed 2026-11-18).** `ko ai` absorbed `agent research|repo|tv` as on-demand capabilities; the old names are hidden aliases. Terminal `ko ai` no longer stops at the first narration, piped output keeps the whole answer. Guardrails: $1 budget per run (`--budget`) and big tool results spilled to disk; smart research $12.58 (old agent) → $0.71. Trial and numbers: WORKLOG 2026-11-17.
- **Gmail inline images (2026-11-18).** ko-built image emails now survive a send from Gmail's web UI: images are named parts with `X-Attachment-Id`. Before, Gmail turned them into links only KO could open, and six Everx emails went out with broken images. Inline images display at most 800px wide. `draft show` prints Markdown (html-to-markdown, as thinker uses), lists inline images apart from attachments, and warns on Gmail-only image links. Tested round trip to KO: Gmail send, ko send, and an edit in Gmail. WORKLOG 2026-11-18.
- **`ko ai` loop guard:** harness `DetectLoops` at its defaults, with a stderr note.
- **Packages (2026-12-02):** pydantic-ai 2.77 / harness 0.77, openai 3.61, xdk 0.13, httpx2 2.17, html-to-markdown 3.24, fastmcp-slim 4.2.6 (drops authlib/joserfc). Keep the one-day release-age floor (`exclude-newer = "1 day"`); exempt one package with `--exclude-newer-package` when a fix matters.

## Next, in order

0. **`ko nb` (Gemini Notebook) and `ko contacts`: KO is building these with Antigravity.** The brief is below, under "Brief: notebook + contacts".
1. **Google MCP rule, deadline 1 Feb 2027:** agents must reach Workspace through Google's MCP servers, and agents calling `ko gmail`/`cal`/`drive` over bash are in scope. Plan and sources: `docs/google-mcp.md`. Step 1 (read the MCP tool reference) and step 2 (prototype the Gmail MCP with an `is_agentic` client) come first.
2. **One agent follow-ups** (`docs/ideas.md` "One agent: follow-ups"): KO's call on tool overlap; prompt caching. Also proposed, not built: `gmail draft send` refuses a draft with Gmail-only image links (gate in the module).
3. **Key registry:** one table of API keys that `ko doctor` rows are generated from (advisor's one medium-sized build).
4. Decide `ko brief`'s future (keep, fold into `ko ai`, or drop).
5. Reddit in `ko fetch` is down (mirrors churn); the durable fix is Reddit's OAuth API (app "kotools" registered, see `fetch.py`).
6. `ko decided "<question>"`: a Jev judge over WORKLOG, CLAUDE.md files and `docs/` so agents check before asking (KO wants it; sketch first).
7. Later: `lazy import` (PEP 810) for `_cli_shared.lazy()`; move the live-network test out of the default suite (`tests/test_gsheets.py:494`); retire `docs/assistant.md` and `docs/yaad.md`.

## Brief: notebook + contacts

Done (2026-11-30):
- KO enabled the Gemini Notebook API and the People API in `kotools-500611`. `google_auth.py` requests `contacts.readonly` and `notebook` (`notebook.readonly` under `--readonly`), `describe_scopes` reports both, and `"people": ("people", "v1")` is registered in `_APIS`.
- Built `src/ko/notebook.py` (`ko nb` / `notebook`: `ls`, `show`, `new`, `add`, `rename`) and `src/ko/contacts.py` (`ko contacts <query>` / `ls`), wired in `cli_google.py`, `cli.py`, and `cli_doctor.py`, with unit + token-gated smoke tests (`tests/test_notebook.py`, `tests/test_contacts.py`).

**Verified live (2026-11-30)**
- `ko nb -a home` (`khalid.omar@gmail.com`): `ls`, `show <title>`, `new`, `rename`, `add` (URL + dedupe + local file via `UploadSource` + stdin Markdown + 2s polling to `ACTIVE`) all pass end-to-end. (Delete `"ko nb test verified (safe to delete)"` in notebook.google.com UI when convenient.)
- `ko contacts -a home`: `ls`, bare `<query>` search, and `--other` (both `ls --other` and `<query> --other`) all pass live against People API (`people.googleapis.com` enabled on project `773767665024`).

**Still to do**
- Re-consent `kd` / `sfl` (`ko google auth kd` / `sfl`) whenever you want `contacts`, `other-contacts`, and `youtube` on those accounts too.

## Brief: local WhatsApp reader (`ko wa`, read-only)

Verified on KO's Mac (2026-12-08): WhatsApp Desktop stores its local message history in an unencrypted Core Data SQLite database (WAL mode) at:
`~/Library/Group Containers/group.net.whatsapp.WhatsApp.shared/ChatStorage.sqlite` (~178 MB, actively synced by the desktop app; companion `ContactsV2.sqlite` in the same folder).

**Key schema facts (to verify once readable):**
- Tables: `ZWACHATSESSION` (chats/groups, e.g. Everx CRM), `ZWAMESSAGE` (messages, `ZTEXT`, `ZISFROMME`, `ZMESSAGEDATE`, `ZCHATSESSION`, `ZGROUPMEMBER`), `ZWAGROUPMEMBER` + `ZWAPHONENUMBERLIDPAIR` / `ContactsV2.sqlite` (needed to resolve modern `@lid` group sender IDs to names/numbers).
- Timestamps are Core Data epoch (`2001-01-01`), i.e. Unix timestamp `= ZMESSAGEDATE + 978307200`.
- Open read-only with `sqlite3.connect("file:<path>?mode=ro&immutable=0", uri=True)` (or copy/backup if WhatsApp holds a lock — WAL mode generally allows concurrent readers).

**macOS permission gate (TCC):**
- `~/Library/Group Containers/` is protected by **System Settings → Privacy & Security → Full Disk Access**. Without it, opening the file raises `PermissionError` (`EPERM`).
- **Recommended privacy boundary:** grant Full Disk Access to your terminal app (Ghostty / Terminal / iTerm) rather than Antigravity, so you can run `ko wa` from a shell while keeping Antigravity out of `Group Containers`. If `ko wa` hits `EPERM`, fail cleanly (`code="auth"`) naming the exact System Settings pane.

**Proposed read-only CLI surface (zero new deps, stdlib `sqlite3`):**
- `ko wa` / `ko wa chats [-n 20] [--json]` — recent chats & groups with last-message time and unread count.
- `ko wa read "<chat>" [-n 30] [--since 7d] [--json]` — substring match on chat/group title (e.g. `ko wa read "everx crm"`), sender-resolved transcript.
- `ko wa search "<query>" [--chat "<chat>"] [-n 20] [--json]` — message search across chats or scoped to one group.
- Read-only by construction (no send/write commands).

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

- Python 3.15, pydantic-ai 2.77. The installed `ko` is a uv tool env that ignores `uv lock`; reinstall against the lock: `uv export --frozen --no-hashes --no-dev --no-emit-project -o /tmp/c.txt && uv tool install --reinstall --compile-bytecode -e . -c /tmp/c.txt` (keep `--compile-bytecode`: agent shells set `PYTHONDONTWRITEBYTECODE=1`).
- koevguide calls `ko yt channel --json`; shape changes there break it.
- ko vs jaldi split stands: no new gmail/cal features in ko.
- ops/.venv is Python 3.14 with kotools editable by hand; it breaks on its next rebuild.
