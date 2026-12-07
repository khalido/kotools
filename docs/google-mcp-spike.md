# Google Workspace MCP spike — research & runbook

Prepared 2026-12-03. Companion to [google-mcp.md](google-mcp.md) (policy summary from 2026-11-26).

## Bottom line

Do a **1-hour read-only spike** against `gmailmcp.googleapis.com` before changing any `ko` code. Five findings from Google's docs change how we should think about this:

1. **Cost is $0 if we stay on Standard Tier.** Standard Tier gives **5,000 requests/day per project per product** across GA Workspace MCP servers, with no billing account required. **Do not enroll `kotools-500611` in Scaled Tier:** from 1 April 2027, Scaled Tier bills Gmail, Calendar, and Drive MCP calls from request #1 (zero free daily allowance; $0.10–$0.50 per 1,000 calls).
2. **Each server has two endpoints: `/mcp/v1` and `/mcp/v1self`.** `/mcp/v1` exposes the full toolset (e.g. 30 Gmail tools) and uses MCP form elicitation for user approval on sends/forwards. `/mcp/v1self` is the headless fallback (25 Gmail tools) for clients without elicitation; it omits approval-gated tools and restricts list/search results to items accessible without explicit approval.
3. **"Synthesized summaries" is marketing, not the schema.** `gmailmcp` `get_thread` and `get_message` return full structured `Message` JSON (`plaintextBody`, `htmlBody`, `attachments` metadata, `messageFormat`). `docs`, `sheets`, `drive`, `calendar`, and `people` also expose structured read/write tools.
4. **Gmail MCP `create_draft` supports HTML and inline images.** It takes `htmlBody`, `body`, `replyToMessageId`, `includeSignature`, and `attachments` (`content` base64, `inline: true`, referenced in HTML as `<img src="cid:attN" />`). Whether Gmail's web UI sends those inline images intact (the 2026-11-18 `X-Attachment-Id` bug) must be tested live.
5. **Desktop OAuth clients support `is_agentic`, so `InstalledAppFlow` still works.** The flag is immutable after creation — mint a second Desktop OAuth client in `kotools-500611` and leave the existing human client alone.

**Recommended direction (confirm after the spike):** Keep `ko`'s REST modules for KO at a shell. Do **not** rewrite `gmail.py`, `gcal.py`, `gdrive.py`, `gdocs.py`, and `gsheets.py` onto a dual REST/MCP backend (`handover.md` already holds the line: no new gmail/cal features in `ko`). Route agents directly to Google's MCP servers (or `gws` if the spike shows it is clean), and add only minimal `is_agentic` auth plumbing in `ko` if multi-account switching (`home` / `kd` / `sfl`) hurts in agent hosts.

---

## What changed since 2026-11-26 (verified from docs)

### Enforcement, tiers, and dates

| Date | What happens | Impact on `ko` |
|---|---|---|
| 2026-11-24 | Workspace MCP servers + `gwscli` (`@googleworkspace/cli`) GA; Workspace AI Tools Addendum published | New agentic OAuth flag (`is_agentic`) live now |
| **2027-02-01** | Technical enforcement of the AI Tools Addendum begins | Agents calling Workspace APIs must use Google MCP servers or `gwscli`, with an `is_agentic` OAuth client; bypassing risks throttling or revoked API access |
| **2027-04-01** | Standard Tier caps enforced; Scaled Tier billing starts (Gmail, Calendar, Drive APIs + MCP) | Stay on Standard Tier (5,000 req/day/project/product, free) |

Other policy constraints that still apply:
- **30-day cap on derived data** (embeddings, memory indexes, profiles, org graphs); purge on revocation. `ko` stores only sheet-title aliases and the account email, so it is clean today.
- **No obfuscation:** an agent driving `ko gmail` over bash is a "GWS Access Tool driven by an AI Agent."

### Endpoints and auth mechanics

- **Hosts:** `gmailmcp`, `calendarmcp`, `drivemcp`, `docsmcp`, `sheetsmcp`, `slidesmcp`, `chatmcp`, `tasksmcp` at `https://<name>.googleapis.com/mcp/v1` (fallback `/mcp/v1self`). People is `https://people.googleapis.com/mcp/v1` (no `/mcp/v1self`). Universal Search (Developer Preview) is `https://workspacemcp.googleapis.com/mcp/v1` (`search_corpus`).
- **API enablement:** Enable **both** the product API (`gmail.googleapis.com`) and the MCP service (`gmailmcp.googleapis.com`) in `kotools-500611`.
- **OAuth client:** Either **Desktop app** or **Web application** works, provided **"Use this client for an AI-powered agent"** (`is_agentic`) is checked at creation time. Unmarked clients are rejected by `*mcp.googleapis.com`.
- **HTTP headers:**
  - `Authorization: Bearer <access_token>`
  - `X-Goog-User-Project: kotools-500611` (project quota/billing attribution; confirm in the spike whether `*mcp.googleapis.com` requires it on an OAuth user token).
- **Personal `@gmail.com` (`home`) vs Workspace (`kd`, `sfl`):** Docs indicate personal accounts work through an External OAuth consent screen in Testing mode with the address in **Test users** (already true for `kotools-500611`). Testing-mode External refresh tokens still expire after **7 days** (existing item in `handover.md`). Personal accounts have no Admin Console, while Workspace domains (`kd`, `sfl`) may have Admin Console API controls — test both in the spike.

### Tool coverage vs `ko`'s Google commands

| `ko` group | Google MCP server | In scope (2027-02-01)? | What MCP covers | What stays REST-only (human `ko`) |
|---|---|---|---|---|
| `ko gmail` | `gmailmcp.googleapis.com` | Yes | `search_threads`, `get_thread`, `get_message`, `list_drafts`, `get_draft`, `create_draft` (incl. `htmlBody` + `attachments` with `inline: true` / `cid:attN`), `update_draft`, labels, filters; `/mcp/v1` also has `send_message`, `reply`, `forward` (elicitation-gated) | Markdown → HTML + 800px inline-image pipeline (unless MCP draft passes web-UI round trip), `gmail attach` raw download if absent on `v1self` |
| `ko cal` | `calendarmcp.googleapis.com` | Yes | `list_calendars`, `list_events`, `search_events`, `get_event`, `create_event`, `update_event`, `delete_event`, `respond_to_event`, `suggest_time` | Local `cal use` default calendar convenience |
| `ko drive` | `drivemcp.googleapis.com` | Yes | `search_files`, `list_recent_files`, `get_file_metadata`, `read_file_content`, `download_file_content`, `create_file`, `update_file`, `copy_file`, `trash_file`, permissions, revisions, shared drives | Recursive local folder mirroring (`drive pull` / `drive push`) |
| `ko gdocs` | `docsmcp.googleapis.com` | Yes | `read_doc`, `update_doc` | Multi-tab Markdown round-trip (`gdocs push`), `shade-table`, comments/replies |
| `ko gsheets` | `sheetsmcp.googleapis.com` | Yes | `get_spreadsheet`, `get_values`, `update_values`, `update_formulas`, `append_values`, `batch_clear_values`, `insert_dimension`, `copy_sheet_to_another_spreadsheet` | Learned title aliases, `pdf` export, `header`/`dup-tab`/`delete-tab` helpers |
| `ko contacts` | `people.googleapis.com/mcp/v1` | Yes | `get_user_profile`, `search_contacts`, `search_directory_people` | `--other` (Other contacts) and full `ls` pagination if absent in MCP |
| `ko nb` | None documented | Verify (consumer preview API, not Workspace) | — | Stays REST |
| `ko yt` | None | No (not Workspace) | — | Stays REST |

### What `ko` already has (and two small gaps)

- **`src/ko/mcp_client.py`** uses `pydantic-ai` 2.77's `MCPToolset` + `StreamableHttpTransport`. It already accepts arbitrary URLs and `-H 'Key: Value'` headers, supports protocol `2026-07-28` and `2025-11-25`, and prints raw HTTP status + body + `WWW-Authenticate` on failure.
- **`pydantic-ai` 2.77** already has `elicitation_handler` on `MCPToolset` (unused by `ko` today, relevant only if `ko ai` later connects to `/mcp/v1`).
- **Gap 1 (`ko mcp call --arg`):** `_mcp_args()` in `src/ko/cli_ai.py` passes every `--arg k=v` as a plain string. Fine for `search_threads` and `get_thread`, insufficient for tools needing arrays (`to: [...]`), ints, or booleans (use a short Python one-liner via `ko.mcp_client.call()` for those in the spike).
- **Gap 2 (OAuth token export / second client):** `ko google` has no `token` subcommand and no separate `is_agentic` client slot yet. Don't build them until the spike proves we want `ko` in the loop.

---

## The 1-hour spike (step by step)

Goal: answer the five open technical questions with live measurements on `gmailmcp.googleapis.com` before picking an architecture. No changes to `src/ko/` during the spike.

### Step 1 — Cloud Console + gcloud setup (~10 min, KO)

1. In Google Cloud Console for project `kotools-500611`, open **Google Auth Platform → Clients → Create client**:
   - Application type: **Desktop app**
   - Name: `ko-agent-mcp`
   - Check **"Use this client for an AI-powered agent"** (`is_agentic`).
   - Download the JSON to `~/.config/ko/google_client_agent.json` (mode `0600`). Do not touch `google_client.json`.
2. Enable the Gmail MCP service:
   ```bash
   gcloud services enable gmail.googleapis.com gmailmcp.googleapis.com --project=kotools-500611
   ```
3. Check the public unauthenticated discovery surface first (no token needed):
   ```bash
   ko mcp auth-info https://gmailmcp.googleapis.com/mcp/v1
   ```

### Step 2 — Mint one agentic token for `kd` and one for `home` (~5 min)

Keep spike tokens completely separate from `ko`'s real tokens by pointing `KO_STATE_DIR` and `KO_GOOGLE_CLIENT_FILE` at `/tmp/mcp-spike`:

```bash
mkdir -p /tmp/mcp-spike
KO_STATE_DIR=/tmp/mcp-spike \
KO_GOOGLE_CLIENT_FILE=~/.config/ko/google_client_agent.json \
  ko google auth kd

KO_STATE_DIR=/tmp/mcp-spike \
KO_GOOGLE_CLIENT_FILE=~/.config/ko/google_client_agent.json \
  ko google auth home
```

Pull the access token into a shell variable (refreshes if expired):

```bash
TOKEN=$(KO_STATE_DIR=/tmp/mcp-spike uv run python -c '
from ko import google_auth
print(google_auth.get_credentials(readonly=False, account="kd").token)
')
```

### Step 3 — Inspect `/mcp/v1` and `/mcp/v1self` (~10 min)

Run both endpoints with `ko mcp inspect` and record the exact tool lists and any differences:

```bash
ko mcp inspect https://gmailmcp.googleapis.com/mcp/v1 \
  -H "Authorization: Bearer $TOKEN" \
  -H "X-Goog-User-Project: kotools-500611"

ko mcp inspect https://gmailmcp.googleapis.com/mcp/v1self \
  -H "Authorization: Bearer $TOKEN" \
  -H "X-Goog-User-Project: kotools-500611"
```

Also check:
1. Drop `-H "X-Goog-User-Project: kotools-500611"` once — does it still succeed or return 403?
2. Repeat with the `home` (`@gmail.com`) token — does a personal Gmail account work identically, or fail?
3. Try `ko mcp inspect` with a token from the **non-agentic** `google_client.json` — verify Google actually rejects it (confirms `is_agentic` enforcement is live).
4. Dump schemas for the key tools:
   ```bash
   ko mcp inspect https://gmailmcp.googleapis.com/mcp/v1self \
     -H "Authorization: Bearer $TOKEN" -H "X-Goog-User-Project: kotools-500611" \
     --tool search_threads
   ko mcp inspect https://gmailmcp.googleapis.com/mcp/v1self \
     -H "Authorization: Bearer $TOKEN" -H "X-Goog-User-Project: kotools-500611" \
     --tool get_thread
   ko mcp inspect https://gmailmcp.googleapis.com/mcp/v1self \
     -H "Authorization: Bearer $TOKEN" -H "X-Goog-User-Project: kotools-500611" \
     --tool create_draft
   ```

### Step 4 — Side-by-side read benchmark: MCP vs `ko gmail` (~15 min)

Pick 2 real threads on `kd` (one short plain-text thread, one long HTML thread with an inline image and an attachment). Compare:

```bash
# MCP search
ko mcp call https://gmailmcp.googleapis.com/mcp/v1self search_threads \
  --arg query="in:inbox" \
  -H "Authorization: Bearer $TOKEN" -H "X-Goog-User-Project: kotools-500611"

# vs ko gmail search
ko gmail search -a kd "in:inbox" -n 5

# MCP get_thread (use a threadId from above)
ko mcp call https://gmailmcp.googleapis.com/mcp/v1self get_thread \
  --arg threadId="<THREAD_ID>" \
  -H "Authorization: Bearer $TOKEN" -H "X-Goog-User-Project: kotools-500611"

# vs ko gmail thread
ko gmail thread -a kd "<THREAD_ID>"
```

Record in a table:
- Latency (seconds)
- Payload size (bytes and rough tokens)
- Fidelity (does `get_thread` return raw HTML, clean plain text, or an LLM summary? Are quoted replies stripped? Are attachment IDs/filenames present?)
- Whether `/mcp/v1` works for read calls from `ko mcp call` (no elicitation handler) or fails unless using `/mcp/v1self`.

### Step 5 — Inline-image draft test + `gws` sanity check (~15 min)

1. **Draft round trip:** Call `create_draft` via a small scratch script (`ko.mcp_client.call`) with `htmlBody: '<p>Spike test</p><img src="cid:att0" style="max-width:800px" />'` and one small base64 PNG with `inline: true`. Open the draft in Gmail's web UI, send it to yourself, and check whether the image renders for the recipient (not a broken Gmail-only link). Delete the test draft afterward.
2. **`gws` check (5 min):** Check `https://github.com/googleworkspace/cli` README / latest release to confirm whether `gws` actually routes through `*mcp.googleapis.com` with `is_agentic`, or is still a Discovery REST wrapper.

---

## Architecture options — decision to make after the spike

| Option | How agents reach Workspace | What changes in `ko` | Trade-off |
|---|---|---|---|
| **A. Native MCP in agent hosts (recommended base)** | Claude Code, Antigravity, opencode connect directly to `*mcp.googleapis.com/mcp/v1` (built-in connectors or `mcp.json`) | None in Google modules. Update `AGENTS.md` + `ko prompt` so agents don't call `ko gmail`/`cal`/`drive`/`gdocs`/`gsheets`/`contacts`. Optional guard when `AI_AGENT` is set. | Cleanest split; agents get native form elicitation (`/mcp/v1`); zero duplicate wrappers in `ko`. Weak spot: switching between `home`/`kd`/`sfl` in `mcp.json`. |
| **B. `gws` CLI for bash agents** | Agents run `gws` over bash; KO runs `ko` | Same doc/guard changes as A | Only viable if Step 5 confirms `gws` is officially supported and satisfies 2027-02-01. Adds a second CLI and auth store. |
| **C. Dual backend inside `ko`** | Agents keep running `ko gmail` etc.; `ko` routes agent calls (`AI_AGENT` / non-TTY) to `*mcp.googleapis.com/mcp/v1self` using an `is_agentic` token | Heavy: MCP adapter + token pair across 6 modules (`gmail`, `cal`, `drive`, `gdocs`, `gsheets`, `contacts`) | Keeps `-a <tag>` and compact TSV/`--json` output. High maintenance, breaks the "no new gmail/cal features in ko" rule, loses `/mcp/v1` elicitation. |
| **D. Thin `ko` agent-auth helper (A + minimal glue)** | Same as A, plus `ko google auth --agent` / `ko mcp` or a tiny local token helper if hosts struggle with `home`/`kd`/`sfl` | Small: second client file + token refresh command (~50 lines); no Google module rewrites | Solves multi-account friction only if we actually hit it. |

### Questions for KO to decide after reading this (before we run the spike)

1. **Confirm Option A (with D only if multi-account hurts) as the target** — i.e., we are *not* planning to rewrite `ko`'s 6 Google modules onto MCP unless the spike shows a strong reason to.
2. **Confirm which accounts to test in the spike:** `kd` (Workspace) and `home` (`@gmail.com`)? Skip `sfl` for the spike?
3. **Confirm whether to keep `kotools-500611` on Standard Tier** (free, 5,000 req/day/product) and never link Scaled Tier billing to it.
4. **Clarify the hand-off boundary:** For tasks like Everx emails (agent drafts Markdown + charts, KO runs `ko gmail draft new` and reviews in Gmail), does the spike test of MCP `create_draft` + inline images let agents create drafts directly via MCP instead, or do we keep `ko gmail draft` as a human-only REST step?

---

## Sources checked (2026-12-03)

- Google Workspace MCP server reference: `https://developers.google.com/workspace/reference/mcp`
- Google Auth Platform agentic OAuth client doc: `https://support.google.com/cloud/answer/15549257#agentic-client`
- Google Workspace MCP + CLI + standardized usage tiers announcement (2026-11-24): `https://workspaceupdates.googleblog.com/2026/11/mcp-servers-cli-standardized-usage-tiers-now-available.html`
- Workspace AI Tools Addendum: `https://workspace.google.com/terms/ai-tools`
- Local code inspected: [google_auth.py](../src/ko/google_auth.py), [mcp_client.py](../src/ko/mcp_client.py), [cli_ai.py](../src/ko/cli_ai.py), [cli_google.py](../src/ko/cli_google.py), [google-mcp.md](google-mcp.md), [handover.md](handover.md)
