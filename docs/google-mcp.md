# Google Workspace: REST for KO, MCP for agents

From **1 February 2027**, Google requires AI agents to reach Workspace data through its own MCP servers, not the REST APIs. The REST APIs aren't deprecated. ko is the problem case because it has two callers: KO at a shell (fine), and agents over bash (in scope). This plan keeps REST where ko does work MCP can't, and moves agent reads to Google's MCP.

Checked 2026-11-26 against the [announcement](https://workspaceupdates.googleblog.com/2026/11/mcp-servers-cli-standardized-usage-tiers-now-available.html) (2026-11-24) and the [Workspace AI Tools Addendum](https://workspace.google.com/terms/ai-tools).

## The rule

- **Who it covers.** A "GWS Access Tool" is any agent, harness, software or tool that gets user data through a "GWS Access Point", and access points include APIs and command-line interfaces. One that "is or is driven by an AI Agent" must use a Google MCP server.
- **No dodging.** "You may not obfuscate or otherwise allow any GWS Access Tool to avoid classification." An agent calling `ko gmail` over bash is a tool driven by an agent.
- **How it's enforced.** Technically, from 1 Feb 2027. The only mechanism named is an OAuth client flag, "Use this client for an AI-powered agent" (`is_agentic`), and code that isn't an agent should use a separate client. Breaches can lose API access.
- **Data rules.**
  - Data derived from the APIs ("vector embeddings, memory indexes, user profiles…") may be kept for at most 30 days, and none of it after access is revoked.
  - User data only serves active, user-authorised tasks.
  - No scraping or systematic probing.
- **Quotas.**
  - The Standard tier is free.
  - The Scaled tier bills from 1 Apr 2027 for the Gmail, Calendar and Drive APIs and for MCP.
  - Projects that do nothing drop to Standard limits.
- **Servers.**
  - Gmail, Drive, Docs, Sheets, Slides, Calendar, Chat, Tasks and People, all Google-hosted at `https://<product>mcp.googleapis.com/mcp/v1` (People is `people.googleapis.com/mcp/v1`).
  - They use the same Cloud project, the same enabled APIs and the same scopes as REST.
  - Google says they return "synthesized summaries", not raw data.
- **Not covered.** YouTube isn't a Workspace API, so `ko yt` is out of scope.

## Where ko stands

| Caller | Today | After 1 Feb 2027 |
|---|---|---|
| KO at a shell: `gmail`, `cal`, `drive`, `gsheets`, `gdocs` | REST, one OAuth client (project `kotools-500611`) | Unchanged |
| Agents over bash calling those commands (Claude Code, Chota, everx) | Same client, same REST | In scope: move reads to MCP |
| `ko ai` | No Google tools | If it gains them, MCP only |
| jaldi's contacts sync (deterministic) | jaldi's own client | REST is fine |

**What MCP likely can't do, so it stays on REST, run by KO:**
- drafts built from Markdown with inline images (`X-Attachment-Id`, 800px cap);
- `drive pull`/`push` mirroring;
- Sheets writes with learned aliases;
- `gdocs` Markdown round trips.

**What agents mostly want, so it moves:**
- reading threads;
- searching mail;
- the agenda;
- reading a doc or sheet.

**Stored Google data:** ko keeps only sheet-title aliases and the account's own address, both small and not derived content. Recheck before building any memory or index over Google data, because of the 30-day rule.

## Plan

Detailed research findings, exact tool coverage, and the step-by-step spike runbook: [google-mcp-spike.md](google-mcp-spike.md).

1. **Read before building** (no code).
   - The [MCP tool reference](https://developers.google.com/workspace/reference/mcp): which tools each server has, and whether Gmail can create a draft with attachments.
   - The [agentic OAuth client doc](https://support.google.com/cloud/answer/15549257#agentic-client).
   - Whether personal Gmail accounts are covered. Every source talks about Workspace.
2. **Prototype one server** (an hour).
   - Create a second OAuth client in `kotools-500611`, flagged `is_agentic`.
   - Enable the Gmail MCP service.
   - Get a token for `kd` and point `ko mcp inspect` / `call` at `https://gmailmcp.googleapis.com/mcp/v1` with a bearer header (`mcp_client.py` already takes `url` + `headers`).
   - Record what `search` and `read thread` return next to `ko gmail` output: size, fidelity, cost.
3. **Decide per command** from what the prototype shows. Each one either:
   - stays human-only on REST;
   - has agent access through MCP;
   - becomes a hand-off, where the agent writes the Markdown and images and KO runs `ko gmail draft` (needs a ruling: does KO running the command count as agent-driven?).
4. **Before 1 Feb 2027.**
   - Point agent docs (AGENTS.md, `ko prompt`, skills) at Google's MCP servers for Workspace reads, so agents stop calling `ko gmail`, `cal` and `drive` for data.
   - Agents can connect through their own Google connectors, or through the agent client from step 2.
   - Keep the REST client for KO's own use.
5. **If `ko ai` needs Google data:** add the MCP servers through pydantic-ai's MCP client with the agent client's token, not new FunctionToolsets over REST.

## Open questions

- How enforcement works beyond the client flag, and whether it can see an agent behind a human's client.
- Whether personal (gmail.com) accounts are covered.
- Whether the Gmail MCP server can build a multipart draft with inline images. If it can't, drafting stays a KO-run step.
- The setup guide still says "Developer Preview" while the announcement says GA, and the `gws` CLI README says "not an officially supported Google product".
