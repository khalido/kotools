"""AI/meta/tools cluster CLI commands: llm, models, prompt, agent, mcp, publish, tt."""

from __future__ import annotations

import json
import mimetypes
import os
import re
import sys
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path

import typer

from ._cli_shared import (
    _BUGS,
    PANEL_AI,
    PANEL_EVERYDAY,
    PANEL_META,
    _big,
    _clip,
    _die,
    _emit_json,
    _link,
    _NetTyper,
    _no_results,
    _reject_group_flags,
    _table,
    _tsv_cell,
    app,
    lazy,
)

billing_mod = lazy("billing")
brief_mod = lazy("brief")
llm_mod = lazy("llm")
models_mod = lazy("models")
mcp_client_mod = lazy("mcp_client")
prompt_mod = lazy("prompt")
publish_mod = lazy("publish")
ticktick_mod = lazy("ticktick")
usage_mod = lazy("usage")
agents = lazy("agents")  # pydantic-ai + every toolset: the bulk of the old startup


def _available_models() -> list[str]:
    """Lazy autocompletion wrapper so `models_mod` never loads at CLI startup."""
    return models_mod.available_models()


# --- sub-apps ---

mcp_app = _NetTyper(
    help="Inspect/call MCP servers by name or url (ko is itself an MCP client). "
    "`ko mcp inspect <name|url>` · `call` · `servers`. Names from ~/.config/ko/mcp.json.",
    no_args_is_help=True,
)
app.add_typer(
    mcp_app,
    name="mcp",
    short_help="Inspect, call, and audit MCP servers (mcp.json or URL).",
    rich_help_panel=PANEL_AI,
)

tt_app = _NetTyper(
    help=(
        "TickTick lists/tasks (TICKTICK_API_KEY). Read: `lists`, `items <list>`, `search`; "
        "write: `add`, `done`. Bare `ko tt` lists your lists. Alias: `ko todo`."
    ),
)
app.add_typer(
    tt_app,
    name="tt",
    short_help="TickTick task lists: browse, add, complete, search (alias: ko todo).",
    rich_help_panel=PANEL_EVERYDAY,
)
app.add_typer(tt_app, name="todo", hidden=True)  # the name I reach for; `tt` carries the help

publish_app = _NetTyper(
    help=(
        "Publish a folder to Cloudflare; re-publishing overwrites the same URL. "
        "Two steps: scaffold a site, then deploy it.\n\n"
        "Scaffold pathways (`ko publish new <dir> \\[flag]`) — each drops a CLAUDE.md with how-to:\n\n"
        "• (default) static HTML page — Tailwind + Alpine, no build.\n\n"
        "• --md   markdown doc site — write .md (README is the hub); raw HTML/SVG + Tailwind + "
        "Alpine render inline for custom visuals; TOC, syntax highlighting, print/PDF.\n\n"
        "• --bare  just a CLAUDE.md — the agent builds from scratch.\n\n"
        "• --hono  a Hono worker — API routes, D1/R2, server-side code; add --pin to gate it "
        "behind a 6-digit PIN.\n\n"
        "Preview: `ko publish preview <dir>` → wrangler dev at http://localhost:8787 (real http, "
        "so ES modules + fetch work; view it as you build).\n\n"
        "Deploy: `ko publish <dir>` → <name>.khalido.dev (`--name` to set it, `--force` to take "
        "over an existing name). Needs wrangler (`npm install`) + KO_CLOUDFLARE_API_TOKEN."
    ),
    no_args_is_help=True,
)
app.add_typer(
    publish_app,
    name="publish",
    short_help="Deploy static sites or Markdown docs to Cloudflare Workers.",
    rich_help_panel=PANEL_EVERYDAY,
)

agent_app = _NetTyper(help="Saved `ko ai` sessions (`sessions`).", no_args_is_help=True)
app.add_typer(
    agent_app,
    name="agent",
    short_help="Saved ko ai sessions (list, search, summarize).",
    rich_help_panel=PANEL_AI,
)
app.add_typer(agent_app, name="a", hidden=True)  # shortcut: `ko a sessions`


# --- llm commands ---


def _media_type(inp: str) -> str | None:
    """image/audio/video mime type guessed from the filename/URL, else None (text pipeline).

    PDFs/Office deliberately stay on the text path (doc.parse reads text layers for free, OCRs
    scanned pages, and works with non-vision models); only media with no useful local text form attaches as binary."""
    mt, _ = mimetypes.guess_type(inp.split("?", 1)[0].split("#", 1)[0])
    if mt == "image/svg+xml":
        return None  # SVG is text — _gather reads it directly; vision models mostly reject it
    return mt if mt and mt.startswith(("image/", "audio/", "video/")) else None


def _read_media(inp: str, guessed: str) -> tuple[bytes, str, str]:
    """One media input -> (bytes, media_type, label). Local file or downloaded URL —
    downloading ourselves (vs pydantic-ai's *Url parts, where the provider fetches)
    works uniformly across providers and lets the dispatch line show a real size."""
    p = Path(inp).expanduser()
    if p.is_file():
        return p.read_bytes(), guessed, p.name
    if inp.startswith(("http://", "https://")):
        import httpx2 as httpx

        r = httpx.get(inp, timeout=30, follow_redirects=True)
        r.raise_for_status()
        ct = r.headers.get("content-type", "").split(";")[0].strip()
        if ct.startswith(("image/", "audio/", "video/")):
            mt = ct  # the server knows better than the extension guess
        elif ct in ("", "application/octet-stream", "binary/octet-stream"):
            mt = guessed  # server said nothing useful — the extension guess stands
        else:
            # A .png URL answering text/html is a login wall or error page — attaching it as
            # an "image" sends garbage to the model; fail loud instead.
            raise RuntimeError(f"expected {guessed} but the server sent {ct or 'no content-type'}")
        return r.content, mt, inp.rsplit("/", 1)[-1] or inp
    raise ValueError(f"{inp!r} is neither an existing file nor a URL")


def _first_fence(text: str) -> str:
    """The first fenced code block's body, or the whole text when there's no fence.
    An UNCLOSED fence (truncated reply) yields everything after the opener line — piping
    the ```py opener itself into pbcopy is never what -x meant."""
    m = re.search(r"```[^\n]*\n(.*?)(?:```|\Z)", text, re.DOTALL)
    return m.group(1).rstrip("\n") if m else text


@app.command(
    "llm",
    short_help="One-shot LLM call with optional files, schema, or stdin.",
    rich_help_panel=PANEL_AI,
)
def llm_cmd(
    prompt: str = typer.Argument(
        ..., help="what to do; piped stdin becomes the input text"
    ),
    model: str = typer.Option(
        None,
        "--model",
        "-m",
        help="model string, tier (basic|medium|smart), alias, or fuzzy name (e.g. glm, kimi, 'sonnet 5.5')",
        autocompletion=_available_models,
    ),
    system: str = typer.Option(
        None, "--system", "-s", help="replace the default system prompt"
    ),
    schema: str = typer.Option(
        None,
        "--schema",
        help="JSON Schema file, inline JSON object, or DSL (`name \\[str|int|float|bool]: desc`, "
        "wrap in `\\[...]` for a JSON array of items). Output is compact JSON, no prose.",
    ),
    files: list[str] = typer.Option(
        None,
        "--file",
        "-f",
        help="attach a file, directory, or URL as input (repeatable). Each text input is tagged "
        "with its source; PDFs/Office route via `ko doc`, URLs via `ko fetch`, images/audio/video "
        "attach natively as multimodal input. `-f` inputs then piped stdin go before the prompt.",
    ),
    extract: bool = typer.Option(
        False,
        "--extract",
        "-x",
        help="print only the first fenced code block of the reply (the whole reply if there "
        "is none) — for piping generated code: `ko llm 'jq filter for X' -x | pbcopy`",
    ),
) -> None:
    """One-shot LLM call, no tools: `ko hn item 123 | ko llm "summarize the debate"`.

    `-f report.pdf -f src/ko -f photo.jpg -f <url>` attaches source-tagged inputs (repeatable).
    `--schema extract.json` or `--schema 'title, score int'` (or `'\\[title, speaker]'` for a list)
    constrains the output to compact JSON on stdout."""
    if llm_mod.is_decision_model(model) and schema is None:
        _die(f"{model} answers typed questions, not prose: use `ko decide` (or give it a --schema)", code="usage")
    schema_obj, unwrap_items = None, False
    if schema is not None:
        try:  # bad JSON / DSL / not an object schema is a usage error, before we spend a call
            schema_obj, unwrap_items = llm_mod.parse_schema(schema)
        except ValueError as e:
            _die(str(e), code="usage")
    stdin, attachments = _inputs(files, tag=True)
    out = llm_mod.run(
        prompt,
        stdin=stdin,
        model=model,
        system=system,
        schema=schema_obj,
        attachments=attachments or None,
        unwrap_items=unwrap_items,
    )
    typer.echo(_first_fence(out) if extract else out)
    if llm_mod.last_cost:
        typer.echo(llm_mod.last_cost.note, err=True)


def _inputs(files: list[str] | None, *, tag: bool = False, as_json: bool = False) -> tuple[str | None, list]:
    """`-f` inputs then piped stdin → (text, media attachments). With `tag=True` (`ko llm`), each
    `-f` text input is wrapped in `<input source="...">` so multi-file/URL prompts keep provenance;
    `ko decide` keeps raw text so `-f rows.json` parses cleanly. Images/audio/video come back as
    pydantic-ai BinaryContent."""
    parts, attachments = [], []
    for f in files or []:
        # An explicitly named input that can't be read is fatal — a prompt silently missing
        # half its context is worse than no answer.
        try:
            mt = _media_type(f)
            if mt:  # image/audio/video: no useful local text form — attach natively
                from pydantic_ai import BinaryContent

                data, mt, name = _read_media(f, mt)
                attachments.append(BinaryContent(data=data, media_type=mt))
                size = f"{len(data) // 1024:,} KB" if len(data) >= 1024 else f"{len(data)} B"
                typer.echo(f"[{mt}:{name} · {size}]", err=True)
                continue
            label, text = _gather(f)
        except UnicodeDecodeError as e:
            _die(f"{f}: {e}", as_json=as_json)  # a runtime read failure (exit 1), NOT a usage error — it subclasses ValueError
        except ValueError as e:
            _die(str(e), as_json=as_json, code="usage")
        except Exception as e:
            _die(f"{f}: {e}", as_json=as_json)
        typer.echo(f"[{label} · ~{len(text) // 4:,} tokens]", err=True)
        if text.strip():
            parts.append(f'<input source="{label}">\n{text}\n</input>' if tag else text)
    if not sys.stdin.isatty():
        _note_if_stdin_idle()
        piped = sys.stdin.read()
        if piped.strip():
            parts.append(f'<input source="stdin">\n{piped}\n</input>' if (tag and parts) else piped)
    return "\n\n".join(parts) or None, attachments


def _note_if_stdin_idle(wait: float = 1.0) -> None:
    """A pipe that stays open with nothing in it (some agent shells hand one over) would block
    the read forever, silently. Skipping it would drop a slow producer's text, so say so instead."""
    import select

    try:
        ready = select.select([sys.stdin], [], [], wait)[0]
    except (OSError, ValueError):  # not selectable (e.g. a test's StringIO): just read
        return
    if not ready:
        typer.echo("[waiting for stdin: pipe text in, or add </dev/null if there's none]", err=True)


EACH_LIMIT = 200  # rows before --each wants --yes: a big array is a big bill, by accident


@app.command("judge", hidden=True)  # the name it shipped to my other projects under
@app.command(
    "decide",
    short_help="Typed judgment with probabilities via decision models (alias: ko judge).",
    rich_help_panel=PANEL_AI,
)
def decide_cmd(
    question: str = typer.Argument(..., help="the question; piped stdin or -f is what it's about"),
    files: list[str] = typer.Option(
        None, "--file", "-f", help="a file or URL to decide on, read like `ko llm -f` (repeatable)"
    ),
    choice: str = typer.Option(None, "--choice", help="pick one: `a,b,c`, or `a=what a means,b` (no commas inside a meaning)"),
    score: str = typer.Option(None, "--score", help="ordered levels, lowest first: `skip,skim,read=read it properly`"),
    tags: str = typer.Option(None, "--tags", help="yes/no for each tag: `coding,ai,cars=vehicles and EVs`"),
    model: str = typer.Option(
        "jev",
        "--model",
        "-m",
        help="jev (default) gives every answer a probability; any `ko llm` model answers the same question bare",
        autocompletion=_available_models,
    ),
    each: bool = typer.Option(False, "--each", help="input is a JSON array: answer the question once per row"),
    yes: bool = typer.Option(False, "--yes", "-y", help=f"with --each: allow more than {EACH_LIMIT} rows"),
    as_json: bool = typer.Option(False, "--json", help="emit the full answer: probabilities, confidence, model"),
) -> None:
    """A decision model's typed answer, with probabilities: `ko decide "is this a paywall page?" -f page.md`.
    How to word questions: `ko prompt decide`. Alias: `ko judge`."""
    try:  # bad options are a usage error, before we spend a call
        if sum(bool(x) for x in (choice, score, tags)) > 1:
            raise ValueError("--choice, --score and --tags are different kinds of question; pick one")
        choice_opts = llm_mod.parse_options(choice, kind="choice") if choice else None
        score_opts = llm_mod.parse_options(score, kind="score") if score else None
        tag_opts = llm_mod.parse_options(tags, kind="tags") if tags else None
    except ValueError as e:
        _die(str(e), as_json=as_json, code="usage")
    text, attachments = _inputs(files, as_json=as_json)
    if attachments:
        _die("decide reads text: images/audio/video can't be the input", as_json=as_json, code="usage")
    if not text:
        _die("nothing to decide on: pipe the text in or pass -f", as_json=as_json, code="usage")
    opts = {"model": model, "choice": choice_opts, "score": score_opts, "tags": tag_opts}
    if each:
        _decide_each(question, text, opts, yes=yes, as_json=as_json)
        return
    rows = _json_array(text)
    if rows is not None and len(rows) > 1:
        typer.echo(f"note: input is a JSON array of {len(rows)} rows, judged as one; --each judges each row", err=True)
    d = llm_mod.decide(question, text, model=model, choice=choice_opts, score=score_opts, tags=tag_opts)
    if as_json:
        _emit_json(d)
    else:
        _print_decision(d)
    typer.echo(llm_mod.last_cost.note, err=True)


def _json_array(text: str) -> list | None:
    if not text.lstrip().startswith("["):
        return None
    try:
        rows = json.loads(text)
    except ValueError:
        return None
    return rows if isinstance(rows, list) else None


def _row_label(row) -> str:
    """What a row is, for the text output: its title/subject/name/id/url, else compact JSON."""
    if isinstance(row, dict):
        label = next((str(row[k]) for k in ("title", "subject", "name", "id", "url") if row.get(k)), None)
    else:
        label = None
    label = label or (row if isinstance(row, str) else json.dumps(row, ensure_ascii=False, default=str))
    label = " ".join(label.split())
    return label if len(label) <= 80 else label[:79] + "…"


def _answer_cells(d: llm_mod.Decision) -> str:
    """One row's answer as TSV cells: P(yes) · pick + its probability · level + position · tags."""
    if d.kind == "yes_no":
        return f"{d.answer:.2f}"
    if d.kind == "score":
        return f"{d.level}\t{d.answer}"
    if d.kind == "choice":
        p = d.probabilities.get(d.answer)
        return f"{d.answer}\t{p:.2f}" if p is not None else f"{d.answer}\t-"
    return ",".join(d.answer) or "-"


def _decide_each(question: str, text: str, opts: dict, *, yes: bool, as_json: bool) -> None:
    rows = _json_array(text)
    if rows is None:
        _die("--each needs a JSON array on stdin or -f (one row per item)", as_json=as_json, code="usage")
    if not rows:
        _no_results("no rows to decide on", as_json)
    if len(rows) > EACH_LIMIT and not yes:
        _die(f"{len(rows)} rows is over {EACH_LIMIT}: pass --yes to go ahead", as_json=as_json, code="usage")
    results = llm_mod.decide_each(question, rows, **opts)
    failed = [i for i, r in enumerate(results, 1) if isinstance(r, Exception)]
    if as_json:
        _emit_json([
            {"row": row, "error": str(r)} if isinstance(r, Exception) else {"row": row, "decision": asdict(r)}
            for row, r in zip(rows, results)
        ])
    else:
        err_cells = "error\t-" if (opts.get("choice") or opts.get("score")) else "error"
        has_url = any(isinstance(row, dict) and row.get("url") for row in rows)
        for row, r in zip(rows, results):
            cells = err_cells if isinstance(r, Exception) else _answer_cells(r)
            if has_url:
                url = str(row.get("url") or "") if isinstance(row, dict) else ""
                typer.echo(f"{cells}\t{_row_label(row)}\t{url}")
            else:
                typer.echo(f"{cells}\t{_row_label(row)}")
    for note in llm_mod.last_fallbacks:
        typer.echo(f"[{note}]", err=True)
    for i in failed:
        typer.echo(f"row {i}: {results[i - 1]}", err=True)
    if llm_mod.last_cost and len(failed) < len(rows):
        typer.echo(f"{llm_mod.last_cost.note} · {len(rows)} rows", err=True)
    if failed and len(failed) == len(rows):
        raise typer.Exit(1)


def _print_decision(d: llm_mod.Decision) -> None:
    """Column 1 of line 1 is always the answer. yes/no → P(yes); choice and tags → option<TAB>
    probability, likeliest first (a language model gives just the pick, or the tags that apply);
    score → level<TAB>position on the scale."""
    if d.kind == "yes_no":
        typer.echo(f"{d.answer:.2f}")
    elif d.kind == "score":
        typer.echo(f"{d.level}\t{d.answer}")
    elif d.probabilities:
        for name, p in sorted(d.probabilities.items(), key=lambda kv: -kv[1]):
            typer.echo(f"{name}\t{p:.2f}")
    else:
        typer.echo("\n".join(d.answer) if isinstance(d.answer, list) else d.answer)


# Scheme-less inputs that are still a URL: hostname labels, then a mandatory path
# (`nyt.com/x`). Requiring the path keeps bare `notes.md` a file-not-found, and the
# hostname shape keeps `./notes.md` and `docs/x.md` from becoming two network round-trips
# (fetch + Wayback) just to report a typo'd local path.
_URLISH_RE = re.compile(r"^[a-z0-9-]+(\.[a-z0-9-]{2,})+(?::\d+)?/", re.IGNORECASE)


_TEXT_EXTS = frozenset(
    {
        ".md", ".txt", ".markdown", ".rst", ".svg", ".json", ".jsonl", ".toml", ".yaml", ".yml",
        ".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".svelte", ".html", ".css", ".sql",
        ".sh", ".bash", ".zsh", ".go", ".rs", ".swift", ".c", ".h", ".cpp", ".hpp", ".java",
        ".rb", ".csv", ".tsv", ".xml", ".ini", ".cfg",
    }
)
_DIR_SKIP = frozenset({"__pycache__", "node_modules", "dist", "build", ".git", ".venv", ".svelte-kit"})
_DIR_FILE_MAX_BYTES = 512 * 1024


def _gather_dir(p: Path) -> tuple[str, str]:
    """Walk a local directory into `<file path="...">` blocks, pruning dotfiles/build junk before
    descending so `-f .` never stats `node_modules` or `.venv`."""
    chunks: list[str] = []
    skipped = 0
    for root, dirnames, filenames in os.walk(p):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith(".") and d not in _DIR_SKIP)
        root_path = Path(root)
        for fname in sorted(filenames):
            if fname.startswith("."):
                continue
            child = root_path / fname
            rel = child.relative_to(p)
            try:
                if child.stat().st_size > _DIR_FILE_MAX_BYTES:
                    skipped += 1
                    continue
                body = child.read_text()
            except (UnicodeDecodeError, OSError):
                skipped += 1
                continue
            chunks.append(f'<file path="{rel.as_posix()}">\n{body}\n</file>')
    if not chunks:
        raise ValueError(f"{p}: directory has no readable text files")
    extra = f", {skipped} skipped" if skipped else ""
    return f"dir:{p.resolve().name} ({len(chunks)} files{extra})", "\n\n".join(chunks)


def _gather(inp: str) -> tuple[str, str]:
    """One input -> (label, text). A local file reads directly (text/code) or via liteparse
    (PDF/Office/image); a directory walks readable text files into `<file path="...">` blocks;
    anything URL-shaped goes through fetch's deterministic routing (arxiv, YouTube transcript,
    reddit mirror, Wayback...); anything else is an immediate error, no network. The label feeds
    the stderr dispatch line and `<input source="...">` wrapper."""
    p = Path(inp).expanduser()
    if p.is_file():
        # .svg is here because it IS text: liteparse returns '' for it, and an empty part is
        # dropped downstream — which would make `-f diagram.svg` a paid call with the input
        # silently missing, the exact failure the fatal-on-unreadable rule exists to prevent.
        if p.suffix.lower() in _TEXT_EXTS:
            return f"file:{p.name}", p.read_text()
        from ko import doc as doc_mod

        return f"doc:{p.name}", doc_mod.parse(p)
    if p.is_dir():
        return _gather_dir(p)
    if inp.startswith(("http://", "https://")) or _URLISH_RE.match(inp):
        from ko import fetch as fetch_mod

        url = inp if inp.startswith(("http://", "https://")) else f"https://{inp}"
        r = fetch_mod.fetch(url, save=False)
        for told in filter(None, (r.paid_note, r.warning)):
            typer.echo(f"[{inp}: {told}]", err=True)
        # source alone ("live") makes several URL attachments indistinguishable — add the ref
        ref = re.sub(r"^https?://(www\.)?", "", inp)
        return f"{r.source}:{ref if len(ref) <= 48 else ref[:47] + '…'}", r.text
    raise ValueError(f"{inp!r} is neither an existing file/directory nor a URL")


@app.command(
    "sum",
    short_help="Fetch + summarize URLs, files, or stdin in one step.",
    rich_help_panel=PANEL_AI,
)
def sum_cmd(
    inputs: list[str] = typer.Argument(
        None,
        help="URLs and/or files — routed like `ko fetch`/`ko doc` (YouTube -> transcript, "
        "PDF -> text, reddit -> mirror). No inputs = summarize piped stdin.",
    ),
    prompt: str = typer.Option(
        None,
        "--prompt",
        "-p",
        help="replace the default summary prompt: a file path, or a name from `ko prompt` "
        "(default: the packaged `summarize` brief — override it for good by dropping "
        "~/.config/ko/prompts/summarize.md)",
    ),
    model: str = typer.Option(
        None,
        "--model",
        "-m",
        help="model (default: `\\[llm] sum` or the fast summarize model)",
        autocompletion=_available_models,
    ),
) -> None:
    """Fetch + summarize in one move: `ko sum <url>`, `ko sum report.pdf`, `ko hn item 123 | ko sum`.

    Really a shortcut for `ko fetch ... | ko llm <summarize prompt>`: one command owns the
    prompt/model surface so source commands stay clean primitives. Multiple inputs get one
    summary each (`# <input>` sections). The summary keeps the author's voice, opinions and
    facts — the prompt is `ko prompt summarize`."""
    if prompt:
        pp = Path(prompt).expanduser()
        if pp.is_file():
            sum_prompt = pp.read_text()
        else:
            try:
                sum_prompt = prompt_mod.get_prompt(prompt).body
            except KeyError:
                _die(f"--prompt {prompt!r}: not a file, and no `ko prompt` brief matches", code="usage")
    else:
        sum_prompt = prompt_mod.get_prompt("summarize").body
    use_model = model or llm_mod.sum_model()

    def _one(label: str, text: str) -> str:
        typer.echo(f"[{label} · ~{len(text) // 4:,} tokens → {use_model.split(':')[-1]}]", err=True)
        out = llm_mod.run(sum_prompt, stdin=text, model=use_model)
        if llm_mod.last_cost:
            typer.echo(llm_mod.last_cost.note, err=True)
        return out

    if not inputs:
        if sys.stdin.isatty():
            _die("nothing to summarize — pass URLs/files or pipe text in", code="usage")
        text = sys.stdin.read()
        if not text.strip():
            _die("stdin was empty", code="usage")
        typer.echo(_one("stdin", text))
        return
    # Each summary flushes as soon as it's computed — a model error on input 3 must not
    # discard the (already paid-for) summaries of inputs 1 and 2.
    done, failed = 0, []
    for inp in inputs:
        try:
            label, text = _gather(inp)
        except Exception as e:  # a dead URL/file skips, the rest still summarize (fetch's contract)
            typer.echo(f"[failed: {inp} — {e}]", err=True)
            failed.append(inp)
            continue
        summary = _one(label, text)
        if done:
            typer.echo("\n---\n")
        typer.echo(summary if len(inputs) == 1 else f"# {inp}\n\n{summary}")
        done += 1
    if not done:
        _die(f"all {len(failed)} input(s) failed")


models_app = _NetTyper(
    help="Hosted API models usable with -m (bare `ko models` lists them); `ko models <name>...` looks up / compares specs + HN. "
    "See also: `ko hf models` (open-weight Hugging Face repos).",
    invoke_without_command=True,
)
app.add_typer(
    models_app,
    name="models",
    short_help="Hosted API models usable with -m, specs, and host speeds.",
    rich_help_panel=PANEL_AI,
)


@models_app.callback()
def models_cmd(
    ctx: typer.Context,
    refresh: bool = typer.Option(
        False,
        "--refresh",
        help="force re-fetch the model catalogs, ignoring the 24h cache",
    ),
    as_json: bool = typer.Option(
        False,
        "--json",
        help="emit JSON array of {id, note} objects",
    ),
) -> None:
    """List model strings usable with -m, one per line, for providers whose key is set; ko's tested models first, with a note (TSV)."""
    if ctx.invoked_subcommand:
        _reject_group_flags(ctx, refresh="--refresh", as_json="--json")
        return
    hit = models_mod.refresh_catalogs(force=refresh)
    if refresh and hit is False:
        # A forced refresh that couldn't reach a catalog used to look identical to a
        # successful one; say so, else the list silently stays stale.
        typer.echo("couldn't reach a model catalog — showing the cached list (network error)", err=True)
    else:
        ages = [
            a
            for p in models_mod.CATALOG_URLS
            if os.environ.get(models_mod.PROVIDER_KEYS[p]) and (a := models_mod.catalog_age(p)) is not None
        ]
        if not refresh and ages and max(ages) > models_mod.CATALOG_STALE:
            typer.echo(
                f"catalog cached {int(max(ages) // 86400)} days ago — ko models --refresh for the latest",
                err=True,
            )
    names = models_mod.available_models()
    tested = [f"vercel:{m.id}" for m in models_mod.MODELS.values()]
    ordered = [
        (name, models_mod.MODELS[name.removeprefix("vercel:")].note)
        for name in tested
        if name in names
    ] + [(name, "") for name in names if name not in tested]
    if as_json:
        _emit_json([{"id": name, "note": note} for name, note in ordered])
        return
    for name, note in ordered:
        typer.echo(f"{name}\t{note}" if note else name)


@models_app.command("info")
def models_info(
    queries: list[str] = typer.Argument(..., help="model names, fuzzy: sonnet, 'glm flash', kimi; several = a comparison table"),
    years: int = typer.Option(1, "--years", "-y", min=0, help="HN window in years (0 = all time)"),
    refresh: bool = typer.Option(False, "--refresh", help="also refresh the local model catalogs"),
    as_json: bool = typer.Option(False, "--json", help="one name: an object; several: an array, {query, error, code} for a miss"),
) -> None:
    """The newest gateway model matching a name: price, context, each host's speed, and the top HN threads with their best comment. No LLM, no key."""
    if not all(q.strip() for q in queries):  # '' matches every model: the newest, whatever it is
        _die("a model name can't be empty", as_json=as_json, code="usage")
    if refresh:
        models_mod.refresh_catalogs(force=True)
    if len(queries) > 1:
        _models_compare(queries, years, as_json)
        return
    try:
        info = models_mod.info(queries[0], years=years)
    except LookupError as e:
        _die(str(e), as_json=as_json, code="not_found")
    except Exception as e:  # gateway or HN down / timeout: one clean line, {error, code} under --json
        _die(f"model lookup failed: {e}", as_json=as_json, code="upstream")
    for part in info.unavailable:
        typer.echo(f"[unavailable: {part}]", err=True)
    if as_json:
        _emit_json(info)
        return
    for line in _model_info_lines(info, years, links=sys.stdout.isatty()):
        typer.echo(line)


def _models_compare(queries: list[str], years: int, as_json: bool) -> None:
    """Several models side by side, one HN thread each. A miss is reported, not fatal: exit 1
    only when every name missed."""
    from concurrent.futures import ThreadPoolExecutor

    def one(q: str):
        try:
            return models_mod.info(q, years=years, threads=1)
        except LookupError as e:
            return {"query": q, "error": str(e), "code": "not_found"}
        except _BUGS:
            raise  # our bug, not the upstream's: surface it
        except Exception as e:
            return {"query": q, "error": f"model lookup failed: {e}", "code": "upstream"}

    try:
        models_mod._live_catalog()  # warm the per-process cache once, not once per thread
    except Exception as e:
        _die(f"model lookup failed: {e}", as_json=as_json, code="upstream")
    with ThreadPoolExecutor() as pool:
        results = list(pool.map(one, queries))
    found = [r for r in results if not isinstance(r, dict)]
    for r in results:
        if isinstance(r, dict) and not as_json:
            typer.echo(f"[{r['query']}: {r['error']}]", err=True)
        elif not isinstance(r, dict):
            for part in r.unavailable:
                typer.echo(f"[{r.id} unavailable: {part}]", err=True)
    if as_json:
        typer.echo(json.dumps([r if isinstance(r, dict) else asdict(r) for r in results], default=str))
    elif found:  # nothing on stdout when every name missed
        for line in _model_compare_lines(found, years, links=sys.stdout.isatty()):
            typer.echo(line)
    if not found:
        _die(f"none of {len(queries)} names matched a gateway model", as_json=as_json, code="not_found")


def _num(v, unit: str = "") -> str:
    return "–" if v is None else f"{v:g}{unit}"


def _hn_window(years: int) -> str:
    return "all time" if years == 0 else f"last {years} year" + ("s" if years > 1 else "")


def _model_compare_lines(infos: list, years: int, *, links: bool) -> list[str]:
    """One row per model, then each model's biggest HN thread."""
    rows = [["model", "released", "$in/$out", "context", "max out", "hosts", "fastest host", "quickest 1st token"]]
    for i in infos:
        fast = max(i.hosts, key=lambda h: h.tok_s or 0, default=None)
        quick = min((h for h in i.hosts if h.latency_ms is not None), key=lambda h: h.latency_ms, default=None)
        rows.append([
            i.id,
            i.released,
            f"{_num(i.price_in)}/{_num(i.price_out)}",
            _big(i.context),
            _big(i.max_output),
            str(len(i.hosts)),
            f"{round(fast.tok_s)} tok/s {fast.name}" if fast and fast.tok_s else "–",
            f"{quick.latency_ms / 1000:.1f} s {quick.name}" if quick else "–",
        ])
    out = _table(rows)
    out += ["", "$ per M tokens, the cheapest host's listed price; speeds are the gateway's last hour.", "", f"HN, {_hn_window(years)}:"]
    for i in infos:
        t = i.threads[0] if i.threads else None
        if t is None:
            out.append(f"  {i.id}: no stories found")
            continue
        out.append(f"  {i.id}: {t.story.points}pts {t.story.num_comments}c  {_link(t.story.title, t.url, links)}")
        if t.top:
            out.append(f"      {_link(t.top.author, t.top.url, links)}: {_clip(t.top.text)}")
    return out


def _model_info_lines(i, years: int, *, links: bool) -> list[str]:
    """Human view. On a terminal, titles and comments are clickable (OSC 8); piped, the URL is
    printed instead so an agent can follow it."""

    def link(text: str, url: str) -> str:
        return _link(text, url, links)

    out = [
        f"{i.name}  vercel:{i.id}  · released {i.released}",
        (
            f"${_num(i.price_in)} in · ${_num(i.price_out)} out · ${_num(i.cache_read)} cache read, per M tokens"
            f" · {_big(i.context)} context · {_big(i.max_output)} max out"
        ),
    ]
    if i.tags:
        out.append(", ".join(i.tags))
    if i.note:
        out.append(f"ko: {i.note}")
    prices = [_num(h.price_in) + "/" + _num(h.price_out) for h in i.hosts]
    w = max([12, *(len(p) + 2 for p in prices)])  # a long price never runs into the next column
    out += ["", f"{'host':<18}{'$in/$out':<{w}}{'1st token':<11}{'tok/s':<7}{'quant':<7}uptime 1d"]
    for h, price in zip(i.hosts, prices, strict=True):
        first = "–" if h.latency_ms is None else f"{h.latency_ms / 1000:.1f} s"
        uptime = "–" if h.uptime_1d is None else f"{h.uptime_1d:.2f}%"
        out.append(
            f"{h.name:<18}{price:<{w}}{first:<11}"
            f"{_num(h.tok_s and round(h.tok_s)):<7}{h.quantization or '–':<7}{uptime}"
        )
    if i.others:
        out.append("also: " + ", ".join(f"{oid} ({d})" for oid, d in i.others))
    window = _hn_window(years)
    out += ["", f"HN, {window}:" if i.threads else f"HN, {window}: no stories found"]
    for t in i.threads:
        st = t.story
        out.append(f"  {st.points:>5}pts {st.num_comments:>5}c  {st.created_at:%Y-%m-%d}  {link(st.title, t.url)}")
        if t.top:
            out.append(f"      {link(t.top.author, t.top.url)}: {_clip(t.top.text)}")
        if t.reply:
            out.append(f"        ↳ {link(t.reply.author, t.reply.url)}: {_clip(t.reply.text, 140)}")
    return out


def _run_agent(
    run: Callable[..., None],
    repl: Callable[..., None],
    prompt: str | None,
    model: str | None,
    resume: str | None,
    budget: float | None = None,
) -> None:
    """One-shot `run` with a prompt, else the `repl`; a missing resume id is a clean error."""
    try:
        if prompt:
            run(prompt, model=model, resume=resume, budget=budget)
        else:
            repl(model=model, resume=resume, budget=budget)
    except FileNotFoundError:
        if not resume:
            raise
        _die(f"no saved session {resume!r} — see `ko agent sessions`")


@app.command(
    "ai",
    short_help="Personal agent (web, papers, HN, ~/code read-only, memory).",
    rich_help_panel=PANEL_AI,
)
def ai_cmd(
    prompt: str = typer.Argument(
        None, help="what you want done/answered; omit to enter interactive mode"
    ),
    model: str = typer.Option(
        None,
        "--model",
        "-m",
        help="model override (default: the basic tier)",
        autocompletion=_available_models,
    ),
    resume: str = typer.Option(
        None, "--resume", "-r", help="resume a saved session id"
    ),
    budget: float = typer.Option(
        None, "--budget", "-b", help="most a run may spend, USD; it wraps up first (default $1, config \\[agents] budget)"
    ),
) -> None:
    """ko's one agent — all toolsets (web, papers, HN, movies, ~/code files read-only) + memory,
    loading research/code/watch how-tos as needed. One-shot or REPL; sessions saved."""
    _run_agent(agents.ai_run, agents.ai_repl, prompt, model, resume, budget)


# --- agent commands ---


def _ai_alias(
    prompt: str = typer.Argument(None, help="passed to `ko ai`"),
    model: str = typer.Option(None, "--model", "-m", help="model override"),
    resume: str = typer.Option(None, "--resume", "-r", help="resume a saved session id"),
    budget: float = typer.Option(None, "--budget", "-b", help="most a run may spend, USD"),
) -> None:
    """Folded into `ko ai` (2026-11-17), which loads the research, code or watch how-to itself."""
    _run_agent(agents.ai_run, agents.ai_repl, prompt, model, resume, budget)


for _old in ("research", "repo", "tv"):  # kept so scripts and habits still work
    agent_app.command(_old, hidden=True)(_ai_alias)


sessions_app = _NetTyper(
    help="Saved agent sessions: bare = list; `summarize` = build the SQLite index.",
    invoke_without_command=True,
)
agent_app.add_typer(sessions_app, name="sessions")


@sessions_app.callback()
def agent_sessions(
    ctx: typer.Context,
    as_json: bool = typer.Option(False, "--json", help="emit JSON instead of TSV"),
    tag: str = typer.Option(
        None, "--tag", help="filter to sessions tagged with this word"
    ),
    search: str = typer.Option(
        None, "--search", help="case-insensitive substring filter over title + summary"
    ),
) -> None:
    """List saved agent sessions, newest first (TSV: id, agent, model, title, summary, tags).

    Title and tags come from the DB index when summarized (run `ko agent sessions summarize`);
    unsummarized sessions show the raw first-prompt title with no summary.
    Use --tag or --search to filter after summarizing.
    """
    if ctx.invoked_subcommand:
        _reject_group_flags(ctx, as_json="--json", tag="--tag", search="--search")
        return
    from ko import sessions

    rows = sessions.listing(tag=tag, search=search)
    if not rows:
        # "no sessions yet" would mislead when a filter excluded everything
        if tag or search:
            what = f"tag '{tag}'" if tag else f"search '{search}'"
            _no_results(f"no sessions match {what}", as_json)
        _no_results("no sessions yet", as_json)
    if as_json:
        typer.echo(json.dumps(rows, default=str))
        return
    for s in rows:
        tags_str = ",".join(s.get("tags") or [])
        summary = _tsv_cell(
            s.get("summary") or ""
        )  # LLM-written free text — escape for TSV
        title = _tsv_cell(s.get("title") or "")
        typer.echo(
            f"{s['id']}\t{s['agent']}\t{s['model']}\t{title}\t{summary}\t{tags_str}"
        )


@sessions_app.command("summarize")
def agent_sessions_summarize(
    n: int = typer.Option(
        None, "--n", "-n", help="max sessions to summarize this run (default: all pending)"
    ),
    model: str = typer.Option(
        None,
        "--model",
        "-m",
        help="model for summarization (default: KO_DEFAULT_MODEL)",
    ),
) -> None:
    """Summarize unsummarized (or stale) agent sessions into the SQLite index.

    For each session file that has no DB row or whose file mtime is newer than
    the last summarized_at timestamp, makes ONE cheap model call (structured output)
    to extract a title (≤8 words), a one-sentence summary, and 3-5 topic tags.
    Writes results to ~/.local/state/ko/ko.db.

    Output: one TSV line per newly summarized session (id, title, tags) on stdout.
    Progress/counts on stderr. Exit 0 on any success; exit 1 if all attempted calls failed.
    """
    from ko import sessions

    todo, already_current = sessions.pending(n)
    if not todo:
        typer.echo(
            f"0 sessions summarized ({already_current} already current)", err=True
        )
        return

    succeeded = failed = skipped = 0
    spent = 0.0

    for f, data in todo:
        sid = data.get("id", f.stem)
        try:
            res = sessions.summarize_session(data, sid, model=model)
        except _BUGS:
            raise
        except Exception as e:
            typer.echo(f"error summarizing {sid}: {e}", err=True)
            failed += 1
            continue
        if res is None:
            typer.echo(f"skip {sid}: no usable content", err=True)
            skipped += 1
            continue
        spent += res.usd
        typer.echo(f"{res.id}\t{_tsv_cell(res.title)}\t{','.join(res.tags)}")
        succeeded += 1

    skipped_note = f", {skipped} skipped (no content)" if skipped else ""
    cost_note = f" · ${spent:.4f}" if spent else ""
    typer.echo(
        f"{succeeded} session{'s' if succeeded != 1 else ''} summarized "
        f"({already_current} already current{skipped_note}){cost_note}",
        err=True,
    )
    if failed and succeeded == 0:
        raise typer.Exit(1)


# --- ticktick commands ---


@tt_app.command("lists")
def tt_lists(
    as_json: bool = typer.Option(False, "--json", help="JSON instead of TSV"),
) -> None:
    """List your TickTick lists (TSV: id, name)."""
    projects = ticktick_mod.list_projects()
    if not projects:
        _no_results("no lists", as_json)
    if as_json:
        _emit_json(projects)
        return
    for p in projects:
        typer.echo(f"{p.id}\t{p.name}")


@tt_app.command("items")
def tt_items(
    list_name: str = typer.Argument(
        ..., help="list name (substring/emoji ok) or id; `inbox` works"
    ),
    as_json: bool = typer.Option(False, "--json", help="JSON instead of TSV"),
) -> None:
    """Open tasks in a list (TSV: priority, due, title). `ko tt <list>` is a shortcut.

    Open (undone) tasks only — completed ones are reachable via `ko tt search`. Due dates
    render in the ko cal timezone: 'YYYY-MM-DD' all-day, 'YYYY-MM-DD HH:MM' timed."""
    proj = ticktick_mod.resolve_list(list_name)
    if not proj:
        _die(f"no list matching {list_name!r}", as_json=as_json, code="not_found")
    tasks = ticktick_mod.get_tasks(proj.id)
    if not tasks:
        _no_results(f"{proj.name}: no open tasks", as_json)
    if as_json:
        _emit_json(tasks)
        return
    for t in tasks:
        typer.echo(f"{t.priority}\t{t.due or '—'}\t{_tsv_cell(t.title)}")


@tt_app.command("add")
def tt_add(
    title: str = typer.Argument(..., help="task title"),
    list_name: str = typer.Argument(
        None, metavar="[LIST]", help="list name (substring/emoji ok) or id; default: your Inbox"
    ),
    note: str = typer.Option(
        None, "--note", help="markdown body (the task's `content`) — renders in the app"
    ),
    due: str = typer.Option(
        None,
        "--due",
        help="today | tomorrow | YYYY-MM-DD (all-day) | YYYY-MM-DDTHH:MM (timed), in the "
        "ko cal timezone",
    ),
    priority: str = typer.Option(
        None, "--priority", "-p", help="none|low|med|high (default: none)"
    ),
    tag: list[str] = typer.Option(None, "--tag", help="tag to attach (repeatable)"),
    as_json: bool = typer.Option(False, "--json", help="JSON instead of TSV"),
) -> None:
    """Create a task (TSV: id, list, title). No LIST → your Inbox.

    --note is markdown, written verbatim into `content` and rendered by TickTick. Quirks:
    single `~text~` is UNDERLINE (strikethrough is `~~text~~`), `::text::` is highlight,
    headings stop at 3 levels. Quote it and use real newlines: --note $'# heading\\n- item'.
    """
    level = 0
    if priority is not None:
        if priority.lower() not in ticktick_mod.PRIORITIES:
            _die(
                f"bad --priority {priority!r}: pick one of "
                f"{', '.join(sorted(set(ticktick_mod.PRIORITIES)))}",
                as_json=as_json,
                code="usage",
            )
        level = ticktick_mod.PRIORITIES[priority.lower()]
    if due:
        try:  # fail as a usage error here, before we create anything
            ticktick_mod.parse_due(due)
        except ValueError:
            _die(
                f"bad --due {due!r}: use today | tomorrow | YYYY-MM-DD | YYYY-MM-DDTHH:MM",
                as_json=as_json,
                code="usage",
            )
    proj = None
    if list_name:
        proj = ticktick_mod.resolve_list(list_name)
        if not proj:
            _die(f"no list matching {list_name!r}", as_json=as_json, code="not_found")
    task = ticktick_mod.create_task(
        title,
        projectId=proj.id if proj else None,
        content=note,
        due=due,
        priority=level,
        tags=list(tag) if tag else None,
    )
    if as_json:
        _emit_json([task])
        return
    typer.echo(f"{task.id}\t{proj.name if proj else 'Inbox'}\t{_tsv_cell(task.title)}")


@tt_app.command("done")
def tt_done(
    query: str = typer.Argument(..., help="task id, or a substring of its title"),
    list_name: str = typer.Option(
        None, "--list", "-l", help="only look in this list (name substring/emoji ok, or id)"
    ),
    yes: bool = typer.Option(False, "--yes", "-y", help="skip the TTY confirmation"),
    as_json: bool = typer.Option(False, "--json", help="JSON instead of TSV"),
) -> None:
    """Complete a task, matched by id or title substring (TSV: id, list, title).

    Searches your OPEN tasks (all lists, Inbox included, unless --list). Several matches =
    exit 1 with the candidates listed, never a guess — narrow the query or pass an id.
    Confirms on a TTY (`--yes` skips; pipes/agents are never prompted). Not reversible
    from here — un-complete in TickTick.
    """
    projects = ticktick_mod.list_projects()
    scope = None
    if list_name:
        proj = ticktick_mod.resolve_list(list_name, projects)
        if not proj:
            _die(f"no list matching {list_name!r}", as_json=as_json, code="not_found")
        scope = [proj.id]
    matches = ticktick_mod.find_tasks(query, ticktick_mod.open_tasks(scope))
    names = {p.id: p.name for p in projects}

    def _list_of(task) -> str:
        return names.get(task.project_id, "Inbox" if task.project_id.startswith("inbox") else "?")

    if not matches:
        where = f" in {list_name!r}" if list_name else ""
        _die(f"no open task matching {query!r}{where}", as_json=as_json, code="not_found")
    if len(matches) > 1:
        note = f"{len(matches)} open tasks match {query!r} — narrow it or pass an id"
        if as_json:
            # the {error, code} contract, plus the candidates so an agent can pick an id
            payload = {"error": note, "code": "ambiguous", "matches": [asdict(m) for m in matches]}
            typer.echo(json.dumps(payload), err=True)
        else:
            typer.echo(f"{note}:", err=True)
            for m in matches:
                typer.echo(f"  {m.id}\t{_list_of(m)}\t{_tsv_cell(m.title)}", err=True)
        raise typer.Exit(1)
    task = matches[0]
    if not yes and sys.stdin.isatty():
        typer.confirm(f"complete {task.title!r} in {_list_of(task)}?", abort=True)
    ticktick_mod.complete_task(task.project_id, task.id)
    if as_json:
        _emit_json([task])
        return
    typer.echo(f"{task.id}\t{_list_of(task)}\t{_tsv_cell(task.title)}")


@tt_app.command("search")
def tt_search(
    query: str = typer.Argument(..., help="keyword(s) to match against titles and bodies"),
    n: int = typer.Option(20, "-n", "--n", help="max results (default 20)"),
    as_json: bool = typer.Option(False, "--json", help="JSON instead of TSV"),
) -> None:
    """Keyword search over every task, open and completed (TSV: id, list, title, url).

    Matches the markdown body (`content`) as well as the title. Its index trails writes by
    ~5-10s — a task you just added won't be found yet (`items`/`done` read live).
    """
    hits = ticktick_mod.search(query)
    if not hits:
        _no_results(f"no tasks matching {query!r}", as_json)
    hits = hits[:n]
    if as_json:
        _emit_json(hits)
        return
    for h in hits:
        typer.echo(f"{h.id}\t{h.project}\t{_tsv_cell(h.title)}\t{h.url}")


# --- publish commands ---


@publish_app.command("new")
def publish_new(
    path: str = typer.Argument(..., help="folder to scaffold (created if missing)"),
    title: str = typer.Option(
        None, "--title", "-t", help="page title (default: folder name)"
    ),
    md: bool = typer.Option(
        False, "--md", help="markdown doc site (write .md, README is the hub)"
    ),
    bare: bool = typer.Option(
        False, "--bare", help="just a CLAUDE.md of hints; build from scratch"
    ),
    hono: bool = typer.Option(
        False, "--hono", help="Hono worker site — backend-ready (API routes, D1/R2)"
    ),
    pin: bool = typer.Option(
        False, "--pin", help="PIN-gate it (implies --hono; generates a 6-digit PIN)"
    ),
    name: str = typer.Option(
        None,
        "--name",
        "-n",
        help="worker/subdomain name (default: folder, or parent if folder is generic)",
    ),
) -> None:
    """Scaffold a site to publish. Default: static (Tailwind + Alpine). `--md` / `--bare` / `--hono`."""
    if bare and pin:
        _die("--bare and --pin are mutually exclusive (--pin uses the --hono Markdown/worker scaffold)", code="usage")
    if sum([md, bare, hono]) > 1:
        _die("--md / --bare / --hono are mutually exclusive", code="usage")
    mode = "hono" if pin else ("md" if md else "bare" if bare else "hono" if hono else "static")
    folder = Path(path)
    written = publish_mod.scaffold(folder, title=title, mode=mode, pin=pin, name=name)
    if written:
        for p in written:
            typer.echo(p)
    else:
        typer.echo(f"{folder} already scaffolded (nothing overwritten)", err=True)
    edit = {"md": "README.md", "hono": "public/README.md"}.get(mode, "index.html")
    if mode == "bare":
        hint = f"build an index.html in {folder}, then: ko publish {folder}"
    else:
        hint = f"edit {folder}/{edit}, then: ko publish {folder}"
    typer.echo(f"\n{hint}", err=True)
    if pin and (gate_pin := publish_mod.config_pin(folder)):
        typer.echo(f"🔒 PIN: {gate_pin}", err=True)


@publish_app.command("preview")
def publish_preview(
    path: str = typer.Argument(".", help="folder to preview (default: current dir)"),
    port: int = typer.Option(
        None, "--port", "-p", help="port (default: wrangler's 8787)"
    ),
) -> None:
    """Preview a folder locally with `wrangler dev` (http://localhost:8787). Serves over http so ES
    modules + fetch work (a `file://` open doesn't); for --hono it runs the real worker. Ctrl-C to stop."""
    raise typer.Exit(publish_mod.preview(Path(path), port=port))


@publish_app.command("up")
def publish_up(
    path: str = typer.Argument(".", help="folder to publish (default: current dir)"),
    name: str = typer.Option(
        None,
        "--name",
        "-n",
        help="subdomain/name (default: derived from folder, sticky)",
    ),
    force: bool = typer.Option(
        False, "--force", "-f", help="take over an existing subdomain/Worker name"
    ),
    pin: str = typer.Option(
        None,
        "--pin",
        help="set/rotate the gate PIN on a --hono site ('new' = random 6-digit)",
    ),
) -> None:
    """Deploy a folder to Cloudflare. Prints the URL. Re-running overwrites the same URL."""
    url = publish_mod.deploy(Path(path), name=name, force=force, pin=pin)
    if url:
        typer.echo(url)  # stdout: the URL itself (pipeable)
        gate_pin = publish_mod.config_pin(Path(path))
        code = publish_mod.check_url(url)  # sanity check: is it actually live?
        if gate_pin:
            typer.echo(f"🔒 PIN: {gate_pin}", err=True)
            note = (
                "✓ live (PIN gate active)"
                if code == 401
                else (
                    "⚠ WARNING: HTTP 200 — PIN gate did NOT challenge (site may be publicly accessible!)"
                    if code == 200
                    else (
                        f"⚠ deployed but HTTP {code}"
                        if code
                        else "⚠ deployed but not reachable yet"
                    )
                )
            )
        elif code == 200:
            note = "✓ live (HTTP 200)"
        elif code:
            note = f"⚠ deployed but HTTP {code} (cert may still be provisioning)"
        else:
            note = "⚠ deployed but not reachable yet (cert may be provisioning)"
        typer.echo(note, err=True)
    else:
        typer.echo(
            "deployed — couldn't parse the URL; run `wrangler deployments list`",
            err=True,
        )


@publish_app.command("list")
def publish_list(
    cf: bool = typer.Option(
        False,
        "--cf",
        help="reconcile against Cloudflare: append account Workers this machine's registry doesn't know",
    ),
    as_json: bool = typer.Option(False, "--json", help="emit JSON instead of TSV"),
) -> None:
    """List everything published (TSV: name, url, folder, last published).

    The registry is machine-local; `--cf` asks the Cloudflare account for the full Worker
    list and appends the ones published elsewhere (their folder/date show as `-`)."""
    rows = publish_mod.published()
    extra: list[dict] = []
    if cf:
        names = publish_mod.account_workers()
        if names is None:
            typer.echo(
                "⚠ can't reach Cloudflare (creds? see `ko doctor`) — local registry only",
                err=True,
            )
        else:
            known = {p.name for p in rows}
            domains = publish_mod.worker_domains()
            extra = [
                {
                    "name": n,
                    "url": f"https://{domains[n]}" if n in domains else "",
                    "folder": "",
                    "updated_at": "",
                }
                for n in names
                if n not in known
            ]
    if not rows and not extra:
        _no_results("nothing published yet", as_json)
    if as_json:
        _emit_json([*rows, *extra])
        return
    for p in rows:
        typer.echo(f"{p.name}\t{p.url}\t{p.folder}\t{p.updated_at[:10]}")
    for e in extra:
        typer.echo(f"{e['name']}\t{e['url'] or '-'}\t-\t-")


@publish_app.command("rm")
def publish_rm(
    target: str = typer.Argument(..., help="Worker name, or a published folder path"),
    yes: bool = typer.Option(
        False, "--yes", "-y", help="skip the confirm (required when not a TTY)"
    ),
    force: bool = typer.Option(
        False, "--force", help="delete a Worker ko didn't publish from this machine"
    ),
) -> None:
    """Delete a published site from Cloudflare and forget it locally.

    Removes the Worker; its custom domain (and that DNS record) detach with it. The folder
    and its files are untouched — `ko publish <dir>` brings the site back any time."""
    if not target.strip():  # Path("") is the cwd: an unset `$NAME` must not delete this folder's site
        _die("rm needs a site name or folder", code="usage")
    p = Path(target)
    # a folder only counts when it's an actual publish project (wrangler config or in the
    # registry) — otherwise `rm site` with a stray ./site dir would resolve, via the
    # generic-folder-name rule, to a DIFFERENT worker than the one named
    row = publish_mod.registry().get(str(p.resolve())) if p.is_dir() else None
    name = publish_mod.config_name(p) if p.is_dir() else None
    name = name or (row or {}).get("name") or target
    if name == target and ("/" in target or target.startswith((".", "~"))):
        _die(f"no published folder at {target}", code="usage")
    publish_mod.check_worker_name(name)
    if name != target:
        typer.echo(f"{target} → Worker {name!r}", err=True)
    url = next((r.url for r in publish_mod.published() if r.name == name), None)
    what = f"{name} ({url})" if url else name
    if not yes:
        if sys.stdin.isatty():
            typer.confirm(f"delete Worker {what} from Cloudflare?", abort=True)
        else:
            _die("refusing to delete without a TTY — pass --yes", code="usage")
    try:
        publish_mod.delete_worker(name, force=force)
    except publish_mod.WorkerNotFound:
        if publish_mod.forget(name):
            typer.echo(
                f"{name}: not on Cloudflare — removed from the local registry", err=True
            )
            return
        raise
    publish_mod.forget(name)
    typer.echo(f"deleted {what}", err=True)


# --- prompt helpers ---


def _prompt_names(incomplete: str) -> list[str]:
    return [n for n in prompt_mod.names() if n.startswith(incomplete)]


def _copy_clipboard(text: str) -> None:
    import subprocess

    try:
        subprocess.run(["pbcopy"], input=text.encode(), check=True)
    except (OSError, subprocess.CalledProcessError) as e:
        _die(f"couldn't copy to clipboard (pbcopy): {e}")


# --- prompt command ---


@app.command(
    "prompt",
    short_help="Reusable kickoff briefs and guides ('how I build X').",
    rich_help_panel=PANEL_AI,
)
def prompt_cmd(
    name: str = typer.Argument(
        None, help="brief to print; omit to list all", autocompletion=_prompt_names
    ),
    as_json: bool = typer.Option(False, "--json", help="emit JSON instead of text"),
    copy: bool = typer.Option(
        False, "--copy", help="copy the brief to the clipboard (pbcopy)"
    ),
) -> None:
    """Kickoff briefs — my opinionated 'how I build X' notes to load into an agent.

    Bare `ko prompt` lists them (a table on a TTY, TSV when piped); `ko prompt <name>` prints one.
    Add your own in ~/.config/ko/prompts/*.md — a file there overrides a packaged brief of
    the same name. `--copy` puts the brief on the clipboard; `--json` for structured output.
    """
    if name is None:
        prompts = prompt_mod.list_prompts()
        if not prompts:
            _no_results("no briefs found", as_json)
        if as_json:
            typer.echo(
                json.dumps(
                    [
                        {
                            "name": p.name,
                            "description": p.description,
                            "source": p.source,
                        }
                        for p in prompts
                    ]
                )
            )
            return
        if not sys.stdout.isatty():  # piped: keep the TSV contract
            for p in prompts:
                typer.echo(f"{p.name}\t{p.description}")
            return
        from rich.console import Console
        from rich.table import Table
        from rich.text import Text

        table = Table(box=None, show_header=False, pad_edge=False, padding=(0, 2, 0, 0))
        table.add_column(style="bold cyan", no_wrap=True)
        table.add_column(overflow="fold")
        for p in prompts:
            # Text(), not a markup string: descriptions are prose (and user briefs in
            # ~/.config/ko/prompts/ are arbitrary), so `[llm] model` would be parsed as a
            # style tag and silently render as "  model".
            cell = Text(p.description)
            if p.source == "user":
                cell.append(" (user)", style="dim")
            table.add_row(p.name, cell)
        console = Console(highlight=False)
        console.print(
            "[bold]Briefs to paste into a coding agent[/bold] "
            "[dim]— my stack, my defaults, the parts that bite.[/dim]\n"
        )
        console.print(table)
        console.print(
            "[dim]ko prompt <name> to print one · --copy puts it on the clipboard[/dim]"
        )
        return
    try:
        p = prompt_mod.get_prompt(name)
    except KeyError:
        avail = ", ".join(prompt_mod.names()) or "(none)"
        _die(
            f"no brief named {name!r}. Available: {avail}",
            as_json=as_json,
            code="not_found",
        )
    if copy:
        _copy_clipboard(p.body)
        typer.echo(
            f"Copied '{p.name}' to the clipboard ({len(p.body):,} chars).", err=True
        )
        return
    if as_json:
        _emit_json(p)
        return
    typer.echo(p.body)


# --- mcp commands ---


def _mcp_args(arg: list[str] | None, args_json: str | None, as_json: bool) -> dict:
    """Parse MCP tool args: optional `--args-json` (JSON object or `-` for stdin), overlaid by
    `--arg` (`k=str` for strings, `k:=json` for typed ints/bools/arrays/objects)."""
    args: dict = {}
    if args_json is not None:
        raw = sys.stdin.read() if args_json == "-" else args_json
        try:
            parsed = json.loads(raw)
        except ValueError as e:
            _die(f"bad --args-json: not valid JSON ({e})", as_json=as_json, code="usage")
        if not isinstance(parsed, dict):
            _die("--args-json must be a JSON object", as_json=as_json, code="usage")
        args.update(parsed)
    for a in arg or []:
        # Check `:=` before `=` when `:=` comes first (e.g. `k:={"a":"b=c"}`).
        eq = a.find("=")
        if eq <= 0:
            _die(f"bad --arg {a!r}; expected k=value or k:=<json>", as_json=as_json, code="usage")
        if a[eq - 1] == ":":
            key = a[: eq - 1].strip()
            raw_val = a[eq + 1 :].strip()
            try:
                args[key] = json.loads(raw_val)
            except ValueError as e:
                _die(f"bad JSON in --arg {a!r}: {e}", as_json=as_json, code="usage")
        else:
            args[a[:eq].strip()] = a[eq + 1 :].strip()
    return args


def _mcp_target(server: str, header: list[str] | None, *, as_json: bool = False) -> dict:
    """Parse `-H` headers and resolve a configured MCP server name or URL."""
    try:
        headers = mcp_client_mod.parse_headers(header)
    except mcp_client_mod.MCPTestError as e:
        _die(str(e), as_json=as_json, code="usage")
    try:
        return mcp_client_mod.resolve(server, headers)
    except mcp_client_mod.MCPNotFoundError as e:
        _die(str(e), as_json=as_json, code="not_found")
    except mcp_client_mod.MCPTestError as e:
        _die(str(e), as_json=as_json, code="config")


@mcp_app.command("inspect")
def mcp_inspect(
    server: str = typer.Argument(
        ...,
        help="server name (from ~/.config/ko/mcp.json) or a URL, e.g. http://localhost:5180/mcp",
    ),
    header: list[str] = typer.Option(
        None,
        "--header",
        "-H",
        help="extra header 'Key: Value' (overrides config; e.g. 'Authorization: Bearer ...'); repeatable",
    ),
    tool: str = typer.Option(
        None, "--tool", help="print one tool's full JSON input schema and exit"
    ),
    as_json: bool = typer.Option(False, "--json", help="emit JSON"),
) -> None:
    """Investigate an MCP server: its tools, resources, and prompts (+ capabilities and any server
    instructions). Target a configured name or a raw URL. `--tool <name>` dumps that tool's full
    input schema. On failure it prints the server's real HTTP status + body — so a 503 'not
    configured' is clearly a server issue, not your client. Listings to stdout; banner to stderr.
    """
    spec = _mcp_target(server, header, as_json=as_json)
    try:
        info = mcp_client_mod.inspect(spec)
    except mcp_client_mod.MCPTestError as e:
        _die(str(e), as_json=as_json, code="connect")
    if tool:
        match = next((t for t in info.tools if t.name == tool), None)
        if match is None:
            avail = ", ".join(t.name for t in info.tools) or "(none)"
            _die(
                f"no tool named {tool!r}. Tools: {avail}",
                as_json=as_json,
                code="not_found",
            )
        typer.echo(json.dumps(match.schema, indent=2, default=str))
        return
    if as_json:
        _emit_json(info)
        return
    typer.echo(f"✓ {info.name} v{info.version}  (protocol {info.protocol})", err=True)
    typer.echo(f"  capabilities: {', '.join(info.capabilities) or '(none)'}", err=True)
    if info.instructions:
        typer.echo(f"  instructions: {info.instructions[:200]}", err=True)

    def _section(title: str, items: list, render) -> None:
        if items:
            typer.echo(f"\n{title} ({len(items)}):")
            for it in items:
                typer.echo("  " + render(it))

    _section(
        "TOOLS",
        info.tools,
        lambda t: (
            f"{t.name}({', '.join(t.required)})"
            + (f"  —  {t.description}" if t.description else "")
        ),
    )
    _section(
        "RESOURCES",
        info.resources,
        lambda r: (
            f"{r.uri}"
            + (" [template]" if r.template else "")
            + (f"  —  {r.description}" if r.description else "")
        ),
    )
    _section(
        "PROMPTS",
        info.prompts,
        lambda p: (
            f"{p.name}({', '.join(p.arguments)})"
            + (f"  —  {p.description}" if p.description else "")
        ),
    )
    if not (info.tools or info.resources or info.prompts):
        typer.echo("(server exposes no tools, resources, or prompts)", err=True)


@mcp_app.command("call")
def mcp_call(
    server: str = typer.Argument(..., help="server name (from mcp.json) or URL"),
    tool: str = typer.Argument(..., help="tool name to call (see `ko mcp inspect`)"),
    arg: list[str] = typer.Option(
        None,
        "--arg",
        help="tool argument: `k=value` (string) or `k:=<json>` (int/bool/array/object); repeatable",
    ),
    args_json: str = typer.Option(
        None,
        "--args-json",
        help="JSON object of tool arguments, or `-` to read from stdin (`--arg` overrides keys)",
    ),
    header: list[str] = typer.Option(
        None,
        "--header",
        "-H",
        help="extra header 'Key: Value' (overrides config; e.g. 'Authorization: Bearer ...'); repeatable",
    ),
    as_json: bool = typer.Option(False, "--json", help="emit JSON"),
) -> None:
    """Call one tool on an MCP server and print its result to stdout.
    Use `--arg k=str` for strings, `--arg k:=10` / `--arg flags:=true` for JSON types, or `--args-json '{...}'`."""
    args = _mcp_args(arg, args_json, as_json)
    spec = _mcp_target(server, header, as_json=as_json)
    try:
        out = mcp_client_mod.call(spec, tool, args)
    except mcp_client_mod.MCPTestError as e:
        _die(str(e), as_json=as_json, code="call")
    typer.echo(json.dumps({"tool": tool, "result": out}) if as_json else out)


@mcp_app.command("overview")
def mcp_overview(
    server: str = typer.Argument(..., help="server name (from mcp.json) or URL"),
    header: list[str] = typer.Option(
        None,
        "--header",
        "-H",
        help="extra header 'Key: Value' (overrides config); repeatable",
    ),
    model: str = typer.Option(
        None,
        "--model",
        "-m",
        help="agent model (default: KO_AGENT_MODEL, \\[agents] model, else the medium tier)",
    ),
) -> None:
    """An LLM agent connects to an MCP server, explores it, and summarizes what it's for and what's
    most useful — great for sizing up a server (incl. your own dev server). Makes a (cheap) model call.
    """
    from . import config

    # via the tier table + the documented env → config.toml chain; a hardcoded model
    # string here silently drifted from TIERS once already.
    mdl = model or config.setting(
        "KO_AGENT_MODEL", "agents", "model", models_mod.model_for("medium")
    )
    spec = _mcp_target(server, header)
    try:
        out = mcp_client_mod.overview(spec, models_mod.resolve(mdl))
    except mcp_client_mod.MCPTestError as e:
        _die(str(e), code="overview")
    typer.echo(out)


@mcp_app.command("auth-info")
def mcp_auth_info(
    server: str = typer.Argument(..., help="server name (from mcp.json) or URL"),
    header: list[str] = typer.Option(
        None, "--header", "-H", help="extra header 'Key: Value'; repeatable"
    ),
    as_json: bool = typer.Option(False, "--json", help="emit JSON"),
) -> None:
    """Validate a remote server's OAuth discovery surface BEFORE connecting — the public `.well-known`
    metadata (protected-resource + auth-server), scopes, endpoints, DCR — and flag anything malformed
    (e.g. HTML where JSON should be). Spec-aware (RFC 9728 + RFC 8414). Exit 1 if problems are found.
    """
    spec = _mcp_target(server, header, as_json=as_json)
    if spec.get("transport") != "http":
        _die("auth-info is for remote (http) servers", as_json=as_json, code="usage")
    info = mcp_client_mod.auth_info(spec["url"], spec.get("headers"))
    if as_json:
        typer.echo(json.dumps(info, default=str))
        raise typer.Exit(1 if info.get("problems") else 0)
    typer.echo(
        f"MCP endpoint: HTTP {info.get('mcp_status', '?')}  (auth required: {info.get('requires_auth')})"
    )
    if info.get("www_authenticate"):
        typer.echo(f"  WWW-Authenticate: {info['www_authenticate']}")
    pr = info.get("protected_resource")
    if pr:
        typer.echo(f"\nProtected resource  [{info.get('protected_resource_url')}]")
        typer.echo(f"  resource:     {pr.get('resource')}")
        typer.echo(
            f"  scopes:       {', '.join(pr.get('scopes_supported', [])) or '(none)'}"
        )
        typer.echo(f"  auth servers: {', '.join(pr.get('authorization_servers', []))}")
    for asm in info.get("auth_servers", []):
        typer.echo(f"\nAuth server  [{asm.get('_discovered_at')}]")
        typer.echo(f"  issuer:       {asm.get('issuer')}")
        typer.echo(f"  authorize:    {asm.get('authorization_endpoint')}")
        typer.echo(f"  token:        {asm.get('token_endpoint')}")
        typer.echo(
            f"  registration: {asm.get('registration_endpoint') or '— (no DCR)'}"
        )
        typer.echo(
            f"  scopes:       {', '.join(asm.get('scopes_supported', [])) or '(none)'}"
        )
        typer.echo(
            f"  PKCE S256:    {'S256' in (asm.get('code_challenge_methods_supported') or [])}"
        )
    if info.get("problems"):
        typer.echo("\nPROBLEMS:", err=True)
        for prob in info["problems"]:
            typer.echo(f"  ✗ {prob}", err=True)
        raise typer.Exit(1)
    typer.echo("\n✓ discovery surface looks well-formed", err=True)


def _redact_server(cfg: dict) -> dict:
    """Copy a server config with secret-bearing header/env values masked. (A URL with inline
    userinfo/`?api_key=` isn't touched — don't put secrets in mcp.json URLs; use headers.)
    `ko mcp inspect -H` is how you pass a real token deliberately; `servers --json` never leaks one."""
    SECRET_KEYS = (
        "authorization",
        "token",
        "api-key",
        "apikey",
        "key",
        "secret",
        "password",
    )
    out = dict(cfg)
    for field in ("headers", "env"):
        d = cfg.get(field)
        if isinstance(d, dict):
            out[field] = {
                k: ("***" if any(s in k.lower() for s in SECRET_KEYS) else v)
                for k, v in d.items()
            }
    return out


@mcp_app.command("servers")
def mcp_servers(
    as_json: bool = typer.Option(False, "--json", help="emit JSON"),
) -> None:
    """List MCP servers configured in ~/.config/ko/mcp.json (standard `mcpServers` shape).
    TSV: name, transport, target. Use a name with `ko mcp inspect <name>` / `call <name> <tool>`."""
    try:
        servers = mcp_client_mod.load_servers()
    except mcp_client_mod.MCPTestError as e:
        _die(str(e), as_json=as_json, code="config")
    if not servers:
        typer.echo("no servers in ~/.config/ko/mcp.json (add an `mcpServers` object)", err=True)
        if as_json:
            typer.echo("{}")
        raise typer.Exit(0)
    if as_json:
        # load_servers() expands ${ENV} placeholders, so headers/env carry live secrets —
        # redact them before printing to stdout (which gets piped/logged).
        typer.echo(json.dumps({n: _redact_server(c) for n, c in servers.items()}))
        return
    for name, cfg in sorted(servers.items()):
        if cfg.get("command"):
            kind, target = "stdio", " ".join([cfg["command"], *cfg.get("args", [])])
        else:
            kind, target = "http", cfg.get("url", "?")
        typer.echo(f"{name}\t{kind}\t{target}")


@app.command(
    "billing",
    short_help="Pay-as-you-go API balances (AI Gateway, OpenRouter).",
    rich_help_panel=PANEL_META,
)
def billing(
    as_json: bool = typer.Option(False, "--json", help="emit JSON"),
) -> None:
    """Balance + recent usage across paid services (read-only): AI Gateway, OpenRouter."""
    balances = [fn() for fn in billing_mod.PROVIDERS]
    if as_json:
        payload = [b.as_json() for b in balances]
        typer.echo(json.dumps(payload, default=str))
        return
    for b in balances:
        if b.error:
            typer.echo(f"{b.provider:12} {b.error}", err=True)
            continue
        left = f"${b.remaining:.2f} left" if b.remaining is not None else "—"
        of = f"  (of ${b.total:.0f}; ${b.used:.2f} used)" if b.total is not None else ""
        trend = f"  · {b.trend}" if b.trend else ""
        acct = f"  [{b.account}]" if b.account else ""
        typer.echo(f"{b.provider:12}{acct}  {left}{of}{trend}")
        if b.key_limit is not None:
            # The key's own cap. Printed second because it's the one that actually stops
            # calls — an exhausted key 403s while the account line above still looks fine.
            state = "CAP REACHED — calls will fail" if b.key_capped else f"${b.key_left:.2f} left"
            expires = f"; expires {b.key_expires[:10]}" if b.key_expires else ""
            typer.echo(
                f"{'':12}  key cap ${b.key_limit:.0f}: ${b.key_used:.2f} used, {state}{expires}",
                err=b.key_capped,
            )


def _local_time(d, today) -> str:
    d = d.astimezone()
    return d.strftime("today %H:%M") if d.date() == today else d.strftime("%a %-d %b %H:%M")


def _money(v: float) -> str:
    return f"${v:,.0f}" if v >= 10 else f"${v:,.2f}"


def _tally_cells(t) -> list[str]:
    return [_big(t.calls), _big(t.tokens), _money(t.cost)]


@app.command(
    "usage",
    short_help="Coding-agent subscription limits, local token spend, and credits.",
    rich_help_panel=PANEL_META,
)
def usage(
    as_json: bool = typer.Option(False, "--json", help="emit JSON"),
    refresh: bool = typer.Option(False, "--refresh", help="re-read limits and local usage now, not the 15-minute cache"),
) -> None:
    """Coding-agent subscriptions: limits used and where they're heading (all devices), plus this
    Mac's agent calls, tokens and API-price cost: today, this month, the last week; then what's
    left on the pay-as-you-go balances (AI Gateway, OpenRouter). Runs tokscale."""
    u = usage_mod.usage(refresh=refresh)
    for head, why_by in (("no {} limits", u.missing_why), ("{} limits are the last reading", u.kept_why)):
        for p, why in why_by.items():
            more = f" — see `bunx {usage_mod.TOKSCALE} usage --light`" if why.startswith("unknown") else ""
            typer.echo(f"{head.format(p)}: {why} (tokscale){more}", err=True)
    if as_json:
        def iso(d):
            return d.isoformat() if d else None

        _emit_json({
            "limits": [
                {
                    "provider": lim.provider, "plan": lim.plan, "name": lim.name, "used": lim.used,
                    "resets_at": iso(lim.resets_at),
                    "window_hours": lim.window.total_seconds() / 3600 if lim.window else None,
                    "cached": lim.cached, "no_allowance": lim.no_allowance, "as_of": iso(lim.now), "elapsed": lim.elapsed, "at_reset": lim.at_reset, "runs_out": iso(lim.runs_out),
                    "days_early": lim.days_early, "ran_out": lim.ran_out, "too_early": lim.too_early, "reset_since": lim.reset_since,
                    "left": lim.left, "days_left": lim.days_left, "even": lim.even,
                    "per_day_left": lim.per_day_left, "per_day_now": lim.per_day_now,
                }
                for lim in u.limits
            ],
            "local": {
                "month_start": iso(u.month_start), "today": iso(u.today), "month_days": u.days,
                "agents": [asdict(a) for a in u.agents],
                "days": [
                    {"date": iso(d.date), **asdict(d.total), "agents": {n: asdict(t) for n, t in d.agents.items()}}
                    for d in u.days_back
                ],
                "total": u.month_total, "per_day": u.per_day, "month_pace": u.month_pace,
            },
            "missing": u.missing, "missing_why": u.missing_why, "kept_why": u.kept_why,
            "balances": [b.as_json() for b in u.balances],
        })
        return
    started = [lim for lim in u.limits if lim.used and not lim.no_allowance]
    idle = [lim for lim in u.limits if not lim.used]
    none = [lim for lim in u.limits if lim.no_allowance]
    typer.echo("Limits, every device")
    rows = [["", "used", "even", "resets", "%/day left", "at this pace"]]
    if not started:
        rows = []
    for lim in started:
        name = " · ".join(x for x in (lim.provider, lim.plan, lim.name) if x)
        if lim.reset_since:
            pace = "reset since this reading"
        elif lim.ran_out:
            pace = f"ran out {_local_time(lim.runs_out, u.today)}" if lim.runs_out else "ran out"
        elif lim.runs_out:
            pace = f"runs out {_local_time(lim.runs_out, u.today)}"
            if lim.days_early is not None:
                pace += f", {lim.days_early:.1f} days early"
        elif lim.too_early:
            pace = "too early to tell"
        elif lim.at_reset is not None:
            pace = f"~{lim.at_reset:.0f}% at reset"
        else:
            pace = "–"
        if lim.cached:
            pace += f" (cached {_local_time(lim.now, u.today)})"
        resets = _local_time(lim.resets_at, u.today) if lim.resets_at else "–"
        even = f"{lim.even:.0f}%" if lim.even is not None else "–"
        daily = f"{lim.per_day_left:.0f}%" if lim.per_day_left is not None else "–"
        if lim.per_day_now is not None:
            daily += f" (now {lim.per_day_now:.0f}%)"
        rows.append([name, f"{lim.used:.0f}%", even, resets, daily, pace])
    for line in _table(rows) if rows else []:
        typer.echo(f"  {line}")
    if idle:
        names = dict.fromkeys(f"{lim.provider} {lim.name.split(' · ')[0]}" for lim in idle)
        typer.echo("  unused: " + ", ".join(names))
    if none:
        typer.echo("  not in plan: " + ", ".join(f"{lim.provider} {lim.name}" for lim in none))
    typer.echo("")
    typer.echo(f"This Mac, at API prices ({u.today:%B}: {u.days} days so far)")
    rows = [["", "today", "", "", "", f"{u.today:%B}", "", ""], ["", "calls", "tokens", "cost", "", "calls", "tokens", "cost"]]
    today, month = usage_mod.Tally(), usage_mod.Tally()
    for a in u.agents:
        rows.append([a.name, *_tally_cells(a.today), "", *_tally_cells(a.month)])
        for total, part in ((today, a.today), (month, a.month)):
            total.calls, total.tokens, total.cost = total.calls + part.calls, total.tokens + part.tokens, total.cost + part.cost
    rows.append(["total", *_tally_cells(today), "", *_tally_cells(month)])
    for line in _table(rows):
        typer.echo(f"  {line}")
    typer.echo(f"  {_money(u.per_day)}/day, on pace for {_money(u.month_pace)} in {u.today:%B}")
    typer.echo("")
    typer.echo("Last 7 days, every agent")
    top = max((d.total.cost for d in u.days_back), default=0) or 1
    rows = [[f"{d.date:%a %-d}", _money(d.total.cost), "█" * round(20 * d.total.cost / top) or "·",
             f"{_big(d.total.calls)} calls", f"{_big(d.total.tokens)} tokens"]
            for d in u.days_back]
    for line in _table(rows):
        typer.echo(f"  {line}")
    if u.balances:
        typer.echo("")
        typer.echo("Credits")
        for b in u.balances:
            if b.error:
                typer.echo(f"  {b.provider}: {b.error}")
                continue
            left = f"${b.remaining:.2f} left" if b.remaining is not None else "—"
            cap = "; key cap reached, calls will fail" if b.key_capped else ""
            typer.echo(f"  {b.provider}: {left}{cap}")


# --- brief command (root-level) ---


@app.command(
    "brief",
    short_help="Morning brief: calendar + unread email + HN + AI papers.",
    rich_help_panel=PANEL_EVERYDAY,
)
def brief_cmd(
    raw: bool = typer.Option(
        False, "--raw", help="print gathered sections verbatim, skip the LLM entirely"
    ),
    model: str = typer.Option(
        None,
        "--model",
        "-m",
        help="model for synthesis (default: KO_DEFAULT_MODEL or the basic tier)",
        autocompletion=_available_models,
    ),
) -> None:
    """Morning brief: calendar + unread email + HN top 10 + AI papers → LLM synthesis.
    Prioritizes, not just concatenates — actionable email is triaged out of newsletter noise.

    Sources are best-effort: a misconfigured or unauthenticated source (e.g. no Google
    auth) becomes a one-liner note rather than an error. Use --raw to inspect gathered
    data or skip the LLM.

    Sends calendar and email content to the configured LLM. Use --raw for a local-only view.
    """
    sections = brief_mod.gather()

    if raw:
        typer.echo(brief_mod.render_raw(sections))
        return

    # If every section is a failure note (starts with '('), die cleanly rather than
    # paying for an empty synthesis. A section is a note if its text is a single-line
    # error note matching the _try() pattern.
    meaningful = [
        (t, txt)
        for t, txt in sections
        if not (txt.startswith(f"({t}:") and "\n" not in txt)
    ]
    if not meaningful:
        _die(
            "all sources failed — run `ko brief --raw` to see details, "
            "or check `ko doctor` for auth/key issues"
        )

    content = brief_mod.render_raw(sections)
    typer.echo("[gathering brief…]", err=True)
    result = llm_mod.run(brief_mod.BRIEF_SYSTEM, stdin=content, model=model)
    typer.echo(result)
    if llm_mod.last_cost:
        typer.echo(llm_mod.last_cost.note, err=True)


# --- wa: WhatsApp via wacli (ko is a linked device) ---

wa_mod = lazy("whatsapp")

wa_app = _NetTyper(
    help=(
        "WhatsApp via wacli (a linked device; `wacli auth` once). Bare `ko wa` lists recent chats; "
        "`ko wa <chat>` reads one; also search, who (a group's people), get (a file; -t transcribes), "
        "send, me (message KO), sync. Reads wacli's local archive, syncing first (~8s) when it's over 15 min old "
        "(`\\[whatsapp] sync_after`); "
        "`ko wa sync` for the very latest. Anything else (reactions, polls, groups, edits): `wacli --help`."
    ),
)
app.add_typer(
    wa_app,
    name="wa",
    short_help="WhatsApp: chats, read, search, get files, send (via wacli).",
    rich_help_panel=PANEL_EVERYDAY,
)
app.add_typer(wa_app, name="whatsapp", hidden=True)

_WA_JSON = typer.Option(False, "--json", help="JSON instead of text")
_WA_SINCE = typer.Option(None, "--since", "-s", help="only newer than this: 24h, 7d, 2w or YYYY-MM-DD")
_WA_FROM = typer.Option(None, "--from", "-f", help="sender: part of a contact name, or a phone number")


def _wa_note() -> None:
    """Sync first if the archive is stale (no running `sync --follow`); any note to stderr."""
    note = wa_mod.freshen()
    if note:
        typer.echo(note, err=True)


def _wa_line(m, *, chat: bool) -> str:
    """One message as a transcript line; media lines end with the `ko wa get` that fetches it."""
    who = f"{m.chat} · {m.sender}" if chat and m.chat != m.sender else m.sender
    body = m.text.replace("\n", "\n    ")
    if m.reaction:
        body = f"reacted {m.reaction}"
    if m.reply_to:
        body = f"↩ “{m.reply_to}” {body}"
    if m.media:
        what = " ".join(x for x in (m.media, m.filename) if x)
        flag = " -t" if m.media == "audio" else ""  # voice notes: transcribe straight away
        body = f"{body} [{what} → ko wa get {m.chat_jid} {m.id}{flag}]".strip()
    fwd = " (fwd)" if m.forwarded else ""
    body = body or "[no content here]"
    return f"{m.when}  {who}{fwd}: {body}"


@wa_app.command("chats")
def wa_chats(
    query: str = typer.Argument(None, help="part of a chat name"),
    n: int = typer.Option(20, "-n", help="how many chats"),
    unread: bool = typer.Option(False, "--unread", "-u", help="unread chats only"),
    as_json: bool = _WA_JSON,
) -> None:
    """Recent chats, pinned first (TSV: last message, unread count, kind, name). Bare `ko wa` runs this."""
    _wa_note()
    found = wa_mod.chats(n=n, query=query, unread=unread)
    if not found:
        _no_results("no chats", as_json)
    if as_json:
        _emit_json(found)
        return
    for c in found:
        kind = f"{c.kind} pinned" if c.pinned else c.kind
        typer.echo(f"{c.last}\t{c.unread or ''}\t{kind}\t{_tsv_cell(c.name)}")


@wa_app.command("read")
def wa_read(
    chats: list[str] = typer.Argument(None, help="chat(s): part of a name, a phone number or JID; omit with --from for all chats"),
    n: int = typer.Option(30, "-n", help="how many messages (the latest)"),
    since: str = _WA_SINCE,
    sender: str = _WA_FROM,
    as_json: bool = _WA_JSON,
) -> None:
    """Latest messages, oldest first; several chats merge into one timeline. `ko wa <chat>...` is a
    shortcut; `ko wa --from <name>` reads one person across chats. Protocol rows are left out."""
    _wa_note()
    msgs = wa_mod.read(chats, n=n, since=since, sender=sender)
    if not msgs:
        _no_results("no messages", as_json)
    if as_json:
        _emit_json(msgs)
        return
    for m in msgs:
        typer.echo(_wa_line(m, chat=len(chats or []) != 1))
    if len(msgs) == n:
        typer.echo(f"(the latest {n}; -n for more)", err=True)


@wa_app.command("search")
def wa_search(
    query: list[str] = typer.Argument(..., help="words to find (full-text)"),
    chats: list[str] = typer.Option(None, "--chat", "-c", help="only this chat (part of its name); repeat for several"),
    sender: str = _WA_FROM,
    n: int = typer.Option(20, "-n", help="max results"),
    since: str = _WA_SINCE,
    as_json: bool = _WA_JSON,
) -> None:
    """Search messages across chats, newest first."""
    _wa_note()
    msgs = wa_mod.search(" ".join(query), chats, n=n, since=since, sender=sender)
    if not msgs:
        _no_results("no matches", as_json)
    if as_json:
        _emit_json(msgs)
        return
    for m in msgs:
        typer.echo(_wa_line(m, chat=True))


@wa_app.command("who")
def wa_who(
    group: str = typer.Argument(..., help="the group: part of its name, or its JID"),
    phones: bool = typer.Option(False, "--phones", help="phone numbers too, and people with no saved name"),
    as_json: bool = _WA_JSON,
) -> None:
    """Who is in a group (TSV): the @Name that tags each person in `ko wa send`, then admin or me."""
    found = wa_mod.people(wa_mod.resolve_chat(group))
    unnamed = sum(not p.name for p in found)
    if as_json:
        _emit_json([
            {"tag": f"@{p.name}" if p.name else f"@{p.number}" if phones else "", "name": p.name, "admin": p.admin, "me": p.me}
            | ({"phone": p.phone} if phones else {})
            for p in found
        ])
        return
    for p in found:
        if p.name or phones:
            role = ", ".join(r for r, on in (("me", p.me), ("admin", p.admin)) if on)
            typer.echo("\t".join([_tsv_cell(f"@{p.name or p.number}"), role, *([p.phone] if phones else [])]))
    if unnamed and not phones:
        typer.echo(f"({unnamed} more with no saved name; --phones lists them)", err=True)


@wa_app.command("get")
def wa_get(
    chat: str = typer.Argument(..., help="the chat (JID as printed by read/search, or part of its name)"),
    msg_id: str = typer.Argument(..., help="message id"),
    output: str = typer.Option(None, "--output", "-o", help="file or folder (default: ko's cache, wa/)"),
    transcribe: bool = typer.Option(False, "--transcribe", "-t", help="voice note → English text (Urdu translated; cached)"),
    as_json: bool = _WA_JSON,
) -> None:
    """Download a message's file or photo; prints its local path. Read/search lines show the command."""
    path = wa_mod.download(chat, msg_id, output)
    if transcribe:
        text = wa_mod.transcribe(path)
        if llm_mod.last_cost:
            typer.echo(llm_mod.last_cost.note, err=True)
        if as_json:
            _emit_json({"path": path, "text": text})
            return
        typer.echo(f"{path}", err=True)
        typer.echo(text)
        return
    if as_json:
        _emit_json({"path": path})
        return
    typer.echo(path)


@wa_app.command("send")
def wa_send(
    to: str = typer.Argument(..., help="chat: part of its name, a phone number or JID"),
    text: str = typer.Argument("", help="message text, or the caption with --file; `-` reads stdin"),
    file: Path = typer.Option(None, "--file", help="send a picture, video or document", exists=True, dir_okay=False),
    reply_to: str = typer.Option(None, "--reply-to", help="message id to quote"),
    no_tags: bool = typer.Option(False, "--no-tags", help="send every @ as plain text"),
    yes: bool = typer.Option(False, "--yes", "-y", help="skip the confirm (required when not a TTY)"),
    as_json: bool = _WA_JSON,
) -> None:
    """Send a text or a file. OPT-IN: refuses unless `\\[whatsapp] allow_send = true` in config.toml
    or KO_WA_SEND=1; confirms first, showing the resolved chat.

    Formatting: *bold*  _italic_  ~strike~  `code`  ```block```
    Line starts: `- ` bullet, `1. ` numbered, `> ` quote
    Tag people in a group: `@Name` as `ko wa who <group>` lists them; an unknown or unclear name stops the send
    Picture: `ko wa send <chat> "caption" --file pic.jpg`"""
    wa_mod.require_send()  # before resolving, so a disabled send fails fast
    if text == "-":
        text = sys.stdin.read()
    target = wa_mod.resolve_chat(to)
    label = f"{target.name} ({target.jid})" if hasattr(target, "jid") else target
    body, tags = (text, []) if no_tags or not wa_mod.has_tags(target, text) else wa_mod.tag(target, text)
    wa_mod.check_caption(file, tags)
    tagging = f", tagging {', '.join(p.name or p.number for p in tags)}" if tags else ""
    if not yes:
        preview = text if len(text) <= 200 else text[:200] + "…"
        what = f"{file.name} with caption {preview!r}" if file and text else file.name if file else repr(preview)
        prompt = f"send to {label}{tagging}: {what}?"
        if sys.stdin.isatty():
            typer.confirm(prompt, abort=True)
        else:
            typer.echo(f"{prompt} refusing without a TTY — pass --yes", err=True)
            raise typer.Exit(2)
    result = wa_mod.send(target, body, file=str(file) if file else None, reply_to=reply_to, tags=tags)
    if as_json:
        _emit_json(result)
        return
    typer.echo(f"sent to {label}{tagging}", err=True)
    if result.get("store_warning"):
        typer.echo(f"sent, but not recorded locally: {result['store_warning']} — don't resend", err=True)


@wa_app.command("me")
def wa_me(
    text: str = typer.Argument("", help="message (WhatsApp formatting, see `ko wa send -h`); `-` reads stdin; omit to read replies"),
    file: Path = typer.Option(None, "--file", help="attach a photo, PDF or other file", exists=True, dir_okay=False),
    title: str = typer.Option(None, "--title", "-t", help="a few words on what it's about"),
    n: int = typer.Option(10, "-n", help="with no text: how many recent messages to read"),
    as_json: bool = _WA_JSON,
) -> None:
    """Message KO on WhatsApp, headed with the project and agent; no send gate (it only reaches KO).
    Bare `ko wa me` reads that chat, KO's replies included (↩ shows what each answers).
    Example: `ko wa me "Draft ready: *invoice summary*" -t invoices --file out.pdf`"""
    if text == "-":
        text = sys.stdin.read()
    if not text and not file:
        _wa_note()
        msgs = wa_mod.read(wa_mod.my_jid(), n=n)
        if not msgs:
            _no_results("no messages", as_json)
        if as_json:
            _emit_json(msgs)
            return
        for m in msgs:
            typer.echo(_wa_line(m, chat=False))
        return
    result = wa_mod.send_me(text, file=str(file) if file else None, title=title)
    if as_json:
        _emit_json(result)
        return
    typer.echo(f"sent to KO: {result.get('id', '')}", err=True)


@wa_app.command("sync")
def wa_sync() -> None:
    """Fetch new messages once (a few seconds); a no-op while `wacli sync --follow` runs."""
    typer.echo(wa_mod.sync(), err=True)
