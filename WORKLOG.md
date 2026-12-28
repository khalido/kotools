# WORKLOG — ko

Newest first. Big picture only — git commits have the detail; candidate ideas and decisions live in `docs/ideas.md`.

## 2026-12-28 — `ko wa`: tagging people

Asked for after another project's agent had to call `wacli send --mention` directly, round ko's send gate and confirm. `ko wa who` asks WhatsApp for the group's people (`wacli groups info`, live only, 1.4 to 2.6 s); names come from saved contacts, since `DisplayName` is empty. In nine groups every member had a phone number; in the small ones everyone had a name, in one of 262 only 152 did. A tag is `@<id>` in the text plus `--mention <jid>`, with the JID as the group lists it (a LID in all nine), which is how tags made on the phone are stored.

**Never a guess, never silent plain text.** The whole saved name wins, longest first ("@Al Khan" over "@Al"). One word is enough when only one person has it, unless a different capitalised word follows: "@Al Jones" must not tag Al Shah. The same goes for someone saved by one word: "@Cy Jones" must not tag Cy. That also stops "@Cy Please…"; a comma after the name gets through. Every @ outside a link or email address counts as a tag, whatever is around it ("👋@Cy", "_@Cy_"), except before a price, a time or a short number. `wacli send file` has no `--mention`, so a tag in a caption is an error. The archive doesn't record tags on messages sent through wacli (`mentioned_jids` is empty), so it can't prove one worked: look on the phone.

## 2026-12-28 — `ko wa` check-up

Checked against wacli 0.31 (built on 0.28) and the local archive. Of the last 20,000 messages, 496 printed as blank lines: 458 that wacli has no content for, 38 removed reactions. Undelivered messages (`placeholderMessage`) were dropped as protocol noise. A reaction's target is only in wacli's `DisplayText`, so it is read from there into `reply_to`.

**Search missed recent messages.** `wacli messages search` orders by relevance (bm25), so `--limit 20` returned the 20 best matches and ko sorted those by date: of the 20 newest matches for "thanks" it showed one, for "ok" none. ko now asks for every match and cuts after sorting (0.08 s for 720 matches).

**Expired files can't be recovered.** All 23 failed downloads were files past WhatsApp's retention, 22 of them voice notes. Files up to 13 days old downloaded; the voice notes tried at 20 and 28 days and the image at 45 were gone, an image at 28 wasn't. wacli's new `--retry-on-phone` failed on all seven files tried: six with "invalid media hmac", one no longer on the phone. The phone re-uploads under a key the message doesn't carry (openclaw/wacli#462, closed but still reported on 2026-12-26). It was built, tried and removed; the way out is downloading files before they expire.

## 2026-12-27 — `ko gsheets get` reads several ranges

Of 215 logged `get` calls since mid-November, 154 came in bursts reading different parts of one sheet within a minute. `get` now takes any number of ranges or tabs and sends one `batch_get`; a single range goes the same way and prints as before. Several ranges print under `==> range <==` lines, as `head` does with several files, and `--json` is a list of `{range, rows}` (a list, not an object, so a range asked twice isn't lost). One bad range fails the whole call, and Google's error names it.

## 2026-12-26 — `ko gsheets info` shows each tab's shape

`gsheets.get_meta` had no caller here, while four scripts in another repo call their own copy and agents kept writing raw `spreadsheets.get` calls for the same facts. It is now `get_info(details=True)`: one call, counts rather than ranges. The colour-rule count is there because `addConditionalFormatRule` alone piles up duplicates; with the count, one `ko gsheets batch --yes` deletes the old rules (index 0, that many times) and adds the new ones. `--json` adds `details` and leaves `tabs` a list of names. Checked live on 14 sheets (0.7 to 1.7 s).

## 2026-12-25 — X author names kept for 30 days

- **Why:** lists, searches and timelines asked X to send the authors along, and paid $0.010 for each one on every read. KO asked whether a cache would save money, and whether the SDK has one. It doesn't.
- **Measured** on X's balance: 10 posts cost $0.05; the same 10 posts with their authors, minutes later, cost $0.10 more. So ko no longer asks for authors with the posts, and looks up only names it doesn't have.
- **`ko x ai`, first read with an empty cache:** $0.22 for 20 posts (11 authors, 6 looked up, the rest named in the posts). A repeat the same day is free at X either way, so the saving from the next day on is expected, not yet seen.
- **30 days from when X gave the name,** not from last use, or someone read daily would never be checked again after changing handle. A name found in a post is dated by the post. Retweets name nobody, since their text can be years old. All 11 names found in posts matched X's own lookup.
- **Saves take a file lock, re-read the file and keep the newer name.** `/ko-review` found that `ko ai` reading several links at once (tool calls run in threads) could crash a paid read or lose names: `write_atomic`'s temp file was named by process only, and now carries the thread too. Gemini Neon then found that a thread lock doesn't cover two ko processes: four saving at once kept 48 of 160 names.
- **A failed name lookup fails the read.** Showing `@i` instead would hide it, and a retry the same day is free.
- **Posts aren't kept beyond `ko fetch`'s usual hour:** of 27 posts read by link since mid-November, 2 were read on more than one day. Like counts would go stale, and deleted posts would stay.
- **Short pages, left as is (KO):** X can send 18 of 20 posts asked for, and `_collect` then buys a whole second page (15 posts, $0.075) to show the last two. Stopping at the first page would save that but show fewer posts than asked.

## 2026-12-25 — X authors: free when X says so, else looked up

- **Why:** `ko x post` printed the handle in the link as the author, and X opens `x.com/<anyone>/status/<id>` whoever wrote the post. KO asked whether the author could come from the URL X returns, to save the lookup.
- **X's response has no link to the post itself**, except when the post has its own photo or video: X then adds `x.com/<author>/status/<this id>/photo/1`. Only X can write that, because a post's id doesn't exist until it's posted. It matched the looked-up author on both posts that had one (of 10 read). @mentions carry ids too. Everyone else is looked up.
- **Only on posts under 30 days old:** the handle is from when the post was made. A 2019 post still links `LovesNandos` where the account is now `lovesnandos`, so after a rename the old handle could be someone else's.
- **A quoted post's link isn't used:** whoever quotes it can paste any handle.
- **The price is about right:** X's `/2/usage/credits` balance fell $0.05 for six user lookups (list price $0.06; repeat reads the same day are free). The API spec's `username` expansion returns nothing.
- **Paid flag** (`ko fetch`): the outermost `isAccessibleForFree` wins. Wired marks an article free with a paid part inside; MIT Technology Review marks only the part. Checked on 20 saved pages from 9 publishers. Each script on a page is judged by itself, so a site's own free flag can't hide an article with a paid part.
- **Tests** use a fake X client that returns only the fields asked for. 15 deliberate breakages of the code were all caught.
- **Not done:** microdata paid flags; X's charge inside `ko ai`'s $1 budget, which counts model calls only.

## 2026-12-25 — Substack: paid previews and comments

- **Why:** a paid Substack post came back as its preview (322 of 4,619 words) with no warning, so an agent could sum up the preview as the article. Free posts were already complete, custom domains included.
- **The signal is schema.org's `isAccessibleForFree: false`**, not a Substack rule, so other publishers that set it warn too. Metered sites set it and still send the text, hence "may be only the preview".
- **Comments** go by Substack's own section id, so custom domains and Wayback copies are covered.

## 2026-12-22 — Reading one X post

- **Why:** `ko fetch` on a post link returned X's "enable JavaScript" page. It now goes to the X API, so agents need no new command.
- **It brings the quoted or replied-to post** (one level), because a quote-post often makes no sense without it. Each is billed.
- **Cost:** see 2026-12-25, which replaced the first version (names from links, unchecked).
- **Gemini review** found `ko fetch` passing only the id to `get`, which paid for the author; the test stubbed `get` and ignored its argument.
- **`/ko-review`** then found the faked-author case, a missing key coming back as code `error` (and stopping a whole `ko ai` run), deleted parents dropped silently, and only X's old field names being read. All fixed. A missing X key is now a note to the agent, not an abort: `fetch_url` works without it for every other link.
- **Not done:** long-form X Articles aren't expanded.

## 2026-12-17 — A push check for private names

- **Why:** keeps private names out of a public repo. Agents that write here also read KO's mail and calendar (`ko brief`).
- **A pre-push hook over a list kept outside the repo.** It reads every new commit, not the final diff, because text a later commit removes is still published. It checks added lines, file names, authors, branch and tag names, commit and tag messages, and stops the push when the list is missing or empty.
- **Whole words only:** matching inside words flagged 38 ordinary lines. So `AliceNotes` passes: add a known handle as its own entry.
- **A binary file stops the push** until KO adds it to `BINARY_OK`, because nothing can read it for names.
- **Limits:** lock files are skipped. It only knows the words on the list, and only runs where it's installed. GitHub web edits, issues, release notes and PyPI uploads don't go through it.

## 2026-12-16 — Paper tools: arXiv queue, OpenAlex key and search, short pages

- **arXiv:** 72 of 170 runs that morning got a 429 with three agent sessions going; each process paced only itself. Now one lock file holds the time of the next allowed request, written before each request so a killed process can't lose it. One 80 s deadline covers the wait and the retries, because agents' shells are often killed at 120 s. Ten at once: all answered, in 49 s. The arxiv library has no timeout option, so ko sets one on its private `_session` (a test covers it). A query is always one request, up to 1,000 results (500 took 1.3 s, 1,000 took 11 s): later pages would run outside the queue and its deadline.
- **OpenAlex:** keyless is now $0.10 a day per network (about 100 searches), $1 with a free key. A search costs the same for 1 result or 100.
- **Search was wrong, not just limited:** `search=` matches full text and the type list left out conference papers, so "attention is all you need" gave 2.8M hits without the paper. `search.title_abstract_keywords` with `is_traditional:true` (what openalex.org does) puts it first of 15,638.
- **`--semantic` is a flag, not the default:** ANDed keywords gave junk for "do planning rules that limit building make homes less affordable", and OpenAlex's `search.semantic` gave on-topic papers for the same $0.001. But it returns 50 at most, can't sort, and allows one request a second, so exact terms and big sweeps stay on keywords. Eight at once took 15 s, waiting at random intervals.
- **Retracted papers are marked, not hidden, in `get`, `cites` and `refs`:** the hydroxychloroquine COVID paper (5,555 citations) has no "retracted" in its title. No reference checker: agents can do that with `papers get`.
- **Short pages warn, they don't fail:** a paper's landing page was 1,300 characters, but a real article can be as short. No automatic PDF download: the caller picks.

## 2026-12-13 — `ko drive`: find, one level, mv, parallel

- **Why:** a persona test (a fresh agent with only `--help`, on KO's kd Drive) couldn't start from "show me my work folder": `ls` needed a URL, listed no folders, and `root` was undocumented. No way to move a file. Everything slow.
- **Slow because serial:** one Drive list call per folder, ~0.47 s each from Sydney, one after another. Folders now list a level at a time on 8 threads, downloads 8 at a time; googleapiclient's http isn't thread-safe, so each worker thread builds its own client. 41 files / 17 folders: `ls` 8 → 2.6 s, pull 63 → 11 s, re-pull 8 → 2.7 s.
- **`mv`** uses `files.update` add/removeParents: same id, links keep working. It confirms like `push` (`-y` without a TTY), because a moved file takes on the target folder's sharing. Tested live in `kotools-scratch`.
- **`find`** is Drive's `name contains`, which matches word starts ("inv" finds "Invoices", not "Reinvest"); the help says so. A file shared with KO but in none of his folders shows "shared with you".
- **Not done:** `--include` filters and a Drive-wide search by content; no need yet.
- **Round 2, from sfl-mes's daily use:** one-file `push` (they made a temp dir per file, because pushing the pulled mirror would re-create files the lab had deleted), `info` (they imported `ko.google_auth` to see owners and access), `mkdir`, `gsheets new --folder`. A same-name file in the target folder is replaced in place (same id, so links held by the lab keep working); Google-native files are refused, as in `push`.
- **Sheets formatting:** ten sfl-mes scripts used the raw API, mostly repeatCell, setDataValidation and column widths. Two layers: `gsheets style` is the house style with two flags; `gsheets batch` passes `batchUpdate` requests through untouched, so an agent uses the API reference it already knows, and ko only adds sign-in, tab names for `sheetId`, and a `--yes` gate on delete* requests. No wrapper per request type: the API is the contract.
- **`gsheets changes`** (KO: "what's changed recently, who changed it?"): Drive revisions give who and when; each revision exports per tab as CSV (`/spreadsheets/export?…&revision=N&gid=G`), so cells are compared without a new dependency (openpyxl isn't installed). Rapid exports get 429s: backoff, and a cap of 60 exports a run, noted when hit. Drive merges quick edits into one revision, so an edit is a save. Formatting-only saves show "no values changed". The Drive Activity API would add renames and sharing changes but needs a new scope on every account; not worth it yet.
- **Comments built** the same day (KO: the lab edits a row, we leave feedback or a test result on it; assigning flags it). Sheets API `insertComment` / `addCommentReply`, read with `commentsViewMode=INCLUDED` and mapped to cells through `commentAnchors`; the installed discovery doc already had them. `--assign` is the API's assignee. Tested 12-14 with KO's Gmail: `+email` in the text is a real mention (Drive stores it in `mentionedEmailAddresses`), and both a mention and an assign arrive as one batched "For you" email ~5 min later. Only people who can open the sheet get it: a mention before sharing sent nothing.
- **Diffs:** Google doesn't diff revisions; ko compares CSV snapshots. Rows are matched with stdlib `difflib` first, so an inserted row is one change, not every cell below it. No diff library needed.
- **Sheets API release notes (2026-12-13):** comments in the Sheets API (GA 2026-09) are reachable through `batch` already (InsertCommentRequest); reading them with cell anchors (`commentsViewMode`) would make a good `gsheets comments`. Native tables (`addTable`, 2025) are an alternative house style. The Sheets MCP server went GA 2026-11-24: see `docs/google-mcp.md`.
- **Checks:** a second persona test did all 8 jobs from `--help` alone; it added `--dropdown`, local edits in `pull`'s summary, and the item's own name at the end of `info`'s path. Gemini found 8 bugs, all fixed: a mistyped push path exited 0; a failed download left `*.ko-tmp` files that the next push uploaded; `new --folder` could strand a sheet in My Drive (now created in the folder in one call); no-TTY refusals ignored `--json`; `mv` planned twice; `mv … root` never said "already there"; 401/429/5xx read as "can't see"; sign-in raced across worker threads (now loaded once first). Then /ko-review + /code-review (12-14), all fixed: names that differ only by case (`Report.pdf`/`report.pdf`, one file on a Mac) go on pull's duplicate list instead of overwriting each other; Ctrl-C during pull drops the download queue; `changes` never diffs against a revision Google won't export (it would blame the next editor for every row) and export failures are clean errors; replacing a file by id refuses a different extension; Slides/Forms/`open?id=` links work; a `mv` failing part-way names what moved; the same edit on both sides (e.g. after a one-file push) is adopted, not a conflict. Open: a shared drive's root shows as "Drive" in `find`.
- **Into a shared drive:** sfl-mes moved a Google Sheet (owned by sfl, in another account's My Drive folder) into a shared-drive folder with one `files.update` addParents/removeParents + supportsAllDrives, the call `drive mv` makes; id and link kept. Folders and files owned by another account are untested.
- **Sharing (`drive share`) deferred** (KO, 2026-12-13): the browser does it; build when asked.
- `ko.google_auth.service(api, readonly=, account=)` is imported by three committed sfl-mes scripts: keep it stable or note a change in the CHANGELOG.

## 2026-12-10 — Startup: lazy Google and liteparse; no extras

- **Why:** chota calls `ko` up to 20 times an hour on a Pi; its session asked for lazy imports, then optional extras.
- **Leaks found:** every command, `ko --help` included, loaded `googleapiclient` and `google.auth` (`main()` imports `google_auth` for `AuthError`, which imported `HttpError` and `TransportError` at the top); every `ko fetch` loaded liteparse's native extension (`fetch` imports `ko.doc`). Both now load on first use; `test_commands_load_no_heavy_sdk_until_used` fails on the old code.
- **Measured** (hyperfine, 30 runs, this Mac): `ko hn --help` 333 → 205 ms; `import ko.fetch` 237 → 186 ms; `ko --version` ~130 ms either way. `ko hn item 1` is 0.31 s of CPU in 0.78 s of wall time (the rest is HN's API), 64 MB peak.
- **The real cost is `exa_py`:** the import statement alone is ~230 ms (median of 20 fresh processes; `httpx`, `requests` and `pydantic`, which a search uses, are 68 ms of it), on every `ko exa`, `ko news`, `ko flight` and search. exa-py 2.30 imports `openai`, Websets, Research and its agent client at the top of `exa_py/api.py`, and `Exa()` builds every sub-client. Kept: it's the SDK ko builds on; filed upstream as exa-labs/exa-py#306. Measure an import with `time.perf_counter()` around the import statement: hyperfine's wall time adds Python's exit, which tears down every loaded module (~130 ms for exa_py), and this Mac's runs vary ±100 ms.
- **Extras: not done.** Install size fits the Pi (479 MB), and with lazy imports a command that doesn't use a library doesn't pay for it. `[commands] enabled` already narrows what a box shows. Revisit if a box can't hold the install.

## 2026-12-10 — `ko fetch`: archive.today's captcha page was returned as the article

- **Found** in a pre-release check of 14 URLs (with and without the browser rung, as the Pi will run): the Economist and NYT links came back as 88 tokens of archive.today's block page, cached as success.
- **archive.today captchas every automated client, home connections included** (Aussie Broadband here): 200, `server: nginx`, `<title>` = the host, a `g-recaptcha` div, the same for every URL. It fires before any capture lookup, so "blocked" and "never captured" look alike. Its Memento TimeMap on the `.today` host has no captcha: HEAD `archive.today/timemap/<url>` is 404 for never captured, 200 otherwise, in about 1 s. So: timemap first, then `g-recaptcha` = blocked, then `_walled` on the text.
- **Wayback:** `id_` replays the original headers as `x-archive-orig-*`, so a captured Cloudflare challenge shows `x-archive-orig-cf-mitigated`; refused, and `_walled` runs on Wayback text too. The `id_` download gets 20 s (a 217 KB capture took 11.8 s). CDX returned 503 on 7 of 8 calls, so the availability API stays.
- **Not done:** wall headers on the live path. Every wall seen (DataDome, Cloudflare `cf-mitigated`) was a 401/403, which already goes to the rescue; `x-datadome` also rides normal 200s, so it isn't a block signal alone.

## 2026-12-09 — `ko wa`: WhatsApp via wacli

- **Why:** agents in project repos need the project's WhatsApp group and people: read what someone sent, fetch the file, hear a voice note, and a channel to message KO.
- **wacli, not the Mac app's DB, not neonize.** The Mac app's `ChatStorage.sqlite` sits behind Full Disk Access, which is per app and would open all of Group Containers to the terminal. neonize (Python over whatsmeow) stores only the session, `connect()` never returns, one maintainer. wacli (Go, MIT, whatsmeow) already syncs to SQLite with FTS5, resolves names and @lid senders, and has a JSON contract. ko shells out to `wacli --json`, reads with `--read-only`.
- **CLI, not wacli.db.** A wacli read takes 65 ms, and wacli says its schema can change between releases. Revisit only for a cross-chat digest.
- **wacli never syncs on its own.** Reads answer from the archive (`scope: local_archive`). ko syncs first when wacli's `last_sync_at` is over 15 min old (~8 s with `--idle-exit 2s`), never while a `sync --follow` holds the lock; a failed sync reads the archive with a note. No ko state: wacli's timestamp is the one source.
- **Send:** a bare `wacli send` acks the offline backlog without storing it (wacli #580, open), so ko syncs first unless a follow process runs. `send` is gated like gmail (`[whatsapp] allow_send`, confirm). `me` (KO's own chat) has no gate: it can only reach KO. Notes to self don't notify on the phone.
- **Names:** wacli's `--chat` wants an exact name; ko matches part of the name and passes the JID, listing matches rather than guessing. A local `04…` number is +61.
- **Transcription:** pydantic-ai's Chat Completions maps audio to `input_audio` (WAV/MP3 only), which the gateway rejects for Gemini. `GatewayChatModel` now sends audio as a `file` part: OGG voice notes work, `ko llm -f x.oga` too. Gemini 3.8 Flash, one prompt (transcribe; Urdu → English; light cleanup): ~10 s, ~$0.005 a note, cached as `<file>.txt`. MAI/Scribe need the gateway's AI-SDK transcription endpoint.

## 2026-12-09 — `[commands] only`: a box gets just some commands

- **Why:** the family kiosk Pi runs chota-bot, whose agent calls a few read-only commands (`hn`, `hf`, `fetch`, `sum`…). Listing Gmail, Drive or TickTick there only confuses it. Focus, not security: the Pi has no Google token, and chota's wrapper has its own allowlist.
- **Owner:** `config.command_enabled(name)` (with `commands_only()`), read by the CLI, `ko ai`'s toolsets and `ko doctor`; the MCP sketch states the same rule.
- **Prune after registration:** ~60 commands self-register across four `cli_*` modules. Gating each call site would spread the rule; one filter over the root registry at the top of `main()` (before `_route`, which reads it) keeps it in one place. The modules still import, which is cheap: their SDKs load lazily.
- **Aliases** follow their command by identity (same callback or sub-app), so there's no alias table. Listing an alias instead of its command is an error, because `command_enabled` sees only listed names and `ko ai`/doctor would disagree with the CLI. `movie` is its own function, so `tv` doesn't bring it.
- **Always on: `doctor` and `logs` only.** They're how a box explains its setup and its failures. Not `models`, `usage` or `billing`: they'd be more for the agent to see, and they aren't needed for that.
- **Unknown name = error on every run**, naming the valid commands, not a silent skip. `only = []` leaves doctor and logs.

## 2026-11-18 — Gmail inline images: 800px cap, Markdown `draft show`

- **Why:** the Everx release email carried six 1,400–2,500px images at full width. Then the sent copy turned out to hold no images at all: KO edited the text in Gmail's editor, and the Sent message (18.9 KB) linked each image to a mail.google.com `view=fimg` URL that only KO's login opens. So recipients most likely saw broken images. The ko-built draft had all six as `cid:` parts. The editor is the likely cause; not proven.
- **Cap:** an image wider than 800px gets `width="800"` and `max-width:100%;height:auto`, close to Gmail's "Best fit". There's no flag: KO never wants a giant inline image. An `<img>` that sizes itself is left alone. The bytes stay full size (sharp on retina); downscaling them is possible later if mail weight matters.
- **`draft show` as Markdown:** html-to-markdown, the library thinker picked after converting a year of mail (261k emails; thinker CHANGELOG, 19 Oct). `max_depth=1000`, and lost text raises. Tried on the sent email first: trafilatura dropped every heading and image; markdownify and html-to-markdown matched. `--json` keeps `body` as plain text and adds `markdown`.
- **The workflow it supports:** write the `.md` with local images, rebuild with `draft update --md` (same draft id), look in Gmail without editing, then send. `show` warns about Gmail-only image links, so an editor-broken draft is caught before it goes.

## 2026-11-17 — One agent: `ko ai` absorbs research, repo and tv

**Why.** Anthropic's "when to fold subagents into your main agent loop" (2026-10-22): one loop that loads detail on demand usually beats specialists, on quality and usually cost. Keep separate agents only for measured context bloat, parallel throwaway work, or tool confusion. None fit: the three specialists were `ko ai` with a different prompt, model default and fewer toolsets. KO: the tools are distinct enough not to be confused, so all 29 stay visible; overlap gets fixed in descriptions if it shows up.

**How.** pydantic-ai 2.67's deferred capabilities: `research`, `code` (scope rules plus the refs/CLAUDE.md map, read at load time) and `watch` (AU streaming, `[agents] tv_tastes`, don't re-pitch) are `Capability(defer_loading=True)` in `agents/ai.py`. The model sees a static one-line catalog and calls `load_capability`; the instructions arrive in the next request's system prompt and survive `-r` resume (pinned by a FunctionModel test). `agent research|repo|tv` are hidden aliases for `ko ai`; repo and tv memory appended to ai's `memory.md` (backup `memory.md.bak-2026-11-17`; the old dirs are left).

**Trial, 11 live runs** (traces read by a fresh subagent):

| Question | Old specialist | `ko ai` |
|---|---|---|
| research, smart | best answer, **$12.58** (6.2M input tokens, 19 requests, no cap) | same papers, $1.84 / $3.72; picked a benchmark as one of the three |
| research, basic | — | before the method fix: popular picks, no citation walk; after: walked citations, found the Mem0/Zep replication dispute, $0.08 |
| code (refs/llm plugins) | correct, $0.04 | correct, file:line spot-checked, $0.05 ×2 |
| watch | most complete, $0.01 | good, $0.01–0.02; checked memory, didn't re-pitch |

Every `ko ai` run called `load_capability` first with the right id; no invented tools or params. Research cost is context growth: whole papers (arxiv_fetch up to 239k chars, exa_get 293k) re-sent on every later request.

**Fixed on the way:**
- Terminal `ko ai` stopped at the model's first narration ("let me look that up"): `run_stream` treats the first text as the final output and skips later tool calls. `_stream` now uses `run_sync` with an event handler: runs to completion, streams every text part. Checked live, one-shot and two REPL turns.
- Piped `ko ai` printed only the last response, so an answer written alongside a tool call was lost (the watch picks, before "Logged the picks"). It prints every text part now.
- A 3M input-token cap next to the 30-request cap, as a backstop when a model has no known price.
- Research method: full text for the 1-3 seeds only, at most two a request, abstracts for the rest. Base prompt: say "saved" only after the save returned (a basic run claimed a note it never wrote).

Tradeoff on record: piped output now carries the model's narration lines too ("Let me check."). Better than losing an answer; if it's noise in agent traces, keep text-only parts only when they're final.

**Guardrails, after the $12.58 (KO: "shocking").** Two, both measured on the same research question:
- **Big tool results spill to disk.** pydantic-ai-harness `ToolOutputLimits` (now a runtime dependency, it was dev-only): a result over 20k chars is saved under `~/.cache/ko/tool-output/` (kept 7 days) and the model gets a preview plus a handle for `read_tool_result`. Lossless; falls back to truncating at 20k if the write fails. Session logs keep the preview, not the full text.
- **A dollar budget per run, $1 by default** (`--budget`, `[agents] budget`; per turn in the REPL). The wrap-up guard now projects every limit as "requests left": the request cap exactly, the token cap and the budget from 1.5x the last request (each re-sends the context plus new results). It warns about three requests out and strips every tool when under 1.5 are left, so the run always ends in an answer. The strip happens on the request itself: `prepare_tools` can't drop `load_capability`, which pydantic-ai adds after it, and the review caught a run that raised by loading a capability on its last request. One stderr line says which limit fired (`[note] wrapping up: $0.62 of the $1 budget spent`), so a too-tight budget is visible, not silent. Priced by `llm.tally`, the side-effect-free half of `run_cost` (one pricing function). A model with no known price prints a one-time note and runs on the request and token caps.
- Not used: pydantic-ai's `cost_limit` and the harness's `SpendLimits` read `usage.cost`, which the Vercel gateway leaves empty, and both raise instead of winding down.

| Same question, smart | Cost | Requests | Notes |
|---|---|---|---|
| old `agent research` | $12.58 | 19 | 6.2M input tokens, no cap |
| `ko ai -m smart`, no guardrails | $1.84 / $3.72 | 9 / 13 | whole papers re-sent |
| `ko ai -m smart`, guardrails | **$0.71** | 9 | 4 results spilled, 6 read-backs, wind-down fired once; same seed papers |
| `ko ai` basic, guardrails | $0.06 | 9 | |

**Left** (docs/ideas.md "One agent: follow-ups"): tool overlap, prompt caching (traces show `cache_read_tokens: 0`).

## 2026-11-16 — Overnight cleanup

**Google `except` blocks.** `_GoogleTyper` runs every Google command and callback inside `_google_errors`, which turns `AuthError`, any `GoogleError` (Sheets/Docs/Drive/Cal/Gmail errors all subclass it), `HttpError` and network errors into the same `_die` line, honouring the command's own `--json`. 22 per-command `try` blocks caught only those and printed the same thing, so they're gone, along with `_resolve_sid` (a wrapper whose only job was that catch). Five mixed blocks keep their `except ValueError` (bad cell data, bad JSON, bad dates aren't Google errors). Kept: `_guard_comment_orphans` (swallows a DriveError on purpose), `_confirm_overwrite` (a 400 means "not a Doc"), `cal cals` (skips one account, carries on). Every touched command checked before and after by `tests/test_cli_google_errors.py`: same exit code, same stderr line, same `--json` object, for a domain error, an HttpError and an AuthError.

**`fetch._text_title` keeps its regex.** `frontmatter.split(..., warn=False)` is strict on purpose (for files KO writes): it drops the whole block on an unquoted colon (`title: Phase 2: costs`), an unquoted `" #"` (`title: C# tips #1`) or any nested key (Hugo's `params:`), so all three lost a title the regex finds. Fetched pages are other people's markdown, so loose wins here; the one case `split` gets right and the regex doesn't is a folded `title: >` block, rare in the wild. A split-then-regex fallback would add code, not remove it.

**`hn.top_comment` walks Firebase.** It pulled Algolia's whole comment tree (1,134 comments on the Opus 5.5 launch thread) for one comment and one reply. Now: Firebase story → first live kid → its first live kid, three small calls in HN's rank order, skipping deleted and dead comments. If Firebase fails, Algolia's tree in oldest-first order with the same stderr note as before. Measured with the machine under load (load average ~50), interleaved old/new, same story ids: per call, median of 5, the 1,134-comment thread 1.97 → 1.29 s, 394 and 520 comments 1.49 → 1.27 and 1.49 → 1.30 s. `models.info` end to end, median of 6 (catalog warmed): opus 2.71 → 1.97 s, gemini 1.81 → 1.76 s (smaller threads), deepseek 0.83 → 0.85 s (no threads, so no HN comment calls: noise). Output identical to the old path in every run. `uv run ko models info opus` wall clock (process start, catalog fetch, endpoints included): 4.3 / 2.8 / 3.1 s before, 2.7 / 2.8 / 2.9 / 2.7 s after, so roughly 3.0 → 2.75 s. The floor now is three sequential ~0.4 s round trips; folding the reply into one Algolia `items/<comment>` call would save one more, at the cost of mixing sources.

## 2026-11-16 — Telemetry: fail loud, hook in `models.resolve()` (issue #2)

Most of issue #2 shipped in 6e57222; this closes the gaps against the brief. The hook moved from the CLI startup callback to `models.resolve()`, which every LLM call passes through (`llm.run`, `agents._shared.run`, sessions summarize, `mcp overview`, OCR, and the free-Gemini `Model` pass-through). Two reasons: an enabled-but-keyless setup now raises `MissingKeyError` (house rule), and raising at startup would have broken `ko hn` and `ko doctor`; and non-LLM commands no longer import the OTel SDK when telemetry is on. pydantic-ai reads `Agent._instrument_default` per run (`_resolve_instrumentation_settings`, pydantic-ai 2.67 in .venv), so module-level agents built before the hook still get traced. `include_binary_content=False` always: PostHog caps an export at 4 MB and OCR pages and yt videos would blow it. Export timeout 5 s (default 10): measured against a closed local port, a `TestModel` run exits ~5 s late with OTel's retry warnings on stderr; against a local HTTP sink it sends one protobuf POST to `/i/v0/ai/otel` with the Bearer header. `ko doc --describe` calls Gemini inside the docling worker, not through pydantic-ai, so it stays untraced.

Checked: the installed OTLP exporter uses an explicit `endpoint=` verbatim (no `/v1/traces`); PostHog's OTel page (2026-11-16) gives `https://us.i.posthog.com/i/v0/ai/otel`, `Authorization: Bearer <project token>`, protobuf or JSON. Deps stay `opentelemetry-sdk` + `opentelemetry-exporter-otlp-proto-http` (1.45.2, ranges): PostHog's pydantic-ai guide uses `posthog[otel]`'s span processor, and pydantic-ai's `logfire` extra adds the Logfire SDK on top of the same OTel packages; both are extra deps for what plain OTLP already does (not measured). `pydantic_ai` itself imports the OTel API, so the off-path test checks only that the SDK and exporter stay unloaded. Tests run a real `TestModel` agent into an in-memory exporter: `gen_ai.*` spans with token usage, a prompt sentinel absent by default and present with `include_content`.

Not verified: real ingestion into PostHog (no key), and whether pydantic-ai's span names pass PostHog's prefix filter (its docs disagree on `pydantic_ai.*`; the model spans carry `gen_ai.*` attributes, which the filter keeps).

## 2026-11-13 — `ko flight` (OAG)

Asked for by KO via jaldi, which will call `ko flight --json` for a flight card. Source: OAG Flight Info, free tier (1,000 calls a month, 10 results a call). Checked live: the free tier includes `Content=Status` (gate, terminal, estimated and actual gate times with offsets, state). OAG gives codes only, so airport name, city and zone come from `airportsdata` (offline, weekly releases) and the airline name from OAG Master Data (free tier `Limit=1`), cached for good. One call per lookup: the window is the day before to the day after, which covers late flights, zones ahead of KO's and a second leg; with no date the card picks the flight not yet arrived (30 min grace), as a search card does. Scheduled times arrive as separate local and UTC date/time, so the offset is their difference. Disk cache: 5 min when the window touches today, 6 h otherwise. Fallback deferred (KO). Candidates checked: AeroDataBox (RapidAPI free, ~200 lookups, every card field, attribution) first, FlightAware AeroAPI Personal second; AirLabs (no date lookup), aviationstack (100 calls, date lookup paid) and OpenSky (ADS-B positions only, no schedule, terminal or gate) rejected; scraping Google's flight box rejected (terms, bot wall, unlabelled markup). Design: `docs/flight.md`.

## 2026-11-15 — Media cards: TMDB details, now playing, my services, books

From a Gemini ideas pass, picked by KO. `ko tv`/`ko movie` use one `append_to_response` call (release_dates or content_ratings, credits, external_ids, videos, watch/providers) instead of the providers-only call, so the richer card costs no extra request. Australian release type 3 is cinemas, 4 digital; dates are community-edited, so some films have none. The trailer is the official YouTube "Trailer" (the first videos are often featurettes). TV runtime falls back to the last episode's, since TMDB mostly stopped filling `episode_run_time`. `ko movie --now` is TMDB's now-playing list for AU: a release-date window, so "probably still showing". `[tmdb] my_providers` marks only subscription offers (flatrate/free/ads); renting on a service you subscribe to still costs extra.

Sydney session times: still none. No cinema site checked publishes schema.org ScreeningEvent JSON-LD or iCal (Flicks, Hoyts, Event, Dendy, Palace, Orpheum, Golden Age, Ritz); the Ritz Randwick page has times in plain HTML, but it's too far for KO. KO's cinema is HOYTS Broadway, whose sessions load from the site's own private API; researching that API was stopped by the auto-mode safety check as unauthorized access, so it's not pursued. Paid showtimes APIs (MovieGlu, International Showtimes) appear to need a commercial plan for live AU data (unchecked).

The agents' tmdb toolset gained `tv_reviews`, `now_in_cinemas` and `book_lookup`; `tv_lookup` returns the full card. House eval: `ko agent tv` on "is Wicked For Good worth it, where to stream, critics, and what's good in cinemas": 12 tool calls, no retries or invented params, ~$0.02.

## 2026-11-15 — Exa: uncapped highlights, objective, lite, cost note

Checked against Exa's search and agent best-practice pages (2026-11-15). The agent page is about Exa Agent (async list-building runs), which ko doesn't use; `ko agent research` covers multi-step research. Measured on six varied queries, 5 results each, all $0.007 a search: our 1,000-character highlight cap returned ~4.8k chars a search (~1.2k tokens), Exa's default `highlights: true` ~11.5k (~2.9k tokens), and dynamic highlights (beta) ~10.4k. `max_characters` behaved as a budget spread across results, not a per-result limit, though Exa's spec says per URL: under a 1,000 cap single results came back at 4,032, 3,136 and 2,896 chars while each search totalled ~5,000, and the default doesn't return near-full pages (largest single result 5.2k). On the H100 pricing query the cap kept 34 distinct dollar figures to the default's 89. Tokens in are cheap (KO), so the cap is gone; don't put it back without new numbers. Dynamic highlights skipped while in beta: within ~5% of the default on 5 of 6 queries. Summary costs $0.012 at 5 results (an LLM call per result, ~$0.001 each, so ~140% extra at 10; jaldi's check) and `lite` $0.004 (cached pages only; rejects summary and `max_age_hours`), so `ko exa search` now shows highlights by default (`--summary` opt-in) and lists `lite`. The agent tool's `objective` is required, worded as Exa's MCP server words it; on a live `ko ai` run the model wrote useful ones ("preferring AWS's own pricing page"). But the objective barely moves `auto` results: on "The Wager by David Grann" (6 results) an objective naming retailer and study-guide sites for exclusion changed nothing (1 real review either way, same highlights), `deep-lite` with it gave 5 reviews ($0.012), and plain `auto` with "book reviews" in the query gave 6 ($0.007). The agent tool now tells the model to name the kind of page in the query. A first cut put `--reviews` on `ko exa search`; KO: too broad, the domain is what matters. So `ko exa` stays generic, and the recipes live with their domains: `ko book` (Open Library picks the book and adds the author to the query: "The Wager David Grann book review", 4 of 4 reviews) and `ko tv -r` (TMDB's exact title, year and kind: "Dune: Part Two 2024 film review" and "Severance 2022 TV series review", 10 of 10 critics' reviews). Exa's `cost_dollars` now prints on stderr like the LLM cost notes.

## 2026-11-13 — Cleanup pass (Gemini's list, checked)

Gemini (3.8 Flash; Argon was out of quota) proposed seven cleanups; each was checked in the code first. Done: one `_write_doc` (now in `_cli_shared`) for seven "print or write `--out`" copies, one of which (`gdocs get`) had drifted and didn't create folders; `tt`'s `json_out` renamed `as_json` like every other command; `_parse_cells` reuses `_norm_block`; empty `cal`/gmail `--json` results go through `_no_results`; one `_run_agent` for the four agent commands (a missing file with no `-r` is no longer reported as "no saved session None"); `main()` hands auth/config/missing-key errors to `_die_from`, so the error format has one owner and an unset key no longer prints a traceback. Gemini's fix for that last one (call `_die_from` in `main()`) was half right: `typer.Exit` must become `SystemExit` outside `app()`. Skipped: ~40 raw `json.dumps` calls (only `drive`'s `indent=2` differs; Gemini's TypeError claim on `cal add` was false). Then `ko doctor` moved to `cli_doctor.py` (the `cli_*` naming the other command modules use), split into one small status function per check; `cli.py` went from 807 to ~437 lines. Text and `--json` output were diffed before and after: identical.

## 2026-11-12 — Startup perf pass

Every `ko` command imports `ko.cli`, which took ~170 ms of imports, mostly for libraries the command never used. `lazy()` modules were loading at startup anyway, because a flag default reads one of their constants (`hf_mod.DEFAULT_TOP_N`), and those modules imported httpx2, requests or the arxiv SDK at the top. `google_auth` pulled the requests transport, service accounts, the OAuth flow and discovery (~100 ms), and `cli.py` imported `publish` (httpx) eagerly just for `doctor`. All of these now load on first use. `NETWORK_ERRORS` is built on first access (PEP 562), so httplib2 waits too. Fastest of 30 runs, `ko --help` / `fetch --help` / `gmail --help` / `tt --help`: ~212 → ~135 ms. Tests now patch the library classes rather than names on `google_auth`. `test_startup_skips_heavy_imports` fails, naming the module, when one creeps back. Left: typer itself (~20 ms) and the per-module work in cli_google/cli_web (~10 ms each).

## 2026-11-12 — Inline images in `ko gmail draft --md`

Asked for by the everx session, which was drafting a release email with a screenshot. KO made an exception to the ko/jaldi split ("no new gmail features in ko") for this one. A local `![alt](shot.png)` in `--md` (path relative to the .md file) is embedded as alternative[plain, related[html, image]] with a `cid:` reference, which is how Gmail stores a pasted image. http(s) URLs stay remote. Only png, jpeg, gif and webp are embedded, because Gmail doesn't show svg or heic inline; a missing file or any other type is an error. The inline part has no filename, so `draft update` doesn't count it as an attachment and refuse; an update that uses `--md` embeds the images again. No size guard: Gmail's ~25 MB message cap still applies. The plain-text part is still the raw Markdown. Live draft checked through the API (structure and Content-ID as built), not yet opened in Gmail's UI.

Not built, from the same request: `draft update` keeping real attachments, and `draft delete`.

## 2026-11-09 — Code-smell pass

Two Sonnet agents (state machines, duplication) and Gemini 4 Argon reviewed `src/ko`, and each finding was checked in the code. **No state machine anywhere, and none needed:** `fetch` is a ladder of routes, Drive sync a three-way merge on plain data, and the two `fetch` flags are independent. Gemini had two of its twelve claims wrong (the JSONC parser does take trailing commas; a gdocs bounds check it cited doesn't exist).

**Fixed:** 41 commands caught every exception and printed it as `error`, so a missing key logged as a failure and a programming bug lost its crash site. `_die_from(e)` now labels `config` and `auth` and re-raises our bugs. `google_auth` decided whether a token works in one function and guessed why not in another, falling back to "expired"; one function returns both now, and a test had encoded the wrong guess. `gmail.send_draft` owns the send gate (it lived only in the CLI). Gmail's own-address cache follows `-a`. 33 Google print-and-exit blocks go through `_die`, so `ko logs` records them. One `dirs.write_atomic` for five copies, one `_BUGS` tuple for four, `_emit_json` for 16 hand-rolled dumps. X says when it bills its 10-post floor.

**Left:** big functions that read top to bottom (`doctor`, `_fetch`), the per-API `_get` wrappers (their error text is deliberate), the four front-matter parsers (moving them to pyyaml could change how prompts parse), and ~15 Google `except` blocks now redundant with `_GoogleTyper`'s net (removing them means re-indenting each `try`).

**Front matter, one parser** (KO, 2026-11-10: skip a bad block with a note and return the content, since an opinionated tool should get the job done; the first cut stopped by default with a `--skip-bad-front-matter` flag, now removed). `pdf` used YAML, `publish` and `prompt` split lines by hand. All three now share `frontmatter.split` on YAML's BaseLoader: plain `safe_load` turned `yes` into True, `0123` into 83 and `12:30` into 750. An unquoted ` #` counts as bad, because YAML would cut the value there. Of ~258,000 local md files with front matter, 5 have a bad block (jaldi's mac-check skill, three PakAirQuality data files, one koevguide harvest article); none is a published page or prompt. A bad brief keeps its body under its file name. `fetch._text_title` stays separate: web front matter is untrusted and it must never raise.

**Learned:** `ruff format` isn't this repo's style; one run rewrote 43 files (now in CLAUDE.md). `uvx --from kotools` reuses the installed editable `ko`, so a PyPI check needs `--isolated` (now in the release skill).

## 2026-11-07 — MCP probe for the stateless spec, and PyPI install checks

**`ko fetch` kept losing code blocks on docs pages.** trafilatura drops many highlighters' markup as link clutter or boilerplate, and `favor_recall` and `include_formatting` don't help. `_extract` now rebuilds each `<pre>` as a bare `<pre><code>` first, keeping line breaks. Fenced blocks on 14 real pages: uv docs 0 → 12, Python docs 14 → 83, Svelte 0 → 24, React 6 → 9, the rest unchanged. Still 0 on Cloudflare docs and AI SDK docs: their code sits in tab widgets. Clearing the wrappers' attributes fixed AI SDK but not Cloudflare, so it isn't in.

**`ko fetch` uses a page's own markdown version.** No standard exists: llms.txt is a proposal, the rest are conventions. Of 13 docs pages on 2026-11-07, 5 name it with `<link rel="alternate" type="text/markdown">` (AI SDK, Hono, Cloudflare, Vercel, Anthropic) and 7 answer `<page>.md`. Order: the page's link, then the guess, then extraction. Still no blind `Accept: text/markdown`: August's test found whole-page dumps (31k tokens against 4.7k), and a link or `.md` file is the publisher's own text. A guessed URL can answer 200 with HTML or a "Page Not Found", so the type, the body, a "not found" heading and the length against the extracted page are all checked. Hono's link is to raw GitHub, so another host is allowed.

**`ko fetch` for callers that aren't me** (Chota asked). `code` on a failed row, `title`, `--timeout`, and `--live-only`: `--public-only` only blocks private addresses, so a family chat's link would still reach Exa and archive.today when its site failed. Exit codes stay 0/1/2 per AGENTS.md; the JSON `code` is what to branch on. No `truncated`: ko doesn't cut text.

**Agents wrap up before their request limit** (KO's push; same idea as Chota's `agent/loop.ts`). `UsageLimitExceeded` threw away the whole run. This is pydantic-ai's documented recipe (docs: "Wrapping up before the request limit"): a request-scoped warning from 3 requests out, which doesn't bust the prompt cache, and no tools on the last request. All four agents use it.

**`ko judge` is now `ko decide`** (KO): it asks a decision model, and "judge" didn't say what it does. `judge` stays as a hidden alias because other projects mention it.

**The published 2026.7.27 crashes on install.** It imported `streamablehttp_client` from `mcp`, which `mcp` 2.x removed, and `uv tool install` ignores the lock, so it picked up 2.x. A check at release time would not have caught this, so `install-check.yml` reinstalls from PyPI weekly and `publish.yml` installs the wheel before publishing, as the uv guide suggests.

**MCP spec 2026-07-28 removes `initialize`.** The raw diagnostic POST now tries `server/discover`, then `initialize`, as the spec's compatibility section says. Tried on 2026-11-07: DeepWiki and Cloudflare docs answer on the new spec, Exa on 2025-11-25, GitHub and Linear with 401. Both modern servers still accept `initialize`, so this is ahead of need; I found no modern-only server to test against. The two versions are hard-coded so `ko` needn't import the SDK, and a test fails when they go stale. `ko doctor` now prints the versions it is running.

**Library scan (HN, `ko pkg`): nothing to adopt.** `ty` 0.0.99 gives 129 diagnostics on `src`, mostly from untyped calls; try it again at 1.0. `prek`: we have no pre-commit config. LiteLLM's two PyPI compromises don't touch us, but `uv tool install` skips our 3-day floor.

## 2026-11-06 — `ko fetch --public-only`

jaldi hands `ko fetch` URLs a model or a web page chose, and `ko` followed redirects anywhere: a public page could redirect into localhost or the LAN. The check sits in `socket.getaddrinfo`, not in a redirect loop, so one guard covers every `httpx` hop and mirror, and a name that changes its answer, since the answer checked is the one connected to. Refused: `postman-echo.com/redirect-to?url=http://127.0.0.1:9/` and `127.0.0.1.nip.io`, live. Same output on a blog, Wikipedia, arXiv, YouTube and a PDF. Subprocesses are outside it: the browser rung is off under the flag, and `arxiv2md` and `yt-dlp` only get their own hosts. `NotPublic` is deliberately not an `OSError` or `httpx` error, so the rescue ladder does not treat a refusal as a dead link. `arxiv.org/abs` took 103 to 135 s here with or without the flag, longer than jaldi's 60 s limit.

## 2026-11-06 — `ko doc`: liteparse + DeepSeek, with a spend stop

**KO's call: fast and sensible beats free.** Most use is a few documents, so a cheap model reads the pages with no text layer, and a big job stops first with the cost (over 50 OCR pages or $0.25: exit 2, `--yes` to spend it; `[ocr] max_pages`, `max_usd`). DeepSeek v4.1 Flash over Flash-Lite 3.5: on the same pages $0.0042 vs $0.0070 (5 prose pages), $0.0027 vs $0.0063 (dense table), $0.0016 vs $0.0032 (equations), a bit faster, and both read the heading and date Vision lost or misread. Gemini's suggested fallback code named liteparse methods that don't exist; its pattern is what `transcribe` already does. `ko fetch`, `ko llm -f` and agents get the text layers with a first line naming what wasn't read, since a partial answer with a note beats none (a pure scan still fails). `-e vision` stays as the free, on-device option. An interim design defaulted to Vision on a Mac with an opt-in fallback; dropped before merging. The catalog now lists DeepSeek at $0.30/$1.20 (it was $0.15/$0.60).

The engine test behind that. Vision, Indra, Surya 2 and Tesseract through liteparse's OCR API (one Sonnet run, 68 scanned pages from pk_legal plus 8 hard scans; only 6 of the 25 hand-checked quotes sit on pages that need OCR, so this is a small sample):

| engine | quotes exact/near | Urdu | tables (recall) | para numbers of 123 | s/page | install |
|---|---|---|---|---|---|---|
| Vision | 24/24 | none | .95/.94 | 95 | 0.13 | none |
| Indra | 23/24 | none | .98/.99 | 118 | 0.13 | 320 MB, 1.9 GB RSS |
| Surya 2 (Metal, 13 pages only) | 22/22 | exact | .97/.98 | n/a | 44 | 3.9 GB, llama.cpp, Python <3.14 |
| Tesseract | 23/24 | with Urdu data | .90/.01 | 93 | 0.8 | built in |

- Indra's paragraph-number lead comes with worse words: pk_legal's in-order check on 10 scans, 57 pages, against Flash-Lite (a reference, not truth) found 123 replaced passages and 200 words lost for Indra, 52 and 92 for Vision ("waqf" became "was", "land" became "and"). This test's word-recall scoring wouldn't show that.
- **DeepSeek reads Urdu:** on 3 IHC pages made image-only, it matched the text layer's Urdu character counts exactly (102/58/118) at ~$0.0008 a page, against Surya's 44 s a page and 3.9 GB. Readable by eye; no in-order check against a reliable reference, and only Urdu lines inside English judgments.
- Vision and Tesseract return lines across both columns; Indra and Surya read one column, then the other. docling (`--deep`) stays the route for reading order and hard tables, at ~3 s a page plus torch.
- **Pages to OCR:** `full_page_image`, `is_garbled`, or under 200 native characters with an image, outlines or no native text at all. Liteparse's bare reasons send too much: 23 `vector-text` pages with ~2,000 characters went to OCR (89 of 292 pk_legal pages selected, now 66). pk_legal's bare under-200 rule sends too much the other way: a born-digital title page became a paid call, or a missing-key failure off Mac (caught in review).
- A page a local engine leaves empty gets a note with the re-run command. Confidence is no signal: pk_legal measured 97% of 2,799 pages at 0.99+, and garbage at 0.957.
- **Vision can lose lines with no error.** A helper dropped 4 of 40 lines on a clear page (the "COMPETITION COMMISSION OF PAKISTAN" heading), exit 0, on every run, while the same binary under a new name read all 40. Deleting `~/Library/Caches/<binary name>` cured it. 2 of about 10 binaries had it, both built under load ~19; a first run killed at 5 s and one left alone didn't reproduce it, and a synthetic page didn't show it, so ko can't self-check. pk_legal found no sign in 727 pages of stored text on its older cache. The helper now keeps one name, `ko-vision-ocr`, so rebuilds don't start a new cache; the catch is that a bad one lasts until deleted (`ko doctor` names the path).
- **The warm-up never worked.** Its 1x1 PNG is below Vision's minimum, so it errored and ko ignored that: 12 s, then 12.7 s more on the first real page. `--warm` now reads drawn text: 26 s once after a build, first page 0.18 s. Images under 3 px return no text rather than failing the page (ocrmac issue #14 is the same trap).
- Tried and left out: language correction off (one line in 192 on a table, didn't fix `20.04.202îÍš`); `ar-SA` for Urdu (~100 Arabic characters a page, but `439(4)(b)` became `43' &4"$(#b'`); Apple's Live Text (private API); `ocrmac` itself (same Vision call, less control).
- Watch https://github.com/run-llama/liteparse/pull/521: native Vision in liteparse would replace the helper and its server.

## 2026-11-06 — `ko publish` fixes: PIN deep links, dotfiles, `rm`, library currency

Issue #3 plus a Gemini review and a Sonnet research pass, each claim checked against `wrangler dev` (wrangler 4.152).
- **PIN redirect:** POST of the right PIN to `/?page=second.md` gave `302 Location: /`, and to `//evil.com` gave `302 Location: //evil.com`, an open redirect. Now `303`, `http://localhost:8812/?page=second.md` and `http://localhost:8812//evil.com`. `c.req.url` stays on localhost under `wrangler dev`, even with a custom-domain route in the config.
- **Dotfiles and junk (KO: opinionated, no refusals):** an md site served `.env` and `.git/config` with 200 under the old ignore list. ko now keeps a never-publish list at the top of the served folder's `.assetsignore`, refreshed on every deploy and preview: dotfiles, `*.env`, `*.pem`, `*.key`, tooling, junk. Your own lines stay below it and win, so `!.env` publishes it. Not `.gitignore`: it says what stays out of the repo, not off the site, and build output is usually in it. An interim version refused the deploy when a hand-written file let a dotfile through, which blocked `.DS_Store` and even a deliberate `!.nojekyll`. On an SPA site a 200 proves nothing: the fallback returns index.html, so compare bodies. ko-test's `wrangler.jsonc` leak was real.
- **Config edits:** one small JSONC parser that records value spans replaces the regex readers. Commented-out or nested `"name"` can't win, and `--pin`/`--name` change only the values involved, so bindings, comments and SPA mode stay. None of ko's locked packages parses JSONC. A rename moves a route that starts with the old name; other routes stay, and a site with no route doesn't gain one.
- **`rm`:** httpx normalizes `scripts/./foo` to `scripts/foo` and `scripts/../foo` to `foo`, so names are now validated (exit 2).
- **Tailwind v4 needs cascade layers.** Unlayered CSS beats any layer, so `style.css` in its old form would beat every utility. Both stylesheets now sit in `@layer site`, between Tailwind's base and utilities, and the highlight.js theme is imported into `base` (unlayered, it put a second box inside code blocks). Measured: `text-sm` on an h1 is 14px, `p-8` on `.card` is 32px. `style.css`'s `line-height: 1.7` now applies, so prose runs slightly taller than under v3.
- **Chart.js never ran in the md shell:** before, `Chart` was undefined and the canvas had 0 painted pixels, because `innerHTML` doesn't run `<script>`. The shell now re-creates scripts in order. After: Chart 4.6.1, canvas painted.
- **markdown-it 15** moved its browser build to `dist/browser/markdown-it.umd.min.js` (old path 404); the global is still `markdownit`, and anchor 10 still works with it. The bare template's unversioned URL would have 404ed, so it's pinned too. three 0.187 loads and builds a mesh from esm.sh and jsDelivr.
- The JSONC parser stays: `pyjson5`/`json5` only read, and the libraries that keep comments on edit are stale (`commentjson` 2020, `jsonc-parser` 2021) or small (`json-five`, 39 stars). KO can trade comments for fewer lines (`pyjson5` + rewrite).
- Ctrl-C on `preview` now logs `info`, exit 0. Publish errors go through `_die` with a code.
- Not done: `worker_exists` for `wrangler login` users, since it would need wrangler's OAuth token or a subprocess I can't test without real credentials.

## 2026-11-04 — OCR server for liteparse; `ko doc` OCRs through it

Asked for from sfl-mes: liteparse's Tesseract took 170 s on a 943-page book (14 s with OCR off). liteparse can send its OCR to any HTTP server (`--ocr-server-url`, contract in `ocr.py`), so `ko ocr serve` serves that API and `ko doc` runs one on a thread for each parse.
- **Default engine: DeepSeek v4.1 Flash on the gateway, thinking off** (KO's call). sfl-mes's bake-off on 20 hard book pages (equations, scanned tables, figures): DeepSeek $0.0010 / 4.1 s a page with the best tables; Gemini 3.8 Flash (low thinking) $0.0035 / 7.4 s; 3.5 Flash-Lite $0.0021 / 4.9 s and merges table rows. In ko: 4 scanned pages $0.0025 (~$0.0006 a page), 4.4 s. Thinking on cost ~4,000 reasoning tokens a page. `providerOptions.deepseek.thinking` is ignored on the Chat Completions API; the gateway's own `reasoning: {enabled: false}` works (tested). A model gives no boxes, and liteparse drops OCR that overlaps a text layer: a scanned page with an 8pt Bates stamp came back as just the stamp, and a garbled page kept its garble (caught in review). So `ko doc` doesn't route a model through liteparse: it renders the pages that need OCR (`LiteParse.screenshot`), transcribes them in parallel and uses the transcript as the page text, unfenced markdown. Vision and Tesseract still go through liteparse, whose per-line boxes merge fine. Through `ko ocr serve` a model still has the overlap problem, so it suits pure scans there.
- Office files (via LibreOffice) now get the text-layer read plus per-page OCR, like PDFs; before, every slide was OCR'd. Images are OCR'd whole. A failed image raises, naming the pages (liteparse would carry on without it after 10 retries). `ko ocr serve` refuses requests with an `Origin` header, so a web page can't spend gateway money through it.
- Threads: `run_sync` from 8 threads on one cached gateway model failed ~1 call in 10 at once ("bound to a different event loop"; sfl-mes found it, reproduced 2 of 24). The HTTP client is tied to the loop that first used it. `ocr.Model` now runs every call on one process-wide loop thread, on its own client (`models.resolve(fresh=True)`), so an agent's loop in the same process can't collide with it. 3×16 and 2×12 pages after an `llm.run` came back clean.
- `-e vision`: Apple Vision (`vision-ocr.swift`, from pk_legal's `lines` mode, now printing pixel boxes + confidence), free, built with `swiftc` into the cache on first use. The 116-page scan in 11.6 s. Good on scanned prose, garbage on equations, no table structure. Its first run hung past 60 s on 4 of 4 pages, and no later run did, at 4–16 parallel workers: most likely macOS scanning a new binary as ten copies launched at once. ko now runs it once right after building it. Each image has a 50 s timeout, under liteparse's own 60 s client timeout; an image that still fails after liteparse's retries fails the run. `ko doc` doesn't reuse a running `ko ocr serve`: liteparse reports no failed images, so only a server the parse owns can see them.
- `-e tesseract` keeps liteparse's built-in OCR. Tests pin it (conftest), so the suite never pays.
- In-process works: liteparse releases the GIL, so `ko doc` serves on a thread (port 0), with no subprocess.
- Cost breaks the "layer-1 is free" rule for scanned pages: AGENTS.md lists `ko doc` under what costs money, and the run prints one cost note.

## 2026-11-04 — `ko yt -s` on the AI Gateway

koevguide reported `ko yt -s` failing with 402/401: it still called OpenRouter, which is out of credit.
- The gateway's Chat Completions API takes a YouTube URL as a `file` part (`file_data` = the URL, `media_type: video/mp4`) and Gemini watches it. Tested on a 19 s clip: an accurate visual description; a made-up video id came back as an error instead of an invented answer. The OpenRouter-style `video_url` part is rejected (`invalid_request_error`). Neither form is in Vercel's docs, which list images and PDFs only.
- pydantic-ai's `OpenAIChatModel` raises on `VideoUrl`, so `models._gateway_model` returns a subclass that overrides `_map_video_url_item` (private API; `ko yt -s` is the re-check after upgrades).
- Model: **`google/gemini-3.8-flash`** ($0.75/$3.75, half of 3.5 Flash). Re-test on the 2026-10-14 drive video (T5etT24aUvo, 168k tokens): 3.8 Flash caught all three known events with timestamps (solid-line crossing 10:12, 70 sign misread 20:46, no exit indicator 29:42), $0.15, 148 s; 3.5 Flash-Lite missed all three again, invented a "disengagement" and got specs wrong (Model 3 boot 488 L vs 594), $0.06; 3.5 Flash caught them at ~$0.29. Ora 5 (d0qpWHSg6Rg, 114k): Lite $0.04 / 885 words, 3.8 Flash $0.09–0.10 / 1,350–1,600 words, 3.5 Flash $0.22 / 2,100. Research agrees: Lite samples few frames (one test: 2,376 video tokens vs 117k for 3.8 Flash), so speech survives and on-screen detail doesn't; Roboflow's video evals rank 3.6 Flash above 3.5 Flash.
- **Free tier:** Google's docs say YouTube URL input is free in preview (free tier: 8 h of video/day). `GEMINI_FREE_API_KEY` (AI Studio project "kotools", no billing; in config.toml `[keys]`) routes `-s` to Google directly when no `-m` is given, priced $0 (provider `google-free`). Not `GEMINI_API_KEY`: google-genai reads that automatically and free-tier content may be used by Google, so private paths (`ko doc --deep`) must never reach it. On its first day the free tier was unusable for 3.8 Flash: 503 "high demand" on every video, a 60 s timeout on a two-word prompt. On 503/429 `-s` falls back to the gateway with a stderr note, but the free attempt can hang ~4 min first (one run took 5 min 25 s). The shell's paid `GEMINI_API_KEY` is out of prepaid credit (402).
- The write-up cache is keyed on the model without its route (`google_gemini-3.5-flash`), so `vercel:` and `openrouter:` share entries; the 12 cached `openrouter_…` files were renamed once.

## 2026-11-04 — wide log events

Checked against PostHog's logging best practices (https://posthog.com/docs/logs/best-practices). The shape was right (one JSON event per command, written in `finally`), but the event held five fields and no args, so a log couldn't say what happened.
- `logs.add()` / `logs.inc()` attach fields to the current command's event; `main()` writes them once at the end. Each field comes from the code that owns it: `llm.run_cost` adds model, tokens, `cost_usd`, `llm_requests`, `tool_calls` (one call per run, summed across runs); `_die` adds `error`, `error_msg`, `fix`; the agent loop adds `agent`, `session`, `turns`. `_cli_shared._last_error` is gone.
- KO chose to log args and messages: `argv` (routed, `shlex.join`) and `error_msg`, local only. No CLI flag takes a secret; query-string keys (`?key=` — googleapiclient puts the YouTube key there, so a raw HttpError carries it), signatures and bearer tokens are redacted in every string. Strings over 200 chars are cut with a visible `…`. A sync off the machine must drop or scrub `argv`/`error_msg`.
- Who ran it: `caller` from `AI_AGENT` (Claude Code sets it; `CLAUDECODE` as fallback), `caller_session`, `tty`, plus `host` on every event for the remote boxes.
- Levels: `error` = something broke (crash, upstream, network; crashes add `error_at`, the innermost ko frame); `warning` = the user can fix it (exit 2, `_die` codes usage/auth/config/not_found/missing_key, AuthError, ConfigError, MissingKeyError). `ko logs --errors` shows both. Gap: a `_die()` call without a `code` logs as `error` even for user errors (e.g. gsheets "no sheet named …"); label those calls as they come up.
- `recent()` returns every field the event carried, so new fields reach `ko logs --json` without code changes.
- Not done: PostHog sink, OTel `trace_id` join to the LLM spans, per-HTTP-call outcomes (about 29 separate `httpx` client sites, no shared factory), per-command result counts.

## 2026-10-28 — six dogfood bugs

- `ko fetch`: a short page with bot-check wording ("not a robot", "verify you are human", "just a moment", captcha…, under 1,500 chars) is a wall, not a page: the live fetch goes to the rescuers and the browser rescuer rejects it too. Bloomberg now fails honestly instead of returning 134 tokens of captcha as `live`.
- `ko fetch` reddit: the mirror page must link `/r/<sub>/comments/<id>` for the requested thread; an id that lives in another subreddit is an error naming it (r/LocalLLaMA/comments/1ft0000 came back as r/Line6Helix). Mirrors are down again as of today: safereddit.com serves a "Verifying your browser…" challenge, reddit.synth.download 502s.
- arxiv: authors come from the arxiv API, not arxiv2md's page scrape (which mixed in "Affiliation:", "Google Brain", …); arxiv2md's line stays if the API is down.
- `fetch --json` prints the per-URL array even when every URL fails (exit 1, error on stderr).
- `ko hn item` takes a pasted item URL; `ko hn search` help now says title matches with 20+ points come first, then weaker matches.

## 2026-10-28 — `ko pkg info`, `ko models info a b c`

- **`ko pkg info <name>...`** (and `pkg_info` in `ko ai`): what KO checks before adopting or upgrading a package, deterministic, no key. deps.dev (Google) gives every version with its date, licence, advisories (title + CVSS), verified provenance, and the GitHub project's stars, open issues and Scorecard; the registry (PyPI JSON / npm `latest`) is the authority on the latest version, because deps.dev's "default" can be a pre-release (httpx: `1.0.0.dev6` while PyPI says 0.28.1). GitHub adds the last push and the release notes (exact tag lookup: `v1.2`, `1.2`, `name@1.2`, …), falling back to CHANGELOG.md (package folder, then root), then the registry's changelog link. The lockfile (uv.lock / package-lock.json, cwd upward) gives "in this repo" and the advisories on that version. A release younger than the 3-day floor names what uv/npm would pick instead. Activity signal per KO: stars + last push + releases in a year — a 12-star project is a no. Downloads from npm / pypistats. One `ko ai` trace run on better-sqlite3 vs node:sqlite: pkg_info first with `npm:`, no retries.
- **`ko models info a b c`**: one table (price, context, hosts, fastest host, quickest first token) plus each model's biggest HN thread; a miss goes to stderr, exit 1 only if all miss.

## 2026-10-27 — LLM calls move to Vercel AI Gateway; tiers by price

- **Every LLM call goes through Vercel AI Gateway** (`vercel:<id>`, key `VERCEL_AI_GATEWAY_API_KEY`, minted per app with `vercel ai-gateway api-keys create`, $50/month cap). Why: one balance shared with KO's other apps, per-key spend, and per-model host choice. OpenRouter stays for two things the gateway can't do: Jev (`ko judge`, OpenRouter's `/v1/systemone`) and `ko yt -s` (pydantic-ai's OpenAI Chat model rejects `VideoUrl`; tested).
- **Tiers re-cut by price** (KO): basic deepseek-v4.1-flash-1017 ($0.15/$0.60; peers glm-5.3-flash, gpt-6-luna), medium gpt-6.1-terra ($1/$5), smart kimi-k3.1-pro ($2/$10; peer gemini-4-argon). `ultra` dropped. Use the dated deepseek id: the plain one serves the September checkpoint at the same price (everx).
- **Host order only where it matters.** Open-weight models have 7–20 hosts with 10× spreads in speed; OpenAI/Google models don't. `models.MODELS` (a `ModelSpec` per tested model: note, host order, pydantic-ai settings — more than hosts will want tuning per model) sends `providerOptions.gateway = {order, has: ['!quantization:fp4']}` through pydantic-ai's `extra_body` (no first-class setting; routing verified via `/v1/generation`'s `provider_name`). `order` without `only`, so the gateway can still fall back. Measured 2026-10-27, each host pinned, a two-city tool call ×2, all correct: deepseek Together 0.9 s, Parasail 1.2 s, the maker 2.2 s, DeepInfra up to 7.5 s; glm Baseten 1.4 s, Friendli 2.1 s, Together 1.6–6 s, the maker Z.ai 12–14 s. Matches two other projects' runs (their lesson: pick for correct tool arguments first — Relace and InferenceNet dropped argument values).
- **Cost note:** the gateway reports cost only ~20 s later (`/v1/generation?id=gen_…`), so the note estimates from the catalog price cached by `ko models` (the listed price is the cheapest host off-peak; Together is 2× it). `ko billing`/doctor read `/v1/credits`.
- **`ko ai` defaults to the basic tier** (KO): in a one-run trace test terra gave the cleanest tool use at $0.051, deepseek the most substance at $0.010, glm $0.004 but invented an "hn.com" host. Research-by-reading is where cheap wins; `-m` terra for hard questions. HN tool docs now steer away from the retry loops the traces showed.
- **`ko models info <name>`**, deterministic, for KO and as the agent tool `model_info`: fuzzy match on the gateway catalog (every word present, versions exact so "sonnet 5" ≠ 5.5), newest first; prices, context, every host's last-hour first-token latency and tok/s (public `/v1/models/<id>/endpoints`, no key); top HN threads, searched under the full name and without the maker (the Sonnet 5.5 launch thread is titled just "Sonnet 5.5") and merged by points, each with its top-ranked comment and reply. Links are OSC 8 clickable on a terminal, plain URLs when piped.
- **HN comments were in the wrong order.** Algolia returns replies oldest first; `ko hn item` and `hn_discussion` called that "as displayed on HN", so "the first 30 comments" were the earliest, not the best. Top-level comments now follow Firebase's `kids` (HN's ranking); deeper replies stay oldest first (ranking them costs a call each).
- Agents now build their model per run (`defer_model_check=True` + `models.resolve` in `_shared`), so importing an agent no longer needs a key.

## 2026-10-16 — `ko tt` REST-only; mcp 2.x; weasyprint 70

- **`ko tt search` moved off the MCP to REST `POST /task/search`** (new since July). Same results on five queries, ~0.8s vs ~2.3s; matches bodies, index trails writes ~5–10s (measured). `ticktick.py` no longer imports `mcp`. TickTick's MCP itself got fast (0.7s handshake, was ~3s with timeouts) and grew to 57 tools — kept as a fallback for what REST lacks. Notes: REST `kind: "NOTE"` works though undocumented. Reference: `docs/ticktick.md`.
- **mcp 1.30 → 2.3** (cap lifted; fastmcp-slim 3.4 → 4.1 came with it, pydantic-ai's MCP toolset verified). Port was `mcp_client.py` only: `streamable_http_client(url, http_client=httpx2.AsyncClient(headers, timeout=Timeout(30, read=300)))`, a 2-tuple, float `read_timeout_seconds`, and **types went snake_case** (`input_schema`, `server_info`, `mime_type`, `resource_templates`…) — inspect wraps listings in `except Exception: pass`, so a missed rename would have shown as an empty tool list, not an error. Verified live: HTTP+auth, 401, public, stdio, call. `mcp_server.py` sketch → `MCPServer`.
- **`ko mcp` on pydantic-ai's `MCPToolset`; `mcp` no longer a direct dependency** (KO: one MCP client, SDK churn is pydantic-ai's problem; `mcp` still arrives through `pydantic-ai-slim[mcp]`). inspect/call/overview share one `_toolset(spec)`; overview lost its temp-file `load_mcp_toolsets` dance. Bonus: it negotiates newer protocols (TickTick: 2026-07-28 via `server/discover`). Errors: the client's own message is vague ("Server returned an error response"), so the raw initialize probe stays, but now only blames the server when the probe fails; a 2xx probe shows our error (a bad `-m` model looked like a server fault). Stdio servers' stderr goes to a temp file, shown only on failure (old servers log a validation error for `server/discover`, then work; a missing package now says so instead of "Connection closed"). A failed tools/resources/prompts listing is a stderr note instead of a silently empty list. Review fixes (verified live): `init_timeout` 120s (pydantic-ai's 5s failed a 7s-start server, i.e. any first `uvx`/`npx -y` run); direct calls use `tool_error_behavior='error'` (ToolError, exit 1 — the agent-only ModelRetry stays for `overview`); several text parts print one per line, binary parts by type.
- **weasyprint floor 70.0** for CVE-2026-55073 (EPS no longer rendered).
- After a dep change the `ko` uv tool env needs `uv tool install --reinstall -e .` — it still had mcp 1.x and failed with an opaque `ValueError` until reinstalled.

## 2026-10-15 — `ko hn`: search ranked by points, real front-page order

- **Filters were silently dropped.** `numericFilters` went as repeated params, and Algolia keeps only the first, so `-c` never applied under the date window. Comma-joined now, as Algolia's docs show. The old comment and test claimed the comma form 400s; it doesn't.
- **Search ranking.** Algolia ranks word proximity above points: "uv python" put a 2-pt story first and missed the 2,214-pt uv post. Now: title matches with 20+ points, 30 hits, sorted by points; under n, the rest fill in after (title matches at any points, then body/url matches). One call for common topics, two for niche ones ("sqlite vector search": best stories 2–8 pts). Title-only removes body-text noise (a 657-pt home-inventory app for "local llm").
- **`typoTolerance=false`.** Typos made "trust"/"roasted"/"robust" match "rust". Algolia ranks typo matches last, so they didn't show before, but re-sorting by points or date lifts them to the top. Trade-off: a misspelled query gets weaker results.
- **`--since <months>` → `-y/--years`, default 1** (KO: rarely want older; `-y 0` = all time). A URL query searches every submission of it, all time, no floor: scheme and `www.` stripped (Algolia matches them as words — `https://paulgraham.com/avg.html` found 2 of 24 submissions, the rest are `http://`), then matched against `url` only (else Ask HN posts quoting it come back too).
- **`--now` = HN's real rank.** Algolia's `front_page` tag gets the members right (29/30) but has no order; we used to sort by points, which dropped rising stories (HN #2 and #3 missing). Order now comes from Firebase `topstories`; data from Algolia; stories Algolia hasn't tagged yet are fetched from Firebase. Two calls in parallel, ~0.7s; Firebase for every item took 1.5s for 30. Firebase is otherwise no use: no search, one request per item.
- **Not built:** comment search (`tags=comment`). An sfl-mes research doc went around ko to Algolia for it, so it's the next flag if wanted.

## 2026-10-14 — `ko yt`: write-ups by Gemini watching, batch info, cache

- **`-s` now watches the video.** Gemini Flash through OpenRouter (`video_url`, pydantic-ai `VideoUrl` via `llm.run`), prompt `src/ko/prompts/yt-condense.md` (KO's brief via koevguide: every point with its detail, on-screen text marked, filler cut, length follows content). Works when transcripts are IP-blocked and sees on-screen prices/readouts. Model: `-m`, `KO_YT_MODEL` or `[yt] model`.
- **Flash, not Flash-Lite** (31-min test video, same v2 prompt): Lite 898 words, $0.05, but thin and wrong on the drive events (missed the solid-line crossing and the 70 sign misread, called a no-indicator exit "a disengagement"); Flash 1,364 words, $0.29, every event with its timestamp. Cost ranged 8.5–33c per run on the same input.
- **Cache** `~/.cache/ko/yt/`: transcripts by id; write-ups by id + model + sha of the prompt (editing the prompt re-runs). `--refresh` bypasses. Metadata isn't cached (views move).
- **`info <url>...`**: one videos.list per 50, JSON is always a list; each video carries `transcript` = excerpt (100 words from start, middle, end) / `text` (`--full`) / `{available: false, code}`. Missing ids come back as `{id, code: not_found}` entries.
- **Error codes**: ip_blocked, no_captions, private, not_found, quota, network. A blocked transcript's message names `-s` and its price but sets no `fix` field: agents run `fix` blind, and that would be a paid fallback by another name. No automatic Gemini fallback: free stays free (Gemini's review agreed).
- **Spend guards** (ko-review): `info -s` refuses more than 5 uncached write-ups per call; a failed or cut-short write-up still reports what it cost. Each `info` fetches every video's free transcript — fine for a few, the IP-block pattern for 50.
- **`channel --since`** lifts the default cap of 10; a capped list says there's more on stderr.
- **`channel --since`** stops paging once past the cutoff; every upload gets its duration (+1 unit per 50).
- **Shorts left out by default** (KO via koevguide: 11 of 25 inbox videos were Shorts or clips; `--shorts` brings them back). The Data API has no Shorts field and a ≤3:00 cutoff also catches ordinary clips, so it's exact instead: uploads of 3 minutes or less get a HEAD to `youtube.com/shorts/<id>` — 200 is a Short, a redirect isn't. A failed check keeps the video with `is_short: null` and says so. `-n` counts after the filter.
- **Direct Gemini key** (`GEMINI_API_KEY`, `~/.zshrc.local`) is out of AI Studio prepay credit (402); OpenRouter is the path.

## 2026-10-14 — `ko judge`: decision models (Jev)

- **What.** `ko judge "<question>" [-f x | stdin]` returns a typed answer with probabilities: P(yes) by default, `--choice` (one of many, every option's probability), `--score` (ordered levels, nearest level + exact position), `--tags` (yes/no per tag). Default model Jev; `-m` takes any `ko llm` model, which answers the same type bare — the way to compare. Guide: `ko prompt judge`.
- **Route.** Jev through OpenRouter's `/v1/systemone` on the existing `OPENROUTER_API_KEY` (pydantic-ai `TypeSafeModel` + `TypeSafeProvider(base_url="https://openrouter.ai/api")`) — one key, one bill; `TYPESAFE_API_KEY` goes direct when set. Needs the `typesafe` extra (the SDK is imported either way). Measured: ~350 tokens, <$0.0001, a call.
- **Why its own command, not `ko llm -m jev`** (built that first; ko-review pushed back): a decision needs input, takes no system prompt, schema or `-x`, and needs `--json` for its numbers — `ko llm` was heading to 8 flags with an exclusion matrix. `ko llm -m jev` now errors toward `ko judge`.
- **How each kind maps.** yes/no = a bounded float (the raw probability, no threshold); choice = pydantic-ai `Choices`; score and tags = `StructuredDict` with `anyOf` const+description (pydantic-ai has no run-time rubric helper; `UseEnumMemberDocstrings` reads source docstrings, so a dynamic IntEnum can't carry level meanings). Score rounding is pydantic-ai's, not ours.
- **Later, not built:** `SelectModel` routing in `ko ai` (Jev picks the tier per step) and a Jev tool-call guard — both in pydantic-ai's decision docs.

## 2026-10-13 — Python 3.15

- **Why.** PEP 810 `lazy import` can replace `_cli_shared.lazy()` and the in-function SDK imports
  that keep startup at ~0.2 s. Not done yet; this is the version bump only.
- **Measured.** Same lockfile installs on 3.15.0; 601 tests pass; `ko --help` ~0.23 s, as on 3.14.
- **uvx / tool installs.** `requires-python >=3.15` makes uv fetch a managed 3.15 on its own.
- **Not moved:** ops/.venv is still 3.14 with kotools installed editable by hand.

## 2026-10-05 — doc --deep: docling for layouts liteparse can't read

- **Why.** liteparse `--md` turns two-column prose (the Danfoss parameter descriptions) into a
  fake table mixing both columns, and its layout stats report one column there, so no
  per-page fallback is possible. Measured on the same pages: docling reads page 18 in order
  (each parameter whole), keeps the page-63 register table exact (`16-13 | Frequency | 0 |
  1 set-up | TRUE | -1 | Uint16`), ~3 s a page warm. Local marker kept columns but took 91 s
  a page on CPU; Gemini via OpenRouter aborted mid-page; Anthropic's own pdf skill is
  pypdf/pdfplumber/pdftotext — nothing layout-aware.
- **Shape.** `ko doc --deep file [-o out.md]` runs `_docling_worker.py` in docling's own uv
  environment (`uv run --no-project --with docling`): torch + ~1 GB of models never enter
  ko's deps, and the first run's setup is one-off (later runs: 8 s for 3 pages). The worker
  returns per-page markdown (compact tables); ko adds the source line + `<!-- page N -->`.
  OCR only when ko's own check says a page lacks text.
- **Figures.** With `-o`, saved to `<name>_assets/`, renamed `p018-fig1.png` by first page,
  one file per distinct image (the logo on every page is kept once, linked from each).
  Without `-o`, `<!-- figure -->` placeholders. Agents view the PNG when they need it — the
  same move Anthropic's skills make (render, then look) rather than describing everything.
- **`--describe`:** Gemini (`[doc] describe_model`, default gemini-3.8-flash) via its
  OpenAI-compatible endpoint, from docling's API picture describer. docling reports SUCCESS
  when every call failed (a 402 only reaches its log, descriptions come back empty), so the
  worker counts tried vs got and captures error logs; ko raises on any shortfall. Not yet
  run against a funded key.
- **docling's Office readers:** fine but no reason to switch .docx (ko's direct reader now
  matches content at 0.2 s vs 4–8 s); its .xlsx output was 10 MB of padded tables before
  `compact_tables`. LibreOffice isn't installed here, so liteparse's Office route can't run;
  it's also the weakest path (Office → PDF → re-guess structure).

## 2026-10-02 — doc: .docx read directly (python-docx), no LibreOffice

- **Why.** `ko doc` on a .docx shelled out to LibreOffice (liteparse converts Office → PDF), so it
  failed on any machine without it — for the most common document an agent is handed.
- **Direct read:** paragraphs and tables in document order (`iter_inner_content`), headings and
  lists from Word styles (and Word's own numbering — bullets are often "Normal" + numPr),
  tables as pipe tables. A merged cell is written once: python-docx repeats the same `_tc` for
  every grid column and row it spans, so a repeat is left blank. All-blank rows (Word spacing
  in form-style tables) are dropped. Provenance line: author, created, changed (and by whom,
  when not the author), size, md5.
- **No pages:** a .docx has none until something lays it out. `--pages` / `--json` (both
  page-shaped) still take the LibreOffice → PDF route for page markers. `doc.parse` (used by
  `llm -f`) reads .docx directly too.

## 2026-09-30 — fetch: parallel rescue (real browser, Exa, archives) + a local cache

- **Why.** ko fetch acts as KO, so it gets pages coding agents' built-in fetchers don't — but on
  a wall it walked archive.today → Wayback serially at 30 s each: stackoverflow (a Cloudflare
  "Just a moment…" in 0.1 s) took 60 s+ to fail; carsales/whirlpool 36–44 s to reach Wayback.
- **Rescue in parallel, pick by preference.** When the free live fetch fails, every rescuer
  starts at once; the most-preferred success wins as soon as everything above it has failed
  (25 s deadline, daemon threads so a hung one is abandoned). Walled/empty: browser > Exa >
  archive.today > Wayback. Gone (404/410/no answer): Wayback > Exa. Other statuses count as
  walls, not deaths — Cloudflare challenges come as 403 and 503. Archive timeouts 30 → 10 s.
- **Browser = agent-browser** (no Python SDK — PyPI has none; it's a Rust CLI with a warm daemon,
  ~2.5 s a page). ko's own session `ko-fetch` (never the shared default), one tab behind a
  file lock; waits for `readyState` + a non-challenge title, then extracts the rendered HTML
  with the same trafilatura path as live (its own `read` keeps sign-up modals).
- **Exa** runs only with EXA_API_KEY (paid, ~$1/1k pages) — it rescued carsales,
  realestate and whirlpool in 4–14 s where archives failed or crawled.
- Measured after: stackoverflow 5.6 s (browser), carsales 4.9 s, realestate 3.6 s,
  whirlpool 14 s (Exa). NYT's live page returns the paywall teaser as a "success" — logins in
  the ko-fetch session (later) are the fix, not a detector.
- **Cache:** `~/.cache/ko/fetch/`, keyed on url + archive flags, `[fetch] cache_hours`
  (default 1); `--fresh` skips it; hits say "cached Nm ago".

## 2026-09-30 — doc: OCR only the pages that need it; deps refreshed

- **`ko doc` OCR'd every page by default.** A 132-page magazine PDF took 109 s, and `--no-ocr`
  read the same text layer in 0.9 s for ~6% less text (words baked into photos). Now: read the
  text layer, then OCR only the pages liteparse's `is_complex` pass says are scanned, textless or
  garbled, and splice them back in page order. The magazine takes 4.6 s; an image-only PDF still
  OCRs. `--ocr/--no-ocr` force either way.
- **Page markers (agent feedback, 2026-10-01):** an agent converting a 72-page Danfoss guide
  kept its own script because ko's output couldn't be traced to a page. `ko doc` now puts
  `<!-- page N -->` (plus the PDF's own label when it differs) before every page; `--md` gives
  liteparse's per-page markdown (pipe tables, `image_mode="none"` so no links to images never
  written); `--json` gives `[{page, label, text}]`. `doc.parse()` stays marker-free for `fetch`
  and `llm -f`.
- **sfl-mes in real use (1,612 + 72 pages, 2026-10-01), three fixes:**
  - liteparse caps at 1,000 pages *silently* (a 1,113-page manual → pages 1–1000, exit 0). ko
    passes `max_pages=100_000` and raises if fewer pages come back than the document has.
  - Plain pages now sit in a ```` ```text ```` fence under their marker, so the output is a
    valid markdown file whose column alignment survives rendering (their wrapper script did
    this). The source line counts pages without text.
  - "vector-text" (text drawn as outlines) joins the OCR triggers.
  - Also: the installed `ko` tool env had liteparse 2.11 (uv tool envs don't follow
    `uv lock`), so `page_label` crashed there — floor raised to `liteparse>=2.15`, tool
    reinstalled. After any dep bump: `uv tool install --reinstall -e .`.
- **Known gap: `--md` on two-column prose.** liteparse's markdown renderer turns a two-column
  page into a fake pipe table mixing both columns, and its layout stats report column_count=1
  there, so ko can't route around it. Plain mode reads fine. Measured alternatives on the
  same page: local marker (old CPU build) keeps columns apart but took 91 s for one page;
  Gemini Flash via OpenRouter aborted mid-page (below). A paid per-page fallback (Gemini /
  Mistral OCR / Datalab, ~$4–10 per 1k pages) is the open decision — research in the
  2026-10-01 session.
- **`ko llm` passed partial output as an answer.** OpenRouter → Google returned half a page
  with `finish_reason: "error"` and 0 usage; ko printed it, exit 0. `llm.run` now raises
  `TruncatedOutput` on error/length/content_filter finishes.
- **Not liteparse's own `needs_ocr`:** it also fires on "embedded-images" and "sparse-text",
  i.e. any page with a photo (126 of 132 pages). Those pages already have their text.
- Tesseract's "Detected N diacritics" lines went to fd 2 past liteparse's `quiet`; silenced
  around OCR calls only.
- **`uv lock --upgrade`:** pydantic-ai 2.36→2.51, oauthlib 3→4, openai 3.6→3.22, weasyprint
  69→70, liteparse 2.15; tests and live llm/schema/ai/gmail/pdf/websearch all pass. pydantic-ai
  2.51 added an ASCII-art Logfire banner on the first agent run; ko sets `PYDANTIC_AI_NO_BANNER`.
- **`--json` added where the output is data:** `fetch` (per-URL rows, failures included, so
  jaldi parses one array), `gmail view|thread|draft show` (whole bodies + account), `cal add`
  (the created event), `google accounts`. Left plain: commands whose output *is* a document
  (`doc`, `gdocs get`, `hf get`) or a single path/URL.

## 2026-09-29 — google: one way in (`ko google`), gmail goes thread-first

- **Why.** KO works across 3–5 Google accounts (own + one per client). Sign-in was copied into five
  groups (`gsheets/gdocs/cal/gmail/drive auth`), the default lived only in hand-edited config.toml,
  and gmail output never said which account it read.
- **`ko google auth|use|accounts|rename|logout`.** Per-service `auth`/`accounts` removed outright
  (KO: "one way to login"). Accounts are short tags. `use` writes `state/settings.json` — per machine,
  command-owned — so commands never rewrite the synced, hand-edited config.toml; config's
  `[google] account` stays as the fallback so other machines keep working.
- **Unknown tag = error, not a browser.** `-a sfll` used to open a consent flow and sign up a new
  account by accident; now it lists who is signed in.
- **Thread-first gmail.** Lists are threads (Gmail's own model; a lone email is a one-message thread).
  `draft reply <thread>` answers the latest message, as Gmail's Reply does — if that one is mine, it
  goes to my message's recipients. `--msg` picks another. The positional takes any message id too:
  Gmail's thread id is its first message's id, so a later id needs a threadId lookup. `brief` keeps
  the message-level `recent()`.
- **Calendar merges accounts.** Reads cover every signed-in OAuth account, deduped on (iCalUID,
  start) so a client invite on two accounts shows once. One dead account is a warning, not a failed
  agenda. `cal add`'s target is its own setting (`ko cal use`): changing the mail default must not
  move where events land. `brief` gathers today + unread per account. Network blips (SSL EOF seen
  live, twice in ten minutes) now die clean instead of a traceback — `NETWORK_ERRORS`, not all
  `OSError`, so a full disk mid-download isn't mislabeled.
- **Startup 1.74 s → 0.19 s.** Every group registers at import, so an eager `from . import llm`
  made `ko cal` pay for pydantic-ai, exa and the X SDK. `_cli_shared.lazy()` (stdlib
  LazyLoader) keeps `llm_mod.fn()` call sites unchanged; `llm`/`exa`/`x` import their SDK inside
  the function that uses it, because `--help` text reads their constants at import.
- **One error net, one service getter.** `_GoogleTyper` runs every Google command inside
  `_google_errors` (19 of 51 had none; 31 hand-written `with` blocks went). `google_auth.service(api)`
  replaced five identical getters. The five `_handle`s stay: each is a single `raise_for_status`
  call with its own error class and hint, so they're configuration, not duplication. `--json` errors gained
  `fix` (the command that resolves it); cf's launch post doesn't cover errors, and the field is
  the agent-CLI pattern the research pass found. `ko doctor` probes the network once and skips
  live checks offline (1.4 s, not a hang).

## 2026-09-10 — drive: folder mirror + push, and the Drive scope widens

- **Why now.** The ops session built `ne drive ls|pull` (one-way sync of a client folder into a
  gitignored `data/<slug>/`) and KO wanted the same in ko, plus write-back. ko's documented
  `drive.file` stance made that impossible: per-file scope can't list a folder ko didn't create.
- **Scope: `drive.file` → `drive.readonly` (read token) / `drive` (write token).** The blast-radius
  argument was real but the practical use is client folders; per-folder scoping is a
  service-account profile, which ko already has. Old tokens re-consent once — `_load_cached`
  checks for the Drive scope the way it already checked the write marker. Catch to remember:
  `drive` is a Google *restricted* scope — harmless in Testing/Internal, but publishing the
  External app with it means Google verification.
- **Manifest, not mtime.** ne stamps local mtime from `modifiedTime` and calls "unchanged" size +
  mtime ≥ remote. That can't distinguish "edited here after pull" from "both sides changed", so a
  push would clobber a remote edit. `.ko-drive.json` records per file the id, remote md5/modifiedTime
  and local md5/size as of the last sync: both sides compare to a common base. Binary files use
  Drive's free `md5Checksum`; exported Docs/Sheets/Slides have none (and no `headRevisionId`
  either — confirmed), so they fall back to `modifiedTime`. Local side: size+mtime fast path,
  hash only when mtime moved.
- **Refusals over guesses.** Both-sides-changed is a conflict: pull leaves it, push uploads
  nothing at all (all-or-nothing) — `--force` makes Drive win on pull, local on push. A file
  removed on Drive but still local is a push conflict too (else the next push resurrects it).
  Untracked local files that match Drive byte-for-byte are adopted; differing ones are conflicts.
  Never deletes on either side; exported natives never push (a docx re-import drops comments).
- **Gemini second opinion (design-level, triaged):** took — `/` in Drive names must not become a
  directory, duplicate names in one folder collapse to one path (first wins, twin reported),
  save the manifest in `finally` so a mid-run 403 leaves it consistent, refuse a folder arg that
  disagrees with the manifest, push confirms on a TTY like every outward command. Rejected —
  `version` over `modifiedTime` (it bumps on invisible server-side changes: noisier, not safer).
- Left out of v1: following shortcuts (listed as unsupported), local deletion propagating anywhere
  (a locally deleted file comes back on the next pull), concurrency on the folder walk.
- Offline suite: a fake `files().list()` + stubbed transfer helpers cover walk/pull/push
  classification (18 tests). Live: needs the re-consent first.

## 2026-09-11 — google auth: who am I, and no silent hangs

- **`accounts` like `gh auth status`.** Asked for after the drive work: `ko gmail accounts`
  showed `* work` and nothing else. Google's token JSON carries no address, so ko learns it
  once (Drive `about.get`, Gmail profile as fallback) using only the cached token and stashes
  it in the token file; one derived line describes the grant per API (read-only / read+write /
  missing / stale per-file Drive). Same renderer in every group's `accounts` and `ko doctor`.
  First run surfaced two facts: the only signed-in account is ko@khalido.dev (not the personal
  Gmail), and its grant is read-only across the board.
- **The read-only grant then explained a field bug** (everx session): `gdocs push` and
  `gmail draft new` "hung for minutes" from an agent. A write on a read-only token fell into
  the consent flow, which blocks on a browser callback nobody can click. Fixed at the one
  chokepoint, not per command: an *implicit* flow (a command found no usable token) refuses
  without `/dev/tty` — one line saying why (`read-only grant and this is a write`, `isn't
  signed in`, `pre-2026-09 token`, `expired token that couldn't refresh`) and the exact `ko
  gsheets [-a x] auth` to run — and with a terminal prints that reason before opening the
  browser. The `auth` command is `explicit` and always runs. `/dev/tty` rather than
  `stdin.isatty()`: a human piping markdown into `gdocs push -` still has a terminal; an
  agent's shell has none (ENXIO).
- **A bare `--account` shortcut was tried and dropped.** Typer 0.27 ignores `flag_value`, and
  Click's value-less option would swallow the next subcommand as the account name.
- **Global net in `main()`** for `AuthError`: 27 of 55 Google commands had no error wrapper, so
  the new clean refusal still arrived as a traceback from `gsheets set`. Every command now
  gets the one-liner. (Spotted in passing, not fixed: `gdocs push` on a Sheet id 400s with a
  traceback from `export_markdown` — the same missing wrapper for `HttpError`.)

## 2026-08-31 — deps: ko's own HTTP moved to httpx2 (rode pydantic-ai 2.32 → 2.36.0)

- **The upgrade flipped the board.** A routine `uv lock --upgrade` landed pydantic-ai-slim
  2.36.0, which migrated to **httpx2** (pydantic's kept-API fork of httpx). With the ecosystem
  already moving (OpenAI SDK 3.3 + Anthropic's SDK on httpx2, httpxyz folded in as "the blessed
  fork", upstream httpx dormant since 2024-12 with 1.0 built in a private repo), the wait-for-
  pydantic-ai trigger from that morning's research fired the same day.
- **Our code: `import httpx2 as httpx` everywhere (22 sites, src + tests).** Tests construct
  Response/Request and raise the exception classes our code catches — they must be the same
  package, so the swap covers both. Plain `httpx` stays a dep because exa-py, arxiv2markdown,
  mcp/fastmcp-slim, google-genai and pydantic-ai-harness pin it; both stacks ship, which is
  the fork's design. One behavioral delta accepted knowingly: **httpx2 verifies TLS against
  the OS trust store, not certifi** — live-smoked on a generic fetch, the reddit ladder
  end-to-end, and `ko billing` (Client + auth headers), all fine; a mirror failing OS-store
  verification just becomes a dead rung in the ladder.
- **2.36 break found by the regression guard, fixed in the test only:**
  `agent._instructions` entries are now `SourcedInstruction` wrappers (callables inside
  `.instruction`) — the preamble guard looks through the wrapper and still handles the
  pre-2.36 bare-callable shape, since the floor (`>=2.32`) admits both.
- Full suite 531 passed + ruff clean before and after; `ko llm` smoke through 2.36+httpx2.


## 2026-08-31 — reddit: the mirror became a ladder (safereddit → synth → Wayback)

- **The single mirror died** — reddit.synth.download 502s, which is what "I have trouble
  reading reddit pages" turned out to be. Re-probed every direct method against a live
  thread first, because the BROWSER bundle changed the board: www/api `.json` → 403 with
  AND without the bundle + a Chrome UA (this wall is endpoint/IP-shaped, not header-shaped
  — the drive.com.au lesson does not transfer); old.reddit → 302 login wall (`reason=lor2`,
  a logged-out rate limit); pullpush.io → 200 with zero data; r.jina.ai free → empty shell;
  Wayback → no old.reddit capture. Nothing direct works.
- **redlib is other people having solved it** — an open-source reddit frontend with public
  instances; a redlib URL is just a readable URL, so it's the same straight host swap the
  synth mirror already was. safereddit.com served the thread cleanly through trafilatura
  (post, selftext, comment authors + ages, ~9.3k tokens). Of 9 instances probed it was the
  only one alive — catsarch 403s our UA, perennialte is shut down (410), bloat.cat serves
  a challenge page, privacydev times out. Instance churn is THE failure mode.
- **So: `_REDDIT_MIRROR` (one host) → a try-in-order ladder** `safereddit.com →
  reddit.synth.download` (502 today, fine last month — kept second), first non-empty
  extract wins, Wayback of the ORIGINAL url after the whole ladder, then the loud error.
  Swappable without a release: `[fetch] reddit_mirrors = "h1,h2"` / `KO_REDDIT_MIRRORS`.
  Mirror requests now carry the BROWSER bundle (both live successes had it). Tests pin
  ladder order, the fall-through (200-but-unextractable first mirror), the config
  override, and wayback-of-original when everything's down.
- **Durable path registered, not built:** Reddit OAuth app "kotools"
  (developers.reddit.com/apps/kotools) — the answer when the ladder dies for good or
  search/listings/comment-trees are wanted. For plain reads the host swap is enough.


## 2026-08-19 — fetch: browser navigation headers, and the end of markdown negotiation

- **The 403 was about missing headers, not the User-Agent.** drive.com.au (Cloudflare) blocked
  `ko fetch` outright. Isolated it a header at a time on the live URL: our honest kotools UA
  plus the `Sec-Fetch-*` family and `Upgrade-Insecure-Requests` → 200; the same UA without them
  → 403; a **spoofed Chrome UA without them → still 403**, twice. So the wall keys on the
  absence of what a navigating browser sends, and claiming to be Chrome while sending nothing
  Chrome sends looks worse, not better. We keep the honest UA and just describe the request
  truthfully — it *is* a top-level document navigation. Free, instant, no new dependency, so
  it's the default rather than a fallback rung above Wayback.
- **Dropped `Accept: text/markdown`.** The premise was that agent-optimized servers hand back
  clean markdown. Measured across 6 sites: only 2 answer at all, and answering isn't
  extracting — Cloudflare's own blog is a wash (24k chars vs trafilatura's 19.7k) and
  drive.com.au is a whole-DOM dump, 31k tokens of nav, icons and a JSON-LD author blob against
  trafilatura's 4.6k of just the review. 6.6x the tokens for less of the article. The branch
  bought nothing measurable on the sites that hit it, so it's gone and every non-PDF page goes
  through trafilatura. Worth re-running as the practice matures — more sites will serve
  genuinely useful markdown — but today it's hit and miss, and the miss is expensive.
- **The ladder was misclassifying walls as dead links** — the real finding, surfaced by a
  second-opinion pass. `except httpx.HTTPError` sent *everything* to `_wayback` under a
  comment reading "the page is gone", but a 403 is the opposite of gone: the page is there
  and refusing us. The archive.today rung — JS-rendered capture, better on exactly this case
  — only fired on 200-with-empty-extraction. So 401/403/429 now route to `_paywall_fallback`
  (archive.today, then Wayback); 404/5xx/timeouts still go straight to Wayback. Strictly
  a superset of the old behaviour, and the documented successor for when the header bundle
  stops working.
- **Kept the markdown *response* pass-through.** Dropping the request header and dropping the
  response branch were one edit but two decisions; only the first was measured. A server can
  volunteer `text/markdown` unsolicited (llmstxt.org does), and trafilatura on a markdown body
  is length-dependent — the full 13.5k doc round-trips near-verbatim, but truncate it to 2.5k
  and `_extract` returns None, which would send a fine page down the paywall path.
- **What the bundle actually claims.** The first draft of this entry said we "don't lie about
  who we are" — true of the UA, false of `Sec-Fetch-User: ?1`, which asserts a click nobody
  made, and that turns out to be the one header you can't drop (three paired rounds:
  full set 200, minus that header 403, every time). The honest framing is that the wall asks
  whether the request carries the bundle a click-initiated top-level GET sends, not whether
  you're Chrome. Also noted as rot: `Sec-Fetch-Site: none` is replayed verbatim across
  redirects where a browser would flip it to same-origin/cross-site.
- Net on the URL that started this: 403 → 4,580 clean tokens. Three new tests cover the
  header bundle, the markdown pass-through, and refused-vs-gone; each was mutation-checked.

## 2026-08-10 — `--help` on a budget: one function, one line

- **The old principle caused the verbosity it was meant to prevent.** "Assume humans and
  agents skim `--help` and nothing else" reads as license to put *everything* in help, and
  `ko --help` had grown to 136 lines — past the point anyone skims it. Replaced the adjective
  with a budget, because a number is enforceable and "concise" isn't: a command docstring is
  one sentence plus one example, a flag is one line, and rationale/warts/measurements go to
  WORKLOG or `ko prompt` instead.
- **Visible aliases printed twice.** Stacked `@app.command()` registers one callback under
  two names, so the group listing rendered the whole docstring for each — `pdf`/`md-to-pdf`
  and `fetch`/`webfetch` burned ~14 lines carrying zero information, and `tt`/`todo` another
  five. Now the alias registers `hidden=True` and the primary's docstring names it
  (`Alias: \`ko webfetch\``); the alias still works when typed, it just stops competing for
  listing space. This walks back the 2026-07-28 "visible alias" call for `md-to-pdf` — the
  point was that an agent can *find* the ecosystem spelling, and one line saying so does that
  as well as a duplicate entry does. 136 → 103 lines.
- Same treatment on the `ko pdf` CLAUDE.md bullet (2,771 chars — the file's longest line),
  cutting the rationale that the 2026-07-28 entry below already records. CLAUDE.md loads into
  every session; the journal doesn't have to ride along.

## 2026-08-06 — Google service-account profiles + review-sweep fixes

- **SA profiles** — the deliberate exception to google_auth's "runs as you": `ko gsheets -a
  <name> auth --service-account <key.json>` copies the key to
  `~/.local/state/ko/google_sa_<name>.json` (0600, echoes only the client_email);
  `get_credentials` short-circuits to it, no browser/token. For automation and docs a human
  account can't hold — share the doc with the client_email. **State, not config**, though the
  first cut put it in config: config is the dotfile-synced dir, and unlike `google_client.json`
  (inert without a consent flow) an SA key is a standalone bearer credential — same class as the
  OAuth tokens already living in state. Written via `os.open(..., 0o600)`, since write-then-chmod
  leaves a secret world-readable for the length of the write.
  Drive calls now pass `supportsAllDrives` — but only on `files.*`: the discovery doc shows
  `export`/`comments`/`replies` have no such param, and googleapiclient rejects unknown kwargs.
- **Review sweep** (two fresh-context Opus reviewers over the recent llm/sum/fetch batch +
  pending pdf work): wikipedia routing is now host-parsed — the old `[a-z]{2,3}` regex captured
  the *tail* of long subdomains (`nds-nl` → the Dutch article, silently) and, unanchored,
  hijacked URLs merely containing a wikipedia link; mobile `en.m.` now routes. `ko sum`/`-f`'s
  URL heuristic requires a hostname shape, so a typo'd local path fails instantly instead of
  costing fetch+Wayback. `-f` content now really goes *before* the prompt (the docs said it,
  the code didn't). Smaller: decode errors exit 1 not 2, media URLs answering text/html fail
  loud, `-x` on an unclosed fence drops the opener, sum flushes each summary as computed,
  doctor shows `[llm] sum`, brand typos exit 2 listing `~/.config/ko/brands/`, and the pdf
  font scale is finished (code/TOC/lh-tag at 9pt under the 9.5pt body — output is no longer
  byte-identical with the ops script, which the 2026-07-28 entry claimed).
- **`ko websearch` / `ko webfetch`** — aliases (stacked `@app.command()`, one callback) for
  `ko exa search` / `ko fetch`. The whole ecosystem spells this capability WebSearch/web_search,
  and an agent arrives knowing that name; `exa` is right for the group, wrong as the only
  spelling. Aliases, not renames — the vendor name still tells you which index and whose bill.
- **The review round caught a bug I'd just added**: routing `.svg` off the multimodal path sent
  it to liteparse, which returns `''` for SVG — and an empty part is filtered out, so
  `ko llm -f diagram.svg` became a *paid call with the input silently missing*, the exact thing
  the fatal-on-unreadable rule exists to prevent. SVG now reads as text (it is text).
- **tests/conftest.py, first one in the repo** — chasing a hang found the suite could reach real
  Google OAuth, where `run_local_server()` blocks on a localhost socket forever: no failure, no
  name, just a dead run. Now `_run_flow` is stubbed to raise, which turned the hang into a named
  assertion in one run. It exposed the actual leak: `-a <name>` sets `KO_GOOGLE_ACCOUNT` in
  `os.environ` directly (right for a one-shot CLI), so one CliRunner invoke re-pointed every
  later test — including a live one — at the test account. Both that and the credential
  lru_caches are now isolated per test.

## 2026-07-28 — `ko pdf` (markdown → PDF), ported from ops

- **`ko pdf <file.md>`** — WeasyPrint renderer lifted from `ops/scripts/md_to_pdf.py`,
  CSS reused verbatim so output is byte-identical in text (verified by diffing a real
  4-page uts-tmos status doc rendered both ways). ko is the right home: it composes with
  `ko gmail draft new -a "$(ko pdf status.md)"`, which was the actual task that prompted it.
- **Fixed the pattern's two footguns rather than porting them.** The ops script needed
  `--brand path` on *every* call and printed a `yourbrand.dev` placeholder when you forgot
  — a trap documented in the tmos repo's own lab-doc skill. Here the brand resolves through
  ko's config chain (`--brand` > front-matter > `KO_BRAND` > `[pdf] brand`) and an
  unresolved one warns on stderr. Also dropped its hardcoded
  `h2#hosting-ownership { page-break-before }` rule — a per-document hack that broke
  silently whenever that heading was reworded — for a generic `<div class="page-break">`.
- **Left the resume stylesheet in ops.** ~90 lines of CSS for one document's layout isn't a
  generic renderer's job; `--bare` (typography only) + `--css FILE` (appended, so it wins)
  covers a bespoke look with the sheet living next to the CV. This split also made the CSS
  readable: BASE (typography) / DOC (numbering, letterhead, TOC, footer) / PAGE.
- **The native-deps problem, solved without asking the caller for anything.** WeasyPrint
  needs pango/cairo, which on macOS sit where dyld doesn't look, and dyld reads its search
  path at process *start* — so no in-process fix exists (ctypes preloading doesn't satisfy
  cffi's dlopen-by-leafname; tested). The ops script re-execs itself. Here the HTML is
  built in-process and handed to a short-lived child interpreter with
  `DYLD_FALLBACK_LIBRARY_PATH` set: one code path, no re-exec, ~0.35s, and no
  `export` line an agent could never add. `ko doctor` gained a row that says
  `brew install pango` when the libs are missing.
- Deps: weasyprint, pyyaml, mdit-py-plugins (footnotes), pygments. 26 tests, all offline
  except two end-to-end renders that skip if the native libs are absent — `build_html` is
  separated from the byte-writing precisely so the markup is testable without them.
- **Then reworked against Quarto's PDF docs + the WeasyPrint 69 notes** (both read, not
  skimmed):
  - **Named styles**, because "quickly make a PDF" and "client handover doc" want
    different furniture: `note` (default — typography + page footer), `report` (the ops
    look: letterhead, Contents, numbered sections), `bare`, plus any
    `~/.config/ko/pdf/<name>.css` layered on `note`. **Quarto's `toc` and
    `number-sections` are both opt-in**, which is the right call — a Contents block
    listing two headings is furniture, not navigation — so the default got lighter.
  - **Numbering is tied to the TOC** rather than separately switchable: the TOC prints
    "N." prefixes that must match the body's CSS counter, so splitting them is a way to
    render a document whose two halves disagree.
  - **Syntax highlighting** via pygments (`friendly` — light themes survive printing).
    Pandoc does 140 languages by default and we did none; the ops script even declared a
    pygments dep it never used. An unknown language falls back to a plain block.
  - **Tagged PDFs by default** (`pdf_tags=True`) — the structure a screen reader needs,
    which is most of what Quarto's accessibility section is about, and WeasyPrint 69
    specifically improved its validity. `--pdf-a` adds PDF/A-3b for archival (~8% bigger).
  - Named `ko pdf` with a visible `ko md-to-pdf` alias, following the house split where
    clarifying aliases (`ko todo`) show in help and terse shortcuts (`ko a`, `ko gd`) hide.
- **Then cut it back — seven flags to four.** Building the sample fixture was what exposed
  most of this; the rest was asking "did I add this because it was needed, or because I'd
  just read about it?"
  - `--pdf-a` (archival PDF/A-3b) and `--css` **gone**. The first was Quarto-envy for a
    property no ko document needs. The second was a second answer to "how do I add CSS"
    now that `~/.config/ko/pdf/<name>.css` exists — and a named style is reusable where a
    flag isn't. Tagged PDFs stay on: free, no surface.
  - `--toc/--no-toc` **gone** — wanting a Contents block means wanting the `report` look.
    `--letterhead/--no-letterhead` stays: rendering `report` *without* the letterhead is
    exactly how the tmos lab docs are produced, so it's a proven need rather than a
    symmetry.
  - Front-matter `brand:` and inline brand-key overrides **gone**. One identity, one
    brand.yml; `--brand` covers the rest.
  - `default_out`'s walk up to an enclosing `docs/` **gone**. It could write two levels
    from the source into a directory it created, and it was never exercised — the lab-doc
    skill passes `-o`. Now: a `pdf/` dir beside the input if one exists, else beside it.
  - **`linkify` and `typographer` were dead options** inherited from the ops script —
    both are silently inert on markdown-it's `commonmark` preset (verified, not assumed).
    Removed rather than switched on: typographer rewrites `--` to an en dash, and these
    documents are full of `--flags` in prose.
- **`docs/pdf-sample.md`** — one fixture exercising every element the renderer claims to
  handle (marks, nested lists, known + unknown code fences, tables, footnotes, a forced
  page break), rendered in every style by a parametrized test. A style that breaks on a
  table now fails there rather than in a document about to be sent.

## 2026-07-10/11 — money layer, refs, repo agent, memory (post-release arc)

- **First release cut**: v2026.7.9 tagged + GitHub release via the new `/release` skill
  (everx pattern + Keep a Changelog 2.0.0; CHANGELOG.md canonical). PyPI deferred until
  the trusted publisher is registered (user).
- **Money-first LLM layer**: `[llm] basic/medium/smart/ultra` tiers (deepseek-v4-flash /
  glm-5.2 / `~x-ai/grok-latest` / gpt-5.6-sol — priced via OR catalog); every LLM call
  prints a stderr cost note using **OpenRouter's actual billed cost** from
  provider_details (genai-prices estimate crashes on brand-new models — actuals aren't
  just better, they're the only reliable path); doctor live-checks the OR key via
  /credits ($ left + trend). Config: `config.setting()` chain, `[telemetry]` opt-in
  (pydantic-ai OTel → PostHog, off by default, GH #2 awaits the key flip), loud
  malformed-config.toml warning, doctor settings/dirs footer.
- **`ko refs`** (pull/setup/add/list — gitupdateall.py port; refs.txt machine list;
  doctor disk footprint, openclaw flagged at 1.9GB) and **`ko agent repo`** — the
  cheap repo-explorer (read-only files toolset confined to ~/code, refs/CLAUDE.md map
  injected per run, ~$0.001/question). Tools aligned to Claude Code priors (glob rename,
  grep limit/context/files_only — the model *invented* the limit param in traces).
- **The toolset eval loop became house method** (CLAUDE.md "Adding an agent" step 4):
  run the agent → subagent reads session traces → fresh adversarial review →
  prior-alignment check. Three passes on the files tools each caught what the others
  couldn't (10MB single-line read, broken-symlink crash, invented params).
- **Per-agent markdown memory** (docs/memory.md "v1 first", researched vs
  thinker/deepagents/hermes): `~/.local/state/ko/memory/<agent>/` workspaces
  (memory.md anchor + free-form notes; append/uniqueness-edit tools; pin marker) +
  shared `~/.config/ko/memory.md`. Live-verified cross-run recall ($0.0003). Fable
  review caught an APFS case bypass that clobbered the anchor + a subdir crash — both
  fixed with regressions. 309 tests passing (was 180 at the week's start).

## 2026-07-09 — strategic review sweep + `ko brief`/`ko yt`/sessions index

- **Full hands-on review** (4 Sonnet testers over every cluster + a researcher dogfooding ko + a Fable
  feedback pass). The tool held up; the fixes below came out of real invocations, not code reading.
- **Agent toolsets stop starving the library** (external feedback, verified + applied): `hn_top` +
  `hn_front_page` (new `hn.front_page()` via Algolia's `front_page` tag; CLI `ko hn top --now`),
  `hn_search` widened (since_months/by_date/min_comments), `exa_search` widened (domain/date filters).
  **Docstring-as-contract audit**: every toolset docstring now states its silent defaults (hn's 12-month
  window, exa's ~3000-char text cap, hf's coverage gap, papers_refs' 50-ref cap, arxiv's relevance sort) —
  an agent must never mistake a windowed empty result for "doesn't exist". `news` instructions rewritten.
- **Agent-contract fixes** (the 2026-07-03 pass, finished): Google `HttpError` net in `_google_errors`
  (gmail view/thread tracebacked on a bad id; raw `<HttpError …url…>` blobs leaked into --json errors) +
  applied to all gmail/cal/gsheets-write commands; `exa get` exits 1 when ALL urls fail; clean errors for
  `hn item`/`x user` bogus ids (raw httpx/requests leaks); `papers search ""` = usage error; `papers cites`
  validates W-ids (typo'd id looked like zero citations); `x lists --json` biggest-first; `hn search`
  no-results names the 12-month window; `ko logs` error field now captures `_die`'s code label (was always
  null); mcp inspect says "(HTML page, not an MCP endpoint?)" instead of quoting HTML; doctor lists
  gdocs/cal/gmail + mcp + billing (needs column folds, not truncates); cal clamps ongoing multi-day events
  to the queried window + flattens multi-line locations; `cal find --calendar`; gmail strips invisible
  ESP padding chars; Post/Story urls included in --json (@property ≠ asdict).
- **`ko yt <url|id>`** — youtube-transcript-api (free, keyless; manual subs preferred over auto);
  `--json` snippets, `-s` LLM summary; `ko <youtube-url>` now routes to the transcript (fails loud on
  no captions — the description page was a trap). Gemini video fallback deferred until it bites.
- **`ko brief`** — deterministic gather (cal + unread gmail + hn top + hf top, each best-effort) → one
  cheap-model synthesis; `--raw` skips the LLM. A scripted pipeline, NOT an agent loop (per ideas.md).
- **`ko agent sessions summarize`** — SQLite index at `~/.local/state/ko/ko.db` (rebuildable projection;
  JSON files stay source of truth): cheap-model structured output (title/takeaway/tags) over a
  **deterministic digest** — Q&A verbatim, tool calls compressed to one `[tool: name(args…) → return…]`
  line each, trim order never drops the first prompt or final answer. `sessions --tag/--search` filter.
- Research scan: `ko pwc` still wait-for-API-stability; publish already on Workers Static Assets
  (deprecation scare was a false alarm); agent-self-critique idea banked in ideas.md (build when
  summarize-review loop exists — which sessions summarize now starts). 240 tests passing (was 180).
- **Release machinery** (ported from everx-crm's `/release` skill, adapted): `.claude/skills/release/`
  + `CHANGELOG.md` (Keep a Changelog, canonical; GitHub release derived). CalVer **PEP 440-normalized**
  (`2026.7.9`, tag `v2026.7.9`) — diverges from everx's zero-padded form so tag == PyPI version ==
  `ko --version`. WORKLOG stays the dev journal; CHANGELOG is release-grained facts. PyPI publish
  slots in when the trusted-publisher action lands (tag push becomes the trigger, skill unchanged).

## 2026-07-06 — `ko prompt opencode` + skills investigation

- Added **`ko prompt opencode`** — driving OpenCode non-interactively (`opencode run "msg" -m provider/model
  -f file`, message-first) for second opinions, with a cheap/medium/hard model-tier table (grounded in the
  `/opencode` skill's model catalog + the CLI docs). Library now 8 briefs.
- Investigated adding a **`ko skill install`** tool (three Sonnet miners over active repos + a Fable review).
  **Verdict: don't build it.** The `ko prompt` parallel breaks — prompts are portable *opinions* (rightly
  centralized here); the high-value skills mined were *procedures bound to a specific codebase* (thinker's
  PIT invariants, nibbleedge's `ne` loop, ops' WORKLOG format). Centralizing + copying them creates two
  sources of truth that drift. So: **repo-scoped skills live in each repo's own `.claude/skills/` (under its
  git); global ones go straight to `~/.claude/skills/` (dotfile-synced). No distribution tooling.** If `ko
  skill` ever earns its keep it's as `ko skill new` (a frontmatter/description scaffolder — description
  quality was the miners' recurring failure), not an installer. Skill candidates + build order noted in docs/ideas.md.

## 2026-07-06 — four new `ko prompt` briefs

- Assessed the prompt library (Sonnet subagent mined ~25 project CLAUDE.md files) and added the
  four highest-recurrence "how I build X" gaps, each drafted by a subagent grounded in the real
  reference repos (no invented specifics — one hallucinated dep, `pydantic-ai-harness`, caught + fixed):
  - **`pydantic-ai-agent`** — toolsets/output-enums/sessions/sandbox (kotools agents + jabberwocky/sift).
    Fills the `building-pydantic-ai-agents` skill that thinker's CLAUDE.md references but never existed.
  - **`python-cli`** — Typer layout, output contract, config/dirs split, `_route` (kotools + `ne`).
  - **`sveltekit-embedded-ai`** — Vercel AI SDK v6, ToolLoopAgent, skills/scripts, croner (everx + chota-bot).
  - **`local-first-python-app`** — FastAPI + vendored htmx + LanceDB + PIT guards (thinker + jabberwocky).
  - Library now: 7 briefs. `ko prompt <name>` to load one into an agent.

## 2026-07-05 — `ko x` lists fixed (was fully broken) + read any public list

- Audit (Sonnet subagent) found `ko x lists` / `ko x <name>` were **dead on arrival** — three
  stacked bugs, all "the XDK returns untyped `data` as plain dicts, code used attribute access":
  1. `_user_id`: `resp.data.id` on a dict → crash (killed every list/name path).
  2. `my_lists`: `lst.id`/`lst.name` on dict items → crash.
  3. `my_lists`: a `followed_lists` **403** (gated separately by tier) killed the whole call →
     now per-endpoint resilient (degrades to `owned_lists`).
  All three routed through the existing `_field()` dict/object helper.
- **Read any public list by id/URL**: new `_resolve_list` accepts a bare list id or an
  `x.com/i/lists/<id>` URL (no owned/followed lookup) as well as a name — so `ko x list
  204975651`, `ko x <that-url>`, and `ko x ai` all work.
- **New `ko x user <@handle|url>`** — one user's timeline (goes back further than search's ~7-day
  window); `_parse_handle` accepts @name / bare / profile URL. **`ko x lists`** now shows each list's
  **description + member_count, biggest first** (via `list_fields`).
- **Search scoping + full-archive**: `ko x search --list <name|id|url>` scopes to a list (adds the
  `list:<id>` operator), and `--days >7` switches from the 7-day recent index to **full-archive**
  search (`search/all`, years back — both work on the current tier). So `ko x search "claude code"
  --list ai --days 90` works (verified). `from:<handle>` operator also scopes to one account.
- **Likes / bookmarks / home timeline / `get_me`: not available** — those need OAuth *user-context*
  (UserToken), not the app-only bearer (verified: `get_me` 403s, so the token can't self-identify).
  Smart default added: my handle resolves KO_X_HANDLE → **`[x] handle` in config.toml** → 'ko', so
  it's noted once (dotfile-syncable) rather than hardcoded. An OAuth login flow (deferred) would
  unlock all of the above — see docs/ideas.md.
- Post-review nits fixed: `my_lists` now only swallows a *followed_lists* failure (an owned_lists
  error surfaces); full-archive search notes when `--top` is ignored.
- **Cost model documented** (X went **pay-per-use** 2026-02: prepaid credits, ~$0.005/post read,
  $0.001 owned reads, 2M/mo cap) — in the module docstring, `_client` error, and CLAUDE.md, so a
  big `--n`, full-archive search, or tight loop is an informed choice. No tier upgrade needed for
  any of this. +4 offline tests. 180 passing.

## 2026-07-05 — paper-tool audit + research brief

- **Fixed a real `ko arxiv search` bug**: default was `sort=SubmittedDate`, which made the arxiv
  API return newest-overall and effectively *ignore the query* — a topical search came back junk
  (verified: "transformers" returned a probability-theory paper). Now **relevance-ranked by default**;
  `--recent` opts into newest-first for browsing a `cat:cs.LG`. `since_months` is a hard filter in
  relevance mode, an early-stop in recent mode. Added a `client_results` seam + 3 offline tests.
- **`ko papers` robustness**: retry/backoff on OpenAlex 429/5xx (hit live 503s twice while testing —
  they're frequent). Flagged the arxiv-orphan caveat in `cites` help + the agent tool (famous preprints
  merged into a published record lose their arXiv DOI → use the journal DOI or search→W-id).
- **Research agent upgraded**: added `papers_refs` + `papers_get` to the papers toolset (backward
  snowball + read-any-DOI / verify-a-citation), and rewrote the agent instructions to work like a
  researcher — seed → snowball cites/refs → triangulate ≥2 tools → judge by code+replication not
  citation count. Paired with a new **`ko prompt research-papers`** brief (ML/AI lens; built from a
  web scan of 2026 research practice — OpenAlex/S2/arXiv are the free composable APIs ko already wraps;
  Papers with Code is dead since 2024). 176 tests passing.

## 2026-07-03 (later) — deps + Fable-review fixes

- **Dep upgrade**: pydantic-ai-slim/pydantic-graph 2.0.0b7 → **2.4.0 stable** (dropped the beta-pin block + explicit pydantic-graph pin — transitive-only); exa-py 2.14→2.16, liteparse 2.1→2.4, openai/google-genai/mcp/typer bumps. Migrated `exa.py` off the deprecated `search_and_contents()` → `search(contents=…)`.
- **httpx2 decision: WAIT** (not migrating). pydantic-ai main (v2.4.0) still pins `httpx>=0.27`; a full migration lives only on the unmerged `origin/use-httpx2` branch. Migrating now would split httpx/httpx2 exception types across our `except` boundaries. Watch for that branch merging + `httpx2` in `pydantic_ai_slim/pyproject.toml`.
- **Fable multi-agent review → top findings fixed**:
  - **Agent contract honored**: wrapped the bare command bodies (`fetch`, `doc`, `llm`, `agent research/tv`, `tt`, `gsheets info/get`) in catch→`_die` so they emit a clean stderr line + right exit code instead of a raw traceback. `_die` now maps `code="usage"`→exit 2 (AGENTS.md). Shared `_google_errors` net catches GoogleError/AuthError/stray HttpError (400/429/5xx).
  - **Security**: `ko mcp servers --json` now redacts auth/token/key values (it prints env-expanded config → was leaking live secrets to stdout).
  - **Silent-wrong-answer bugs**: `ko cal` event sort now keys on a parsed aware datetime (was lexicographic on mixed-offset RFC3339 → mis-ordered cross-tz calendars); `parse_when("today"/"tomorrow")` uses the configured zone, not the host's.
  - **Silent truncation surfaced**: `hn item` reports the true comment total (note "showing N of M"); `exa get` notes URLs that returned no content.
  - **Smaller**: token files chmod 0600 (hold refresh tokens); `papers.py` DOI regex `[^\s?#]+` (matches fetch, drops utm junk); `x.py` guards a None `data` on unknown handle; `gdrive` escapes Drive-query name literals; `_try` re-raises programming errors instead of masking them as "source unavailable".
  - **Round 2 (more simple wins)**: `gsheets info/tabs/get` now actually accept a URL (applied `sheet_id()` — help claimed URL support, code didn't); `arxiv.fetch` surfaces arxiv2md's own error instead of a bare CalledProcessError; subprocess timeouts on `npm install` (5 min) + `wrangler deploy` (3 min) so an agent can't hang; atomic writes (temp + `os.replace`) for session files (rewritten every REPL turn) + the OpenRouter model cache; extracted the bare-arg dispatch into a pure, tested `_route()`. **+12 tests total → 172 passing** (incl. the previously-untested `_route`/`_cmd_label` — the privacy-label contract now has assertions).
  - **TSV integrity**: shared `_tsv_cell` sanitizer (tab→`\t`, newline→`\n`) applied to `gsheets get`/`find` output — a multi-line sheet cell no longer splits one logical row across two output lines; exa search titles collapse stray newlines too. +1 test → 173 passing.
  - Deferred (noted, not done): publish cluster (SPA-rewrite on `--md` rename, registry/takeover guards, JSONC regex), the duplicated httpx `_get` helpers, `--json` error shape across the remaining cal/gmail/gdocs commands, `gmail view/thread --json`. **lru_cache account key**: intentionally left — see below (a non-bug for the bash-driven CLI; only matters for in-process account switching).

## 2026-07-03

- **`ko papers` shipped** — cross-publisher literature scouting per `docs/papers-cli-design.md`
  (built as designed, same day the design settled):
  - `search|get|cites|refs|similar`; OpenAlex backbone (no key, `mailto` polite pool),
    S2 tldr/similar behind optional `S2_API_KEY` (keyless S2 429s immediately — degrades gracefully).
  - `get` = full text via the OA copy through the existing fetch/liteparse pipeline, else a
    metadata card (authors, journal, tldr, abstract reconstructed from `abstract_inverted_index`).
  - **DOI routing in `ko fetch`**: doi.org URLs resolve OpenAlex's `oa_url` (= Unpaywall data)
    before the publisher landing page — verified live on a Nature DOI that previously returned nothing.
  - Research agent gains `papers_search` + `papers_cites` (citation graph) in the papers toolset.
  - Zero new deps. ⚠️ live finding: some OpenAlex DOI records are bad merges (right abstract,
    wrong title/author — e.g. `10.1002/jemt.20118`); workaround is search-by-title → W-id.
  - **Post-ship (Sonnet-agent review): multi-candidate full-text chain.** `get` now walks
    every OA location (`best_oa_location`/`locations[].pdf_url`, direct PDFs first, landing
    page last) instead of OpenAlex's single `oa_url` pick — so a publisher bot-block (MDPI,
    Nature) falls through to a repository/arXiv/OSTI copy. `Work.full_text_urls` property.
    Considered but deferred per owner: EZproxy deep-link print (no uni login yet), `--scihub`
    opt-in (OA chain covers more than expected first).

## 2026-06-25

- **`ko publish` hardening + scaffold polish** (post-Opus-review on the `--hono` tier):
  - Fixed a real bug — `ko publish <hono-dir> --name foo` rewrote the worker's `wrangler.jsonc`
    with the *static* config, dropping `main`/`./public`/`KO_PIN` (gated site → public, served repo
    root). `deploy()` now routes to the hono config writer when the folder is a worker.
  - `run_worker_first` is now `bool(pin)` — required for a gated site (else `/README.md` bypasses
    the PIN), wasteful for an open one (assets serve from the edge).
  - **PIN rotation** `ko publish --pin new|<digits>`; gate cookie bumped 30→90 days.
  - **Scaffold styling**: static `style.css` now has a base element layer (so plain HTML looks
    good) + `.card`/`.pill` starters; heavy JS split into its own `app.js` module (mount `<div>` +
    `<script type=module>`); grey-text guard in the CLAUDE.md (keep prose ≥ zinc-400). Same
    component-split guidance for `--md`/`--hono`.
  - **Cached data endpoint** in the `--hono` scaffold: `/api/data` caches an upstream API at the
    edge (Cache API, lazy/access-driven, `DATA_TTL`) — no cron, no KV. Keys stay server-side.
  - **`ko publish preview [dir]`** — `wrangler dev` over real http (ES modules + `fetch()` work,
    unlike `file://`); runs the real worker for `--hono`.
  - **`.assetsignore`** for static/md/bare (assets dir is `.`) so the `.wrangler/` preview dir,
    `wrangler.jsonc` and `CLAUDE.md` aren't served at the site root.
  - Docs: Cloudflare setup-for-another-user (token template + DNS perm), preview/`file://` note,
    and `docs/publish-ai.md` capturing the (deferred) "simple `ask(prompt)` on a published site"
    plan — Workers AI (zero key) vs OpenRouter (secret-on-deploy).

## 2026-06-22

- **Renamed `ko-tools` → `kotools`** (folder + PyPI name; command stays `ko`; `kotools` is free on PyPI). Recreated the venv — the folder rename orphaned console-script shebangs.
- **Slimmed to `pydantic-ai-slim[google,openrouter]`** and dropped the global `prerelease = "allow"`: scoped prereleases to just the pydantic-ai v2 beta line (its sibling `pydantic-graph` referenced explicitly), so pydantic/mcp resolve to stable again. Loosened the beta pin to track new betas; upgraded all deps + bumped floors.
- **OpenRouter in `ko llm`** — `openrouter:` models aren't in pydantic-ai's static `known_model_names()`, so we fetch OR's public `/models` (no auth) and cache it (24h TTL) to feed `-m` autocomplete. New `ko models [--refresh]`.
- **`config.toml [keys]`** — API keys as a fallback to env (env wins), injected into the environment at startup; `ko doctor` now shows each key's source (env/config/missing) and lists all tools.
- **Live tests for exa/tv/x** (x behind `KO_LIVE_TESTS`, paid reads). The x live test caught a real bug — the XDK returns dicts not objects; fixed with a dict-or-object accessor. Found `TMDB_READ_ACCESS_TOKEN` isn't exported to subprocesses (config.toml fixes it).
- **Agent layer refactored to toolsets** — tools declared once as `FunctionToolset`s (`agents/_toolsets.py`: web/papers/news/tmdb), agents compose subsets (`research.py`, `tv.py`), shared run/stream/repl in `_shared.py`. v2 research (subagents on the refs): code factories beat YAML agent-spec (specs can't reference custom toolsets); capabilities deferred. Fixed `run_stream_sync` (not a context manager in v2); made tools resilient (one flaky source no longer aborts a run); per-agent models with a working `-m` (passed per-run, not baked in).
- **Sessions** (`sessions.py`) — every agent turn dumped to `~/.local/state/ko/sessions/<id>.json` (full trace via `ModelMessagesTypeAdapter`); `-r <id>` resumes, `ko agent sessions` lists. Flat files, no DB yet.
- Both agents live-verified (research across HF/arxiv/HN; tv on gemini-flash). README + CLAUDE.md updated.

## 2026-06-13

- **Adopted XDG-style dir split** (`src/ko/dirs.py`, researched against httpie/yt-dlp/llm/poetry): `~/.config/ko` = synced config, `~/.local/state/ko` = tokens + id caches (google token + x cache auto-migrate there — avoids llm's everything-in-one-synced-dir anti-pattern), `~/.cache/ko` = disposable. Env overrides on all three.
- **Shipped `ko doctor`** — rich table of every tool: what it does, what it needs (key/binary/auth), current status; plus the count of models `-m` can tab-complete given the keys in env.
- **Shipped `ko fetch`** — the long-designed universal URL → markdown: trafilatura for articles, arxiv links → arxiv2md, PDF links → ~/Downloads + liteparse, Wayback fallback for dead/empty pages. Bare `ko <url>` routes here. All four paths live-verified. (Wayback availability API quirk: rejects percent-encoded url= — query built by hand.) Then added archive.today for the paywall case: dead-link→Wayback, paywall→archive.today-then-Wayback, `--archive-is` to force; best-effort (datacenter IPs hit its CAPTCHA, residential works).
- **Shipped `ko llm`** — stdin-aware one-shot (no tools ever): `ko hn item 123 | ko llm "summarize"`. v2-pattern model-less Agent, default `google:gemini-3.5-flash`, `-m` tab-completes only models whose env key is set. Live-verified. Every Layer-1 command now pipes into analysis.
- **Shipped `ko tv`** — movie/TV quick check (rating, overview, regional watch providers, AU default), ported from my chota-bot TypeScript tool. TMDB v4 bearer token, free tier; providers data is JustWatch via TMDB. Live-verified.

## 2026-06-12

- **Shipped `ko x search|list|lists`** — X via the official XDK (tweepy rejected: unmaintained). `list <name>` reads my lists by name (the daily habit), name→id cached to spare rate limits; `ko x ai` bare shortcut via the main() dispatcher. Home timeline skipped (needs OAuth user-context, not app-only bearer). Live test pending a token in env.
- **Switched to pydantic-ai v2 (2.0.0b7)** before building the agent layer — v2 is harness-first with capabilities as the core primitive, which is exactly the ko ai design. Zero code changes needed (research agent + tests pass as-is); pinned exact beta, un-pin at stable v2.
- Pre-publish cleanup: GPL-3.0-or-later license, private references redacted, live arxiv test now opt-in (`KO_LIVE_TESTS=1`), PyPI urls + classifiers.
- Research day, findings in `docs/ideas.md`: HF papers coverage measured (complement to arxiv, not a mirror); paperswithcode.co turns out to have a full undocumented API (`/openapi.json`) → `ko pwc` candidate; Exa Monitors assessed (runs are pollable — no webhook infra needed for v1). Decided on two per-tool artifacts: `docs/<tool>.md` knowledge base (why this library, alternatives, pricing, experiments) and `skills/<name>/SKILL.md` agent-facing usage skills (agentskills.io format, wrappable as pydantic-ai Capabilities).

## 2026-06-11

- **Shipped `ko hf`** — Hugging Face paper pages: `top` (Daily Papers by upvotes), `search` (semantic), `info` (metadata + linked code/models/datasets), `get` (markdown). No auth. Same ids as arxiv, so it composes with `ko arxiv fetch`.
- **Shipped `ko hn`** — Hacker News via Algolia: `top` (hckrnews-style top-N by points), `search` (12-month default), `item` (comment tree as text). No auth.
- **Shipped `ko doc`** — PDF/Office/image → plain text via liteparse (local, no models), plus the bare-arg shortcut: `ko paper.pdf` routes to `doc`.
- First commits. Package renamed `ko-tools` (PyPI `ko` is squatted), command stays `ko`. Installed editable as a uv tool; fixed `arxiv2md` resolution (uv tool installs don't put dependency scripts on PATH — resolve from our own venv).
- Started `docs/ideas.md` as the single candidate list (backlog moved there from this file).

## 2026-04-24

- Drafted `docs/pydantic-ai.md` — agent plan. Picked pydantic-ai over Claude Agent SDK / smolagents / LangChain: model-agnostic, typed outputs, thin runtime. Sandbox deferred until we add a code-execution tool.

## 2026-04-22

- Scaffolded repo: Python 3.14, `uv`, `typer`, hatchling. Ported `exa` + `arxiv` from a private predecessor CLI; added `gsheets` + `google_auth` (OAuth installed-app flow, readonly scopes, token cached at `~/.config/ko/google_token.json`).
- Domain modules kept transport-agnostic (no printing, no file I/O) so a future MCP server imports them alongside `cli.py`; wiring stub in `src/ko/mcp_server.py`.
- MCP structured-output finding: FastMCP auto-serializes dataclasses to a full JSON schema, but per-field descriptions require pydantic `BaseModel` + `Field(description=...)` — migration deferred until we feel the pain.

## Open

- [ ] **kotools cloud backend (Cloudflare Worker + D1 + R2 on khalido.dev)** — store useful state in the cloud, not just locally: the publish registry (today `~/.local/state/ko/publish.json` → `ko publish list`), session summaries, agent memory. Local stays source-of-truth/cache; cloud is the sync + shared layer agents can read/write. Natural home for the `ko sessions summarize` index (D1 instead of local SQLite). This is also the worker that the publish tool's `--hono`/D1/R2 path would build on.
- [ ] **Cloudflare Sandbox for agent code execution** — <https://developers.cloudflare.com/sandbox/> — a sandboxed place for agents to run throwaway code without local blast radius (the "agent writes + runs a script" need). Pairs with the cloud backend.
- [x] **`ko sessions summarize` → SQLite** — SHIPPED 2026-07-09 as `ko agent sessions summarize` (see that entry). Next iteration: the banked agent-self-critique loop in ideas.md rides on this.
- [ ] **PyPI trusted publisher** — tag-push GitHub Action (`publish.yml`), OIDC, no long-lived tokens: https://docs.pypi.org/trusted-publishers/
- [ ] **MCP server (`ko mcp`)** — shared-core-functions approach: CLI and MCP both wrap the same module functions. stdio for local clients; HTTP on Railway later. Stub + notes in `src/ko/mcp_server.py`.

## 2026-11-15 — draft update keeps attachments, draft delete, decide --each

- **`draft update` re-attaches.** drafts.update replaces the whole MIME message, so ko downloads the old draft's attachments (messages.attachments.get on the draft's own message id, under the same token) and adds them back before `--attach` files. It used to refuse, with `--force` to drop them; `--force` stays hidden as the old name for `--drop-attachments`. Parts with `Content-Disposition: inline` (images the old html showed via `cid:`; Content-ID alone says nothing, since Gmail's UI gives regular attachments one too) are dropped and listed: a new body can't point at them, and turning them into attachments would surprise more than help. ko's own inline images have no filename and are rebuilt from `--md`.
- Live-checked on kd: a draft with a PDF, updated with `--md` and `--attach`, kept both; `draft delete` refused without a TTY, deleted with `--yes`.
- **`draft delete`** skips Trash (drafts.delete). The gate is `yes=True` in `gmail.delete_draft`; the CLI shows to/subject/attachments, confirms on a TTY, needs `--yes` otherwise.
- **`decide --each`**: explicit flag, not array detection (a question can be about the whole blob). One event loop, 8 calls in flight (asyncio.gather + Semaphore, `agent.run`). Threads came first and broke on gateway models: the cached gateway client's asyncio objects are bound to the loop that first used it (models.py), so 2 of 25 rows failed "bound to a different event loop"; Jev, on OpenRouter, hid it. Now 25 rows: Jev 2.6 s, gpt-6-luna 7 s, no errors. Each row is its compact JSON. A row that fails comes back as its error (Jev's ~1-in-3 "temporarily unavailable" days, per everx); a missing key or bad model raises once (`infer_model` up front — `-m basic` used to fail on every row). Text output is answer cells then a label (title/subject/name/id/url). `{row, decision}` JSON keeps one shape whether rows are objects or strings. 200-row `--yes` gate. `.json` joined the `-f` text suffixes; `ko decide -f rows.json` failed with "unsupported file format" before.

## 2026-11-16 — Batching decide rows into one Jev request: works up to ~20 rows

TypeSafe's API takes any number of named questions over one `state`, and pydantic-ai's DecisionModel makes each output field one question. So `{"items": rows}` as state with fields `row_i` = "About `items[i]`: <question>" judges every row in one request. Measured against `--each` (one call per row) on Jev 1.14, HN front-page titles:

| Rows per request | Question | Rows | Flips on clear-cut rows (per-row p ≤ 0.3 or ≥ 0.7) | Input tokens, batch vs per-row |
|---|---|---|---|---|
| 60 | "about a security breach?" | 60 | 10 of 58: Uber breach 0.49, Coles incident 0.37, a rocket failure 0.55 | 5.5k vs 20.5k |
| 20 | same | 3 × 20 | 0 of 58 | ~2.0k vs ~6.9k each |
| 25 | "about software or AI?" (easy) | 25 | 0 of 25 | 1.5k vs 7.7k |

Past ~20 rows the batched answers drift towards 0.5 and the clear-cut ones flip. At 20 they match per-row and cost about a quarter (Jev's ~300-token per-call overhead is paid once), in one round trip (0.6 s). "Would an AI engineer read this?" was mostly borderline both ways, so it told us little.

**Built (KO: "Yes, batch it").** `decide_each` sends yes/no questions on a decision model in batches of `EACH_BATCH = 20`, the batches concurrent under the same 8-call gate. Jev only (`jev`, `typesafe:`); other decision models aren't measured. A batch that fails, or comes back with a row missing or not a probability, is retried once after 1 s, then its rows are asked one call each with a stderr note, so a bad batch costs a retry, not 20 errors. Choice, score and tags stay one call per row: not measured batched, and their per-field schemas (anyOf consts) haven't been tried as many fields in one request. Live on the 60 titles: 0 of 57 clear-cut rows flipped, mean |diff| 0.04, 5.9k vs 20.4k input tokens; warm wall time 0.5 s batched vs 3.8 s per row (the first run pays ~8 s of client warm-up either way, which an early comparison charged to whichever ran first). Batches of 10 measured no better (6.6k tokens, same flips).

`ko llm`/`ko decide` stdin: couldn't reproduce the 2026-11-15 hang in the agent shell (stdin there is /dev/null). It's real for a pipe that stays open with nothing in it (`sleep 30 | ko decide x -f f`). Skipping stdin would drop a slow producer's text, so after a second of nothing ko notes on stderr how to close it, then keeps waiting.
