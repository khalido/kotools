# Changelog

All notable changes to `ko` (kotools) are documented in this file. It is the
canonical release record — GitHub release notes are drawn from it. WORKLOG.md is
the dev journal (why/decisions); this is what changed, release-grained.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/2.0.0/).
Versioning is [CalVer](https://calver.org/), PEP 440-normalized: `YYYY.M.D`
(tag `vYYYY.M.D`; a second release the same day appends `.1`). The version covers
the **CLI contract** (commands, flags, output shapes, exit codes — see AGENTS.md);
breaking changes to it carry a `**Breaking:**` marker inline under their type.
Cut a release with the repo's `/release` skill.

## [Unreleased]

### Added
- `ko x post <url>` (or `ko x <url>`) reads one X post in full, with what it quotes or replies to; `ko fetch <url>` does too. The author comes from X, never from the handle in the link. Up to 1.5 cents a post, or half a cent once its author is known.
- `ko papers` takes a free `OPENALEX_API_KEY` ($1 a day, about 1,000 searches; OpenAlex now allows about 100 without one). A spent budget or a bad key fails at once and says what to do.
- `ko papers search --semantic` finds papers by meaning: give it a plain question or a pasted abstract (at most 50 results, closest first).
- `ko papers get`, `cites` and `refs` mark retracted papers: the title starts with RETRACTED, and `--json` has `is_retracted`. When `get` or `ko fetch <doi>` returns the text, the notice is on stderr (`warning` in `ko fetch --json`). `search` leaves them out.
- `ko wa send <group> "@Name …"` tags people. The confirm step shows who; a name that matches nobody, or more than one person, stops the send and lists the choices (`--no-tags` sends the @ as plain text). A file's caption can't tag.
- `ko wa who <group>` lists a group's people and the @Name that tags each; `--phones` adds numbers.

### Changed
- `ko wa read` and `search` show tags by name (`@me` for you) instead of digits.
- `ko wa`: a reaction shows the message it's on, a message with no content here says so instead of printing a blank line, messages WhatsApp hasn't delivered to this device yet are no longer hidden, and removed reactions are left out. `ko wa get` says when WhatsApp has deleted a file.
- `ko gsheets get` takes several ranges or tabs and reads them in one call, each under a `==> range <==` line (`--json`: a list of `{range, rows}`). One range prints as before.
- `ko gsheets info` shows each tab's shape: grid size, hidden, frozen rows and columns, and how many merges, charts, tables, filters, protected or banded ranges and colour rules it has. `--json` keeps `tabs` and adds `details`.
- `ko papers search` matches titles, abstracts and keywords instead of full text, and includes conference papers, books, reports and theses: "attention is all you need" now finds the paper. `--type` takes the new types; `refs` covers the first 100 references (was 50).
- `ko arxiv search` and `info` take turns across all ko processes, 3 seconds apart as arXiv asks, and cache results for 6 hours. `-n` goes up to 1,000. Parallel agents no longer get HTTP 429s. `ko arxiv fetch` reads authors from the abstract page, not the API.
- `ko brief` reads unread mail from the last two days (it was the newest 10 of any age), grouped by thread and without promotions, knows the date, links what it recommends, and no longer adds advice of its own.
- `ko fetch` warns when a page is short (a landing page, or one that needs JavaScript) and lists the PDFs it links to (`warning` in `--json`); `ko papers get` skips such pages.
- **Breaking:** `ko publish rm` deletes only sites ko published from this machine; `--force` deletes any other Worker on the account.
- New `ko publish` sites on a custom domain no longer stay live on `*.workers.dev` too.

### Fixed
- `ko wa search` shows the newest matches. It showed wacli's most relevant ones sorted by date, so recent messages were often missing.
- `ko fetch` warns when the publisher marks an article as paid: you may have only the free preview (`warning` in `--json`). It used to return a paid Substack post's preview as if it were the whole post.
- `ko fetch` leaves out reader comments on Substack posts; they followed the post with nothing to mark them.
- `ko x` remembers author names for 30 days, so a list, search or timeline stops paying 1 cent per author on every read.
- `ko x -n 0` (or below) is an error; it used to buy 10 posts anyway.
- `ko x` showed 0 reposts on every post; it now shows the count, and its cost estimate includes authors, and posts X bills for but `-n` leaves out. Links are the real ones, not `t.co`, and `&amp;` reads as `&`.
- `ko x` gives up after 30 seconds without an answer (it waited for ever), and labels its errors: `not_found`, `upstream` or `network`.
- `ko fetch` on an X profile or list page fails and names the `ko x` command to use. It used to return X's "JavaScript is disabled" notice as the page.
- `ko fetch` of one URL gives the reason it failed as the error, in `--json` and `ko logs` too, instead of "no content returned".
- `ko hf top --date/--week/--month` returned today's list whatever the period.
- `ko fetch` treats OpenReview's browser check and ScienceDirect's error page as walls, not as the page.
- `ko publish`: the Cloudflare token and account id come from one source, never mixed. A corrupt `publish.json` is an error instead of an empty list.
- `ko doctor` says when `rm` and `list --cf` can't work (no token, or no account id).

### Removed
- `ko prompt publish`: it was out of date; `ko publish --help` is the guide.

## [2026.12.14] - 2026-12-14

Drive and Sheets for working with a lab (find, move, push one file, style, changes, comments), Exa-powered `ko flight` and `ko news`, and new readers: WhatsApp, Reddit, Polymarket, `llms.txt`, coding-agent usage.

### Added
- `ko drive find <name>` finds folders and files by name, with the folder each sits in. `ko drive ls <folder> -1` lists one level, subfolders included, and `root` means My Drive. `ko drive mv <item>... <folder>` moves files or folders, keeping ids and links; it confirms first, since a moved file takes on the new folder's sharing. `pull -n` shows the download size, and `ls --json` adds each file's real `name`.
- `ko drive push <file> <folder>` uploads one file, or replaces the file of that name in place (same id and link); the confirm shows its owner and last edit. Google files (Docs, Sheets, Slides…) are never overwritten, and neither is a file with another extension. `ko drive info <id>` gives a file's path, owner, last edit, link and who has access; `ko drive mkdir <name> [parent]` makes a folder or finds the one already there.
- `ko gsheets style <sheet> <tab>`: the house style for a table in one command: bold filled header (`--header N` for a header below a title), frozen to it, text wrapped, columns fitted to their text or set with `--widths 60,110,200`, and `--dropdown C=Open,Done` for a column's allowed values. `ko gsheets batch <sheet>` sends Sheets API `batchUpdate` requests as-is from stdin or a file, with `"sheetId": "Tab name"` allowed; a request that deletes needs `--yes`. `ko gsheets new --folder <id>` creates the sheet in that folder. `ko gsheets changes <sheet> --since 3d` lists who saved the sheet and when, with the cells each save changed (`Tab!B4: Open → Done`; an added or removed row is one line), from Drive's revision history; `--tab` for one tab.
- `ko gsheets comment <sheet> 'Lab!B4' "text" --assign ana@x.com` comments on a cell, assigned to someone so Google emails them (`+email` in the text mentions someone); `ko gsheets reply <sheet> <id> "text" --resolve` answers and closes a thread; `ko gsheets comments <sheet>` lists open threads with their tab and cell (`--resolved` for all).
- `ko news <topic>`: recent news, newest first, one line per article (date, outlet, headline) plus the key passage. `--days` sets the window (default 7). `ko exa search --help` now says search is live too: news within minutes, and structured pages for weather, transit, sports, markets and flights.
- `ko flight` runs on Exa's flight library ($0.001 a page). `ko flight EK414` shows every leg, gates, delays and the baggage belt; `ko flight SYD` is the departures board from 30 minutes ago to three hours ahead (`board --from 6-9 --arrivals` for other hours, another day, or arrivals); `ko flight trip SYD MEL --nonstop` lists the flights between two places, nonstops with fares. OAG is now the fallback for the card, used only when Exa fails and its key is set. **Breaking:** `ko flight --json` drops the top-level `departure`, `arrival` and `updated_at` (legs carry `departure` and `arrival`; `updated_at` is gone), adds `delay_min` and `codeshares`, and `source` is `exa` unless OAG answered.
- `ko hn item --chars N`: comments in rank order until N characters of comment text, whole comments only, so a summary job gets a predictable amount of thread.
- `ko wa` (alias `whatsapp`): WhatsApp through [wacli](https://wacli.sh), with ko as a linked device. `ko wa` lists chats; `ko wa <chat>...` reads one or more chats as one timeline; `--from <name>` reads one person across chats; `search` finds messages; `get` downloads a file, and `-t` turns a voice note into English text. `send` is opt-in and confirms first. `ko wa me` messages me, headed with the project and agent that sent it. Reads sync first when the archive is over 15 minutes old.
- `[commands] enabled = [...]` in `config.toml` registers just those commands (plus `doctor` and `logs`): the rest vanish from `ko --help` and `ko ai`'s tools, and calling one says it's turned off on this machine. An unknown name is an error at startup; `ko doctor` shows the list.
- `ko usage`: coding-agent subscriptions at a glance. Each vendor's limit meters (Claude, Antigravity, Copilot; every device): % a day that lasts to the reset against today's rate, and when you run out and how many days early, plus this Mac's agent calls, tokens and API-price cost: per agent today and this month, and a 7-day trend (split by agent in `--json`). Built on tokscale, run through `bunx`; vendor limits are asked at most every 15 minutes (`--refresh` asks now), and a vendor that stops answering keeps its last reading, marked cached. It also lists what's left on the pay-as-you-go balances `ko billing` reads (AI Gateway, OpenRouter), as `balances` in `--json`.
- `ko polymarket` (alias `ko odds`): prediction-market odds from Polymarket, no key. Bare shows what's trading now, keywords search (`ko polymarket australia election`), `topic australia elections` lists every open event with all those tags, `tags <word>` finds tag names, `show <url>` gives one event's markets. `--json` throughout.
- `ko llm --schema` now accepts an inline DSL (`--schema 'name, age int, bio: summary'`, or `'[title, speaker]'` to return a JSON array) or inline JSON object in addition to a `.json` file.
- Fuzzy `-m` model names (e.g. `-m glm`, `-m 'glm flash'`, `-m kimi`) and `[llm.aliases]` in `config.toml`: resolves to the newest matching Vercel AI Gateway language model and prints `[model: query → id]` on stderr. Bare `ko models <name>...` now routes to `ko models info <name>...`.
- `ko llm -f` tags each text input with `<input source="...">` (preserving filenames/URLs across multi-file prompts), reads common code/text files directly without liteparse, and walks local directories (`-f src/ko/` → `<file path="...">` blocks, skipping dotfiles/binaries).
- `ko nb ls|show|new|add|rename` (alias `notebook`): Gemini Notebook REST v1 client over the shared OAuth token (personal Gmail accounts only). Look up notebooks by title or ID; add public/YouTube URLs (deduped against existing `originalUrl`), local files up to 200 MiB via `UploadSource`, stdin (`-`) as Markdown, or walled URLs via `--fetch`; retries 429s with backoff and polls every 2s until `ACTIVE` or `FAILED`.
- `ko contacts <query>` and `ko contacts ls`: read-only Google Contacts search (with People API cache warm-up) and listing (`--other` includes/lists Other contacts via `contacts.other.readonly`), TSV or `--json`, no disk caching or LLM calls.
- `ko book "<title>"`: which book it is (Open Library) and its critical reviews (Exa); `ko tv "<title>" -r` adds critics' reviews to the movie/TV card, using TMDB's exact title and year.
- `ko movie <title>`: `ko tv` limited to films; `ko movie --now` lists what's in Australian cinemas. The TMDB token is also read from `TMDB_TOKEN`.
- `ko tv` / `ko movie` cards add the Australian classification, runtime, genres, director or creators, top cast, Australian cinema and digital release dates (or series status, seasons and next episode), and the official trailer. `[tmdb] my_providers` in config.toml lists your services first, marked ✓.
- `ko decide --each`: a piped JSON array is judged row by row; yes/no questions on Jev go 20 rows to a request (about a quarter of the tokens; clear-cut answers match one-at-a-time), other kinds one call per row. A row that fails gets an error and the rest carry on. Over 200 rows asks for `--yes`. A piped array without the flag is judged whole, with a note. TSV adds a `url` column when the rows have one.
- `ko gmail draft delete <id>`: shows the draft and confirms (`--yes` when not on a terminal); it skips Trash.
- `ko book` shows the book's description and subjects from Open Library. `ko ai` and `ko agent tv` gain critics' reviews, what's in cinemas, and books.
- `ko reddit search|thread` (bare `ko reddit <keywords>|<url>`): Reddit through its official app-only API (`REDDIT_CLIENT_ID` + `REDDIT_CLIENT_SECRET`); `ko fetch` and `ko ai` use it for Reddit too.
- `ko llms <site|pkg|owner/repo|dir>`: a target's `/llms.txt` (`--full`, `-g` to grep, `-l` for links); a directory probes every dependency.
- `ko pkg info owner/repo` looks up a GitHub repo; npm packages show dist-tags and peer dependencies, and the locked version is read from `pnpm-lock.yaml` and `bun.lock` too. `ko fetch` of a GitHub issue or PR gives its body and comments through the API.
- `ko arxiv info <id>`; `arxiv search --cat --since --long`; `arxiv fetch --sections 'Abstract,Method' --tree`. `ko papers search` gains `--since/--until`, `--sort`, `--oa`, `--type` and `--long`; `ko papers bib <ref>` prints BibTeX.
- `ko hf models [query]`: trending open-weight models (`-s`, `-a`, `-t`, `-L gguf|mlx`); `ko hf top --week/--month`. `ko hn search --comments|--show|--ask|-d`, `ko hn item --depth`.
- `ko exa search --days N --objective "<goal>"`; `ko x --long`, and long posts arrive whole; `ko mcp call --arg n:=10` passes typed arguments.
- `ko gmail thread` shows To and attachments and renders HTML-only mail as Markdown; `--md -` reads the body from stdin; `--account <tag>` works on every Google subcommand that calls Google, and so does `-a`, except on `gmail draft`, where `-a` is `--attach`; `ko cal add` and `ko tt` take `'2026-12-20 14:30'`.

### Changed
- `ko drive ls` and `pull` list subfolders in parallel and download eight files at a time: 41 files in 17 folders went from 8 s to 2.6 s to list and from 63 s to 11 s to download.
- **Breaking:** `ko exa search --json` (and `ko news --json`) drop `score`. Exa no longer sends it, so it was always 0.
- Google's libraries and liteparse load only when a command uses them, so the rest start faster (`ko hn --help` ~212 → ~143 ms on this Mac).
- `ko fetch` preserves code-block language hints (`class="language-*"`, `data-language`, `lang`) across highlighter cleanup so trafilatura 2.4 emits language-tagged fences (```` ```python ````); `ko ai` lazy-loads `ko.fetch` to skip trafilatura's ~78 ms import until `fetch_url` is called.
- `ko ai` is the one agent: it loads a research, code or what-to-watch how-to when a question needs one. `ko agent research|repo|tv` still work, as hidden aliases for `ko ai` (basic tier, so `-m smart` for the old research default); their memory moved into `ko ai`'s. Each run has a budget, $1 by default (`--budget`, `[agents] budget`): it winds down to an answer before going over. Tool results over 20k characters (whole papers) are saved to disk and read back in parts instead of being re-sent with every request; a smart research question went from $1.84-$3.72 to $0.71.
- `ko ai` catches a run that keeps repeating the same tool call, result or text, tells the model to change approach, and says so on stderr (`[note] loop: …`).
- **Breaking:** `ko gmail draft update` keeps the draft's attachments, and its `--force` flag is gone (it used to refuse, or drop them with `--force`); `--attach` adds files, `--drop-attachments` removes the old ones. Images shown inline by the old body are dropped and listed.
- Inline images in `ko gmail` `--md` drafts show at most 800px wide, and narrower to fit a phone, like Gmail's "Best fit"; an `<img>` that sets its own width or height is left alone.
- `ko gmail draft show` prints the body as Markdown, images in place, inline images counted apart from attachments (no more "noname"); it warns when an image only links to your Gmail, which recipients can't open.
- `ko llm` and `ko decide` say on stderr when stdin is an open pipe with nothing in it, instead of waiting silently.
- Telemetry (`[telemetry] enabled = true`) fails loud: without `POSTHOG_API_KEY` the first LLM call stops with a clean error instead of skipping silently. Tracing now starts at the first model call, so commands that never call a model never load OpenTelemetry. `ko doctor` shows the key source and whether content is sent; image and video parts are never exported.
- `ko exa search` shows each hit's highlights by default instead of a summary, sized by Exa with no cap (`--summary` for a blurb, about $0.001 a result extra); `--type lite` costs about half; each search and `ko exa get` prints its cost on stderr. The agents' `exa_search` asks for an `objective`, as Exa recommends.
- `ko --help` groups commands into panels. Bare shortcuts work with flags first (`ko hn --json 123`), and search queries take plain words, no quotes.
- **Breaking:** `ko fetch -o <file>` (and the other `-o` writers) print the written path on stdout.

### Fixed
- `ko fetch` no longer returns archive.today's captcha page as the article. It checks archive.today's capture list first, so "never captured" and "blocked" are told apart; a Wayback copy of a Cloudflare challenge is refused too.
- `ko llm -f` takes any audio format, WhatsApp's OGG voice notes included. Before, only WAV and MP3 got through, and Gemini refused even those.
- A closed stdout (`ko --help | head`, `ko gmail … | head`) exits 0 cleanly, instead of exiting 1 or being reported as a Google network error.
- Silenced `trafilatura`'s `urllib3` SOCKS `DependencyWarning` on stderr (caused by `trafilatura.downloads` importing `urllib3.contrib.socks` even though `ko` only uses `trafilatura.extract` and `httpx2`).
- Inline images in `ko gmail` `--md` drafts survive sending from Gmail's web UI. Without a filename and `X-Attachment-Id`, Gmail swapped each one for a link only the sender could open, so recipients saw broken images.
- `ko ai` in a terminal no longer stops at the model's first "let me check" line; piped, it prints the whole answer, not just the last message.
- `-m basic|medium|smart` works wherever `-m` does; it was passed through as a model name.
- `ko models info` lists an HN outage under unavailable instead of crashing.
- Smaller fixes: `ko gmail from "First Last"` quotes the name; `ko pdf` headings and TOC drop inline markup, and a leading comment or YAML block no longer hides the first heading; `ko contacts` with no match suggests `--other`; `ko publish up` warns when a PIN-gated site answers without the PIN challenge; `ko decide -f rows.json` no longer fails with "unsupported file format".

## [2026.11.13] - 2026-11-13

A flight lookup, inline images in Gmail drafts, a faster start, and clearer errors.

### Added
- `ko flight EK604 [date]`: a flight status card from OAG (airports, scheduled and estimated/actual times in each airport's local time, terminal, gate, codeshares and multi-leg flights). No date = the flight in progress or next to leave; `--json` for scripts. Needs `OAG_FLIGHT_INFO_KEY`, which `ko doctor` checks.
- `ko gmail draft --md` embeds local images (`![alt](shot.png)`, path relative to the .md file) inline in the mail; png, jpeg, gif and webp only, http(s) images stay remote.

### Changed
- Commands start about 80 ms faster (~212 → ~135 ms): HTTP clients, Google sign-in and the arxiv SDK load on first use.
- `ko pdf`, `ko publish` and `ko prompt` share one front-matter parser that keeps values exactly as written. A block that doesn't parse (an unquoted `: ` or ` #`, or a nested value) is skipped with a note naming the file and line, and the content still comes back. Windows line endings, a byte-order mark and list `tags:` now work.
- Packages only install once they're a day old (was 3 days); `ko pkg info` reports that floor. pydantic-ai is now at least 2.66, for its security fixes.

### Fixed
- A missing key or bad config exits as `code: "config"`, and a Google sign-in problem as `code: "auth"` with its `fix`, instead of a plain `error`; one that reaches the top level is one line, not a traceback. A bug in ko itself now shows a traceback.
- A Google command whose cached token won't do says the real reason (unreadable, read-only grant, no refresh token, refresh refused), not always "expired".
- `ko gmail` replies use the right account's address under `-a`, and sending a draft is refused outside the CLI too unless `allow_send` is on.
- Smaller fixes: `ko cal` and gmail thread lists note an empty `--json` result on stderr; `ko gdocs get -o` creates missing folders; `ko doctor --json` skips the live calls only the human report uses; `ko x` says when X bills more posts than the `-n` you asked for (minimum 10, or 5 for a user timeline); several `--json` outputs no longer crash on a date or path.

## [2026.11.7] - 2026-11-07

Model calls move to the Vercel AI Gateway, `ko doc` OCRs scans with a spend stop, and YouTube, Drive, PDF, decision model and package lookups arrive. The PyPI release 2026.7.27 crashed on startup; this one fixes it.

### Added
- `ko doc` reads scanned pages: pages that look image-based go to DeepSeek v4.1 Flash on the gateway. A job over 50 OCR pages or an estimated $0.25 at the high end stops with its cost (exit 2); `--yes` spends it (`[ocr] max_pages`, `max_usd`). `-e vision` (Apple, free) and `-e tesseract` are local, with no stop.
- `ko doc` also gains `<!-- page N -->` markers, `--md`, `--json`, `--deep` (docling for multi-column layouts and figures, `--describe` for Gemini captions), and reads `.docx` directly, no LibreOffice.
- `ko ocr serve`: liteparse's OCR server on 127.0.0.1:8828 for other projects (`--ocr-server-url`).
- `ko fetch` uses a page's own markdown version when it has one: the `<link rel="alternate" type="text/markdown">` it names, else `<page>.md`. Each answer is checked, and a bad one falls back to extraction. One extra request per page; the `<page>.md` guess is skipped for site roots, URLs with a query and file paths.
- `ko fetch --public-only`, for a URL you didn't choose: refuses local and private addresses on every redirect, skips the browser fallback and the cache, saves no PDF.
- `ko fetch --live-only`, for a link shared privately: if its site fails, the URL goes nowhere else, and a scanned PDF's pages aren't sent for OCR. `--timeout <s>` caps a URL, fallbacks included. `--json` rows gain `title`, and a failed row gains `code` (`blocked`, `not_found`, `network`, `not_public`, `timeout`, `error`).
- `ko fetch` takes several URLs, has `--json` and a 1-hour cache (`--fresh` skips it), and tries the browser, Exa and the archives in parallel when a page is walled. Wikipedia pages use the plain-text extract (about 4x fewer tokens).
- `ko sum <url|file>...` fetches and summarizes in one move, and reads stdin. `ko llm` gains `-f` (files, images, audio, video, URLs), `-x` (first code block) and `--schema <file.json>`.
- `ko decide "<question>"`: a decision model (Jev) gives a typed answer with probabilities: yes/no, `--choice`, `--score`, `--tags`; `-m` compares any `ko llm` model. Wording guide: `ko prompt decide`. `ko judge` is an alias.
- `ko models info <name>...` shows the newest matching gateway model: price, each host's speed, top HN threads. `ko pkg info <name>...` shows npm/PyPI latest and date (and what the 3-day floor picks), your locked version, advisories, stars, last push, release notes. Neither needs a key.
- `ko yt` is now a group; `ko yt <url>` is still the transcript. `info <url>...` gives metadata plus a transcript excerpt (`--full`), `channel` lists new uploads (`--since`, Shorts left out unless `--shorts`). `info` and `channel` need `GOOGLE_CLOUD_API_KEY`.
- `ko drive ls|pull|push`: mirror a Drive folder locally and push edits back in place (same file id, sharing kept). A `.ko-drive.json` manifest refuses both-sides-changed; nothing is deleted on either side.
- `ko google auth|use|accounts|rename|logout`: one sign-in for every Google command, with short account tags and `-a <tag>` on each. `accounts` and `ko doctor` show each account's address and what its grant can do; a command with no usable token fails in one line when there is no terminal. `auth --service-account key.json` signs in a service account.
- `ko cal` merges every signed-in account; `ko cal use` sets where `ko cal add` lands. `ko gmail` lists threads, and `draft reply` answers the latest message (`--msg` picks another).
- `ko gmail draft new|reply --attach`, `--md` tables, `--json` fields `labels` and `list_unsubscribe`; `draft send` refuses a body that says "attached" with no attachment (`--yes` overrides). `ko gdocs replace --all-tabs`.
- `ko pdf <file.md>` (alias `md-to-pdf`): markdown to a print-ready PDF with `--style note|report|bare`, `--letterhead`, `--brand`; prints only the path it wrote.
- `ko tt add|done|search` (alias `ko todo`): create and complete TickTick tasks; bare `ko tt` lists your lists.
- `ko exa search` gains `--type`, `--category`, `--max-age-hours`, `--highlights`. `ko prompt` gains `ko-cli`, `code-review` and `decide`, and resolves short names.
- `ko doctor` prints the versions it runs (ko, Python, pydantic-ai, mcp and the MCP spec) and checks pango for `ko pdf`; `ko billing` shows the key's own spend cap. Every command logs one wide event (`ko logs`).
- `ko publish` keeps a never-publish list at the top of the served folder's `.assetsignore` (dotfiles, `*.env`, keys, tooling, junk), refreshed on every deploy and preview. Your own lines below it win, so `!.env` publishes it.

### Changed
- **Breaking:** `ko` requires Python 3.15.
- **Breaking:** every LLM call goes through the Vercel AI Gateway (`VERCEL_AI_GATEWAY_API_KEY`). Tiers are re-cut by price: basic `deepseek-v4.1-flash`, medium `gpt-6.1-terra`, smart `kimi-k3.1-pro`; the `ultra` tier is gone. `ko ai` runs on basic (`-m` for hard questions). `ko decide` keeps `OPENROUTER_API_KEY`; `ko llm -m jev` points to `ko decide`.
- **Breaking:** `ko doc` no longer OCRs every page with Tesseract. It OCRs only pages that look image-based, through the paid DeepSeek default above; `--no-ocr` still skips OCR and the new `--ocr` forces every page. Over the spend stop, `ko fetch` and `ko llm -f` keep the text layers and note what wasn't read.
- **Breaking:** the Drive OAuth scope widens from `drive.file` to `drive.readonly` (read token) / `drive` (write token). Existing tokens re-consent once; `ko gdocs get` and `comments` now work on docs ko didn't create. Sign-in also requests `youtube.readonly`; old tokens keep working.
- **Breaking:** `ko hn search --since <months>` is now `-y/--years` (default 1, `-y 0` = all time). Search ranks title matches with 20+ points by points.
- **Breaking:** `ko gdocs replace` and `append` on a multi-tab doc refuse without `--tab` (or `--all-tabs` on replace). `ko cal --json` times are in the configured timezone with an offset.
- **Breaking:** `ko yt -s` now has Gemini watch the video (3.8 Flash on the gateway, about $0.09 to $0.15 each; cached, `--refresh`) instead of summarising the transcript, free tier first when `GEMINI_FREE_API_KEY` is set.
- `ko mcp` runs on pydantic-ai's MCP client and probes the 2026-07-28 spec (`server/discover`, then `initialize`).
- `ko publish` sites use Tailwind 4 and current CDN versions; `--pin` and `--name` edit `wrangler.jsonc` in place, keeping bindings and comments.

### Fixed
- The PyPI release 2026.7.27 crashed on startup: `uv tool install` ignores the lock and picked up `mcp` 2.x, which removed an import. `ko mcp` no longer imports it; CI now installs the built wheel before publishing and reinstalls from PyPI weekly.
- `ko x search|list|user` failed before sending a request once `xdk` renamed `tweet_fields` to `post_fields`.
- `ko ai` and `ko agent` are told to wrap up three requests before their request limit and answer from what they found; before, hitting the limit failed the run with nothing to show.
- `ko fetch` keeps code blocks on docs pages (uv, Python and Svelte docs lost theirs). Extraction still loses code inside tab widgets on a site with no markdown version.
- `ko publish`: Chart.js scripts now run in the `--md` shell, and `ko publish rm` validates names instead of deleting on an empty or path-like one.
- `ko hn`: `-c` was ignored under the date window; comments follow HN's ranking, not oldest-first; `top --now` uses HN's real front-page order; `item` takes a pasted URL.
- `ko cal` agenda starts at the start of today, shows 7 day headers for 7 days, and reads a one-day all-day event as one day.
- Smaller fixes: `ko fetch` treats a bot-check page as a wall, rejects a reddit thread from the wrong subreddit and takes arXiv authors from the API; `ko doc` no longer stops silently at 1,000 pages and keeps `.docx` list numbers and field text; `ko llm` raises on cut-off output; `ko gdocs push` rejects a missing file or empty Markdown (exit 2); `ko pkg info` survives a repo deps.dev doesn't know; `--help` shows `[bracketed]` text.

### Removed
- **Breaking:** `ko gsheets|gdocs|cal|gmail auth` and `accounts`; use `ko google`.

### Security
- `ko publish` PIN gate: a correct PIN redirected to the path alone, dropping the query string, and a path of `//evil.com` made it an open redirect. It now sends a `303` to the full same-site URL (GitHub issue #3).
- `ko publish` md and static sites could serve `.env` and `.git/config`; the never-publish list above keeps them out.

## [2026.7.27] - 2026-07-27

The Google-suite-goes-read-write release: Sheets tab ops + print-to-PDF, draft-first
Gmail, per-tab Docs — plus per-agent memory for `tv` and `llms.txt` on published sites.

### Added

- `ko agent tv` now keeps its own markdown memory (like ai/research/repo) — it
  remembers what it already recommended and your reactions, so repeat runs stop
  re-pitching the same titles and lean toward what you liked.
- Every agent now gets a shared preamble in its instructions: today's date (in the
  `[cal] timezone`), what a ko agent is, and terminal-brevity guidance — computed
  per run, so agents stop guessing the date when stamping memory entries.
- `ko publish rm <name|dir>` — delete a published site from Cloudflare (its custom
  domain + DNS record detach with it) and forget it locally; TTY confirm, `--yes`
  when scripted.
- `ko publish list --cf` — reconcile against the Cloudflare account: appends Workers
  published elsewhere (custom domains resolved). The TSV also gains a last-published
  column.
- `--md`/`--hono` sites generate an agent-facing `llms.txt` on every publish (llmstxt.org
  shape) from the pages' front matter (`title:`/`description:`/`tags:`) or H1 + first
  paragraph; sites of ≤2 pages inline their truncated content so one fetch reads the
  whole site. A hand-authored `llms.txt` (marker line removed) is never touched; the
  md shell now strips front matter before rendering.
- `ko gsheets dup-tab|delete-tab|insert-rows|insert-cols|replace` — tab & bulk ops:
  `dup-tab` clones a tab with formatting/formulas intact (the new-invoice move),
  `insert-rows`/`insert-cols` inherit formatting from the neighbour (`--no-inherit`
  for blank), `replace` = find&replace scoped `--tab` (or explicit `--all-tabs`),
  `delete-tab` verifies the tab exists then confirms (`--yes` when piped).
- `ko gsheets pdf <sheet> [tab] [-o out]` — print-ready PDF via the sheet's export
  endpoint (A4 portrait, fit-to-width; `--size`/`--landscape`/`--gridlines`); the
  existing OAuth token works, no new scope.
- `ko gmail attach <id> [n] [-o DIR]` — list attachments (TSV/`--json`) and download
  (never overwrites — appends `-1`, `-2`, …) under the existing readonly scope;
  pairs with `ko doc <file>` for stuck client PDFs.
- `ko gmail draft new|reply|list|show|update|send` — draft-first mail (needs
  `gmail.compose`: `ko gmail auth --logout` then `auth`, once per account). Replies
  thread correctly (threadId + In-Reply-To/References + `Re:`); `--all` = reply-all,
  `--cc` adds extras; `--md` = markdown body → multipart/alternative; `update`
  preserves to/cc/bcc/subject/threading for anything not overridden (`--to`/`--cc`
  repair a recipient list) and refuses to drop attachments unless `--force`.
  **Sending is opt-in**: `draft send` refuses unless `[gmail] allow_send = true` /
  `KO_GMAIL_SEND=1`, then confirms with the full recipient list — agents draft,
  a human sends from Gmail.
- Gmail reads now show Cc (and drafts' Bcc) everywhere: `view`, `thread`,
  `draft show|list`, every `--json`, and the send confirmation.
- `ko gdocs tabs` / `add-tab <title>` / `--tab <title|tabId>` on `get`/`replace`/
  `append` — per-tab Docs ops (per-client shared docs keep one tab each);
  `replace --tab` refuses if it would orphan an open comment's quoted anchor
  (`--force` overrides); `push` stays whole-doc (Drive's markdown import can't
  target a tab).

### Fixed

- `--json` errors from bare `ko cal`, `cal day|find|cals`, and `gdocs comments` now
  emit the documented `{error, code}` object instead of plain text.
- `ko gmail draft list` crashed on every call — `drafts.get` rejects the
  `metadataHeaders` param (a `messages.get`-only filter).
- `ko gsheets pdf` filenames no longer break when a tab title contains `/`.

### Removed

- Unused `gdocs.get_text` / `gdocs.create_doc` library functions — superseded by the
  Drive markdown export/push paths (`ko gdocs get`/`push`).

## [2026.7.14] - 2026-07-14

The money-and-agents release: model tiers with per-call cost notes, agents that
remember between runs, and releases that publish themselves to PyPI.

### Added

- **PyPI publishing**: a tag push now builds and publishes `kotools` via GitHub
  OIDC trusted publishing (`.github/workflows/publish.yml`, no tokens) — this
  release is the first through the pipeline; `uv tool install kotools` from
  here on.
- `ko ai "<prompt>"` — the default agent: every toolset (web, papers, HN,
  movies, read-only ~/code files) plus its own memory; medium-tier model,
  hard-capped at 30 model requests per run. One-shot or REPL.
- `ko agent repo` — repo-explorer agent: "how does repo X do Y" over `~/code`
  (read-only by construction; ripgrep search; knows the refs/CLAUDE.md map;
  cites file:line; basic tier — under a cent a run).
- Agent memory: research + repo agents keep a per-agent markdown workspace
  (`memory.md` anchor injected each run + free-form notes; append/edit tools
  with a uniqueness guard), plus a shared hand-edited `~/.config/ko/memory.md`
  injected into every memory-carrying agent (research, repo, ai). A fresh run
  recalls what a prior run saved. Hardened after a trace-eval + review pass:
  huge/minified files can't blow the context, broken symlinks and rg timeouts
  degrade cleanly, and `grep` grew the `limit` param the model reached for.
- Model tiers: `[llm] basic/medium/smart/ultra` in config.toml (`llm.model_for`) —
  basic (deepseek-v4-flash) drives llm/tv/brief/summarize defaults, smart
  (`~x-ai/grok-latest`) the research agent, ultra (gpt-5.6-sol) is reserved for
  high-stakes calls. **Changed**: the everyday default moves from gemini-flash
  direct to DeepSeek via OpenRouter — one prepaid pool, visible in `ko billing`.
- LLM calls report their cost on stderr — `[model · 66→21 tok · $0.0012]` —
  using OpenRouter's *actual* billed cost when available (genai-prices estimate,
  marked `~`, otherwise). Covers `ko llm`, agents, `ko brief`, `yt -s`; `sessions
  summarize` totals its spend.
- `ko refs` — manage the `~/code/refs` reference-repo folder: bare = parallel
  `--ff-only` pull of all clones (only moved HEADs printed), `setup` bootstraps
  the baked list + `~/.config/ko/refs.txt` on any machine, `add <url>` clones and
  remembers, `list` = TSV. `ko doctor` shows the folder's disk footprint and
  flags clones over 500MB.
- Opt-in LLM telemetry: `[telemetry] enabled = true` + `POSTHOG_API_KEY` sends
  provider-agnostic traces (model/tokens/cost) to PostHog via pydantic-ai OTel
  instrumentation; off by default, metadata-only unless `include_content = true`.
- `[llm] model` and `[agents] model` in config.toml — the default model now has
  a config home (env var still wins); `ko doctor` gains an effective-settings
  footer (each value's source: env/config/default, plus the three dirs) and
  live-checks the OpenRouter key via `/credits` — proves it works and shows
  credits left, without spending tokens.

### Fixed

- A malformed `config.toml` now warns loudly (every command + doctor) instead of
  silently ignoring all keys and settings; README documents the three dirs.

## [2026.7.9] - 2026-07-09

First tagged release — everything since the repo started (2026-04). `ko` is an
opinionated personal CLI of thin SDK wrappers, built to be driven by humans and
AI agents over bash: `--help` is the contract, stdout is data, exit codes mean
things, `--json` where structure matters.

### Added

- **Read anything**: `ko fetch <url>` — articles, PDFs, arxiv, YouTube, DOIs →
  markdown, with Wayback/archive.today fallbacks (bare `ko <url>` routes here);
  `ko doc <file>` — PDF/Office/image → text, local; `ko yt <url>` — transcripts,
  `-s` summarizes.
- **Papers**: `ko papers` — cross-publisher search + citation graph via OpenAlex
  (`search|get|cites|refs|similar`, no key); `ko arxiv` — relevance-ranked search
  + paper → markdown via arxiv2md; `ko hf` — HF Daily Papers.
- **News & social**: `ko hn` — `top` (incl. `--now` live front page), `search`,
  `item` comment trees; `ko x` — search (incl. full-archive), lists by
  name/id/URL, user timelines; `ko tt` — TickTick lists, read-only.
- **Google** (one OAuth token, multi-account): `ko gsheets` read & write with a
  clobber guard; `ko gdocs` Markdown ↔ Docs + comments; `ko cal` agenda/find/add;
  `ko gmail` read-only search/view/thread.
- **AI**: `ko llm` — one-shot, stdin-aware, `-m` any model whose provider key is
  set; `ko agent research|tv` — pydantic-ai agents with saved, resumable
  sessions; `ko agent sessions` — listing with `--tag`/`--search` filters over an
  LLM-built SQLite index (`sessions summarize`); `ko brief` — morning brief;
  `ko prompt` — kickoff briefs; `ko mcp` — inspect/call/overview/auth-info for
  MCP servers.
- **Publish**: `ko publish` — folder → Cloudflare static site (scaffolds,
  optional PIN gate, custom domains).
- **Meta**: `ko doctor` setup status; `ko billing` OpenRouter credits; `ko logs`
  local command log (no args/secrets); `ko tv` ratings + where to stream.
- **Agent contract** (AGENTS.md): stdout=data / stderr=notes, exit 0/1/2,
  `--json` errors as `{error, code}`, bare-arg shortcuts.

[Unreleased]: https://github.com/khalido/kotools/compare/v2026.12.14...HEAD
[2026.12.14]: https://github.com/khalido/kotools/compare/v2026.11.13...v2026.12.14
[2026.11.13]: https://github.com/khalido/kotools/compare/v2026.11.7...v2026.11.13
[2026.11.7]: https://github.com/khalido/kotools/compare/v2026.7.27...v2026.11.7
[2026.7.27]: https://github.com/khalido/kotools/compare/v2026.7.14...v2026.7.27
[2026.7.14]: https://github.com/khalido/kotools/compare/v2026.7.9...v2026.7.14
[2026.7.9]: https://github.com/khalido/kotools/releases/tag/v2026.7.9

