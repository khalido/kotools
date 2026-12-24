"""ko — CLI entry point."""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

import typer

from . import (  # noqa: F401  — triggers sub-app self-registration
    cli_ai,
    cli_doctor,
    cli_google,
    cli_web,
    config,
    dirs,
)
from ._cli_shared import (  # noqa: F401 — re-exported for tests
    PANEL_META,
    _die,
    _die_from,
    _fmt_day,
    _NetTyper,
    _no_results,
    _reject_group_flags,
    _tsv_cell,
    app,
)
from .cli_ai import (  # needed by main()'s bare-arg dispatcher
    models_app,
    publish_app,
    tt_app,
    wa_app,
)

# Re-export group-local helpers that tests import via ko.cli
from .cli_google import _norm_block, _parse_cells, _short_from, contacts_app  # noqa: F401
from .cli_web import (  # needed by main()'s bare-arg dispatcher
    arxiv_app,
    flight_app,
    hf_app,
    hn_app,
    pkg_app,
    polymarket_app,
    reddit_app,
    x_app,
    yt_app,
)

# Keep literal matching refs.DEFAULT_JOBS so `ko.refs` stays lazy until `ko refs` runs.
REFS_JOBS = 8


def _version_callback(value: bool) -> None:
    if value:
        from importlib.metadata import version

        typer.echo(f"ko {version('kotools')}")
        raise typer.Exit()


@app.callback()
def _startup(
    version: bool = typer.Option(
        None, "--version", "-V", callback=_version_callback, is_eager=True, help="show version and exit"
    ),
) -> None:
    """Runs before every command: make config.toml [keys] available as env vars."""
    import os

    from . import config

    # pydantic-ai ≥2.51 prints an ASCII-art Logfire ad before the first agent run; stderr is
    # for notes an agent can act on, so ko opts out (a real env var still wins).
    os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")
    # google-genai (≥2.25) warns once per process about "automatic function calling" on every
    # pydantic-ai Gemini call — advice to a library author, not to whoever ran `ko llm`.
    import logging

    logging.getLogger("google_genai.models").setLevel(logging.ERROR)
    config.load_keys_into_env()


# --- refs: reference-repo folder manager ---

refs_app = _NetTyper(
    help="Manage the ~/code/refs folder of read-only reference repos. Bare `ko refs` = pull "
    "all clones (parallel, --ff-only). Also: setup (bootstrap the baked-in set), add <url>, list.",
    invoke_without_command=True,
)
app.add_typer(
    refs_app,
    name="refs",
    short_help="Manage ~/code/refs read-only reference repo clones.",
    rich_help_panel=PANEL_META,
)


def _refs_pull(yes: bool, jobs: int) -> None:
    import sys
    import textwrap

    from . import refs as refs_mod

    base = refs_mod.refs_dir()
    if not base.is_dir():
        _die(f"refs dir {base} does not exist — run `ko refs setup` first")
    repos, skipped = refs_mod.find_repos(base)
    if not repos:
        _no_results(f"no git repos in {base}", False)
    typer.echo(f"Found {len(repos)} git repos in {base}:", err=True)
    typer.echo(
        textwrap.fill(
            ", ".join(repos), width=80, initial_indent="  ",
            subsequent_indent="  ", break_on_hyphens=False,
        ),
        err=True,
    )
    # confirm only on a TTY — agents/pipes proceed (an --ff-only pull of read-only
    # clones is safe, and the agent contract bans interactive prompts)
    if not yes and sys.stdin.isatty():
        confirm = input("Proceed with update? [Y/n] ").strip().lower()
        if confirm and not confirm.startswith("y"):
            typer.echo("Aborted.", err=True)
            raise typer.Exit(0)
    results = []
    for res in refs_mod.pull_all(base, repos, jobs=jobs):
        if res.change:
            typer.echo(f"{res.repo}: {res.change}")  # stdout: what actually moved
        elif not res.ok:
            status = refs_mod.http_status(res.error)
            if status:  # one line; the transport error is identical across repos
                typer.echo(f"{res.repo}: FAILED (HTTP {status})", err=True)
            else:
                typer.echo(f"{res.repo}: FAILED", err=True)
                typer.echo(res.error, err=True)
        results.append(res)
    updated = sum(1 for r in results if r.change)
    failed = [r.repo for r in results if not r.ok]
    parts = [f"{updated} updated", f"{len(results) - updated - len(failed)} already up to date"]
    if failed:
        parts.append(f"{len(failed)} failed ({', '.join(failed)})")
    typer.echo(", ".join(parts), err=True)
    forbidden = [r for r in results if not r.ok and refs_mod.http_status(r.error) == 403]
    if forbidden:
        typer.echo(f"{len(forbidden)} repo(s) got 403. {refs_mod.GITHUB_403_HINT}", err=True)
    if skipped:
        typer.echo(f"Skipped {len(skipped)} non-git dir(s): {', '.join(skipped)}", err=True)
    if failed:
        raise typer.Exit(1)


@refs_app.callback()
def refs_main(
    ctx: typer.Context,
    yes: bool = typer.Option(False, "--yes", "-y", help="skip the confirm prompt (TTY only; pipes never prompt)"),
    jobs: int = typer.Option(REFS_JOBS, "--jobs", "-j", help="max concurrent pulls"),
) -> None:
    """Bare `ko refs` = pull all reference repos (same as `ko refs pull`)."""
    if ctx.invoked_subcommand:
        _reject_group_flags(ctx, yes="--yes", jobs="--jobs")
        return
    _refs_pull(yes, jobs)


@refs_app.command("pull")
def refs_pull(
    yes: bool = typer.Option(False, "--yes", "-y", help="skip the confirm prompt (TTY only; pipes never prompt)"),
    jobs: int = typer.Option(REFS_JOBS, "--jobs", "-j", help="max concurrent pulls"),
) -> None:
    """Update all clones: parallel `git pull --ff-only --prune`; prints only repos whose
    HEAD actually moved (`repo: old -> new` via git describe). Exit 1 if any failed."""
    _refs_pull(yes, jobs)


@refs_app.command("setup")
def refs_setup() -> None:
    """Idempotent bootstrap: create the refs dir, write its CLAUDE.md (only if missing —
    it accumulates takeaways), clone every baked-in + refs.txt repo not already present."""
    from . import refs as refs_mod

    base = refs_mod.refs_dir()
    base.mkdir(parents=True, exist_ok=True)
    if refs_mod.write_claude_md(base):
        typer.echo(f"wrote {refs_mod.claude_md(base)}", err=True)
    urls = [url for _, url, _ in refs_mod.BAKED_REPOS] + refs_mod.extra_repos()
    cloned, present, failed = [], [], []
    for url in urls:
        name = refs_mod.repo_name(url)
        if (base / name).exists():
            present.append(name)
            continue
        res = refs_mod.clone(base, url)
        if res.ok:
            cloned.append(name)
            typer.echo(f"cloned {name}")
        else:
            failed.append(name)
            typer.echo(f"{name}: FAILED", err=True)
            typer.echo(res.error, err=True)
    parts = [f"{len(cloned)} cloned", f"{len(present)} already present"]
    if failed:
        parts.append(f"{len(failed)} failed ({', '.join(failed)})")
    typer.echo(", ".join(parts), err=True)
    if failed:
        raise typer.Exit(1)


@refs_app.command("add")
def refs_add(
    url: str = typer.Argument(..., help="git URL or GitHub `owner/repo` shorthand, e.g. sveltejs/kit"),
    note: str = typer.Option(
        "(no deep dive yet)", "--note", help="one-line note for the CLAUDE.md repo list"
    ),
) -> None:
    """Clone a repo into the refs dir, remember it in ~/.config/ko/refs.txt (so `setup`
    restores it on any machine), and stub an entry in the folder's CLAUDE.md."""
    from . import refs as refs_mod

    try:
        url = refs_mod.normalize_url(url)
        name = refs_mod.repo_name(url)
    except ValueError as e:
        _die(str(e), code="usage")
    base = refs_mod.refs_dir()
    base.mkdir(parents=True, exist_ok=True)
    if (base / name).exists():
        _die(f"{base / name} already exists")
    res = refs_mod.clone(base, url)
    if not res.ok:
        typer.echo(res.error, err=True)
        _die(f"clone failed for {url}")
    refs_mod.append_claude_entry(base, url, note)
    remembered = refs_mod.remember_extra(url)
    typer.echo(f"cloned {name}")
    typer.echo(
        f"[noted in CLAUDE.md{'; remembered in ' + str(refs_mod.extras_file()) if remembered else ''}]",
        err=True,
    )


@refs_app.command("list")
def refs_list(
    as_json: bool = typer.Option(False, "--json", help="emit JSON instead of TSV"),
) -> None:
    """All cloned refs (TSV: name, version via git describe, origin URL)."""
    from . import refs as refs_mod

    base = refs_mod.refs_dir()
    if not base.is_dir():
        _no_results(f"refs dir {base} does not exist — run `ko refs setup`", as_json)
    repos, _ = refs_mod.find_repos(base)
    if not repos:
        _no_results(f"no git repos in {base}", as_json)
    rows = [
        {"name": r, "version": refs_mod.describe(base, r), "origin": refs_mod.origin_url(base, r)}
        for r in repos
    ]
    if as_json:
        import json

        typer.echo(json.dumps(rows))
        return
    for row in rows:
        typer.echo(f"{row['name']}\t{row['version']}\t{row['origin']}")


@app.command(
    "logs",
    short_help="Recent ko command log events and errors (JSONL).",
    rich_help_panel=PANEL_META,
)
def logs_cmd(
    n: int = typer.Option(20, "--n", "-n", help="how many recent events"),
    errors: bool = typer.Option(False, "--errors", help="only failed commands (warnings + errors)"),
    as_json: bool = typer.Option(False, "--json", help="emit JSON: every field each event carried"),
) -> None:
    """Recent ko commands from the local log: what ran, who ran it, cost, and why it failed.
    ✗ = error (something broke), ! = warning (a fix the user can make). Off: `\\[logs] enabled = false` in config.toml.

    --json fields: ts, level, cmd, argv, exit_code, duration_ms, error, error_msg, model, cost_usd, …
    """
    import json as _json

    from . import logs as logs_mod

    events = logs_mod.recent(n, errors_only=errors)
    if not events:
        _no_results("no logs yet", as_json)
    if as_json:
        typer.echo(_json.dumps(events, default=str))
        return
    for e in events:
        ts = e.get("ts", "")[:19].replace("T", " ")
        mark = {"error": "✗", "warning": "!"}.get(e.get("level"), " ")
        what = e.get("argv") or e.get("cmd") or e.get("event", "")
        what = what if len(what) <= 48 else what[:47] + "…"
        dur = e.get("duration_ms")
        parts = [f"exit={e.get('exit_code', '?')}", f"{dur}ms" if dur is not None else ""]
        if (usd := e.get("cost_usd")) is not None:
            cost = "free" if e.get("cost_source") == "free" else f"${usd:.4f}" if usd >= 0.0001 else "<$0.0001"
            parts.append(cost + f" {e.get('model', '')}".rstrip())
        if e.get("caller"):
            parts.append(str(e["caller"]).split("_")[0])
        if e.get("error"):
            msg = e.get("error_msg") or ""
            msg = msg if len(msg) <= 80 else msg[:79] + "…"  # full text in --json
            parts.append(f"{e['error']}: {msg}" if msg else e["error"])
        typer.echo(f"{mark} {ts}  {what:48}  " + "  ".join(p for p in parts if p))


def _prune_commands(root: typer.Typer, allow: frozenset[str] | None) -> set[str]:
    """Drop every top-level command/group not in `allow` (None = keep all), in place; return the
    names dropped, so calling one can say it is turned off rather than unknown.

    A hidden alias follows its command: entries sharing a callback (commands) or a sub-app
    (groups) count as one, so `enabled = ["fetch"]` keeps `webfetch` too. Raises ConfigError for a
    name that matches nothing, and for an alias in place of its command (`odds` for
    `polymarket`): config.command_enabled() sees only the listed names, so `ko ai` and doctor
    would disagree with the CLI."""
    if allow is None:
        return set()

    def name(info) -> str:
        return info.name or info.callback.__name__.replace("_", "-")  # Typer's default name

    def target(info) -> int:
        return id(getattr(info, "typer_instance", None) or info.callback)

    entries = [*root.registered_commands, *root.registered_groups]
    known = {name(e) for e in entries}
    where = f"[commands] enabled in {dirs.config_dir() / 'config.toml'}"
    if unknown := sorted(allow - known - config.ALWAYS_ON):
        raise config.ConfigError(f"{where}: unknown command(s) {', '.join(unknown)}. Valid: {', '.join(sorted(known))}")
    canonical = {target(e): name(e) for e in entries if not e.hidden}
    if aliases := sorted(
        f"{name(e)} → {canonical[target(e)]}"
        for e in entries
        if e.hidden and name(e) in allow and target(e) in canonical
    ):
        raise config.ConfigError(f"{where}: list the command, not its alias: {', '.join(aliases)}")
    kept = {target(e) for e in entries if name(e) in allow}
    root.registered_commands[:] = [c for c in root.registered_commands if target(c) in kept]
    root.registered_groups[:] = [g for g in root.registered_groups if target(g) in kept]
    _group_paths.cache_clear()
    return {name(e) for e in entries if target(e) not in kept}


def _cmd_label(args: list[str]) -> str:
    """The command label for logging and grouping: the group/command + a *validated* subcommand
    only, so an arg value never becomes the label — `ko exa search rust` is `exa search`. (The
    args themselves go to the log's `argv` field.)"""
    toks = [a for a in args if not a.startswith("-")]
    if not toks:
        return "(root)"
    head = toks[0]
    if len(toks) > 1:
        grp = next((g for g in app.registered_groups if g.name == head), None)
        if grp is not None and toks[1] in {c.name for c in grp.typer_instance.registered_commands}:
            return f"{head} {toks[1]}"
    return head


@lru_cache(maxsize=1)
def _group_paths() -> frozenset[tuple[str, ...]]:
    """Every arg path that names a Typer *group* rather than a leaf command, nested groups
    included: ('exa',), ('gmail',), ('gmail','draft'), ('agent','sessions')… plus the empty
    path for the root, so bare `ko help` resolves too."""
    paths: set[tuple[str, ...]] = {()}

    def walk(t: typer.Typer, prefix: tuple[str, ...]) -> None:
        for g in t.registered_groups:
            path = (*prefix, g.name)
            paths.add(path)
            walk(g.typer_instance, path)

    walk(app, ())
    return frozenset(paths)


def _first_pos(args: list[str], start: int, value_opts: frozenset[str]) -> tuple[int, bool]:
    """Index of the first positional token from `start`, skipping option flags.
    Returns `(idx, saw_ddash)` (`idx == len(args)` when all remaining tokens are options)."""
    j = start
    while j < len(args):
        tok = args[j]
        if tok == "--":
            return j + 1, True
        if tok in value_opts:
            j += 2
        elif tok.startswith("-"):
            j += 1
        else:
            return j, False
    return j, False


def _route(args: list[str]) -> list[str]:
    """Deterministic bare-argument routing (explicit command names always win). Pure:
    takes the args after the program name, returns the rewritten list. Shortcuts:
    trailing `help` == `--help` at group level only; `ko <url>` -> `fetch <url>`;
    `ko <file>` -> `doc <file>`; `ko x <name>` -> `x list <name>`; `ko x <post-url>` -> `x post <post-url>`; `ko tt <name>` ->
    `tt items <name>`; `ko yt <url>` -> `yt transcript <url>`; `ko hn [id]` -> `top`/`item`;
    `ko hf [id]` -> `top`/`info`; `ko pkg <name>` -> `pkg info <name>`;
    `ko polymarket [words]` -> `top`/`search`; `ko publish [dir]` -> `publish up [dir]`;
    `ko flight EK414` -> `flight status EK414`, `ko flight SYD` -> `flight board SYD`."""
    args = list(args)
    groups = {g.name for g in app.registered_groups}
    # `help` as a trailing word == --help, but only at *group* level (`ko help`, `ko exa
    # help`, `ko gmail draft help`). After a leaf command it stays an ordinary argument, so
    # `ko hn search help` searches for the word "help" — previously that was unreachable at
    # any spelling, since the rewrite happened before Typer ever saw the query. `--help`
    # still works everywhere. Matching the *whole* prefix against real group paths (not just
    # `args[-2]` against top-level names) is what keeps nested groups working and stops
    # `ko hn search agent help` from being swallowed because "agent" happens to be a group.
    if (
        args
        and args[-1] == "help"
        and "--help" not in args
        and "-h" not in args
        and tuple(args[:-1]) in _group_paths()
    ):
        args[-1] = "--help"
    if not args or args[0].startswith("-"):
        return args
    known = groups | {c.name for c in app.registered_commands}
    if args[0].startswith(("http://", "https://")):
        args.insert(0, "fetch")
    elif args[0] not in known and Path(args[0]).is_file():
        args.insert(0, "doc")
    elif args[0] == "x":
        if len(args) > 1 and args[1] not in ("--help", "-h"):
            x_known = {c.name for c in x_app.registered_commands}
            j, saw_ddash = _first_pos(args, 1, frozenset({"-n", "--n"}))
            if j < len(args) and (saw_ddash or args[j] not in x_known):
                # a post link reads the post; anything else is a list name, id or URL
                from ko.x import post_id

                is_post = not args[j].isdigit() and post_id(args[j])
                args.insert(1, "post" if is_post else "list")
    elif args[0] in ("tt", "todo"):
        if args[1:] and args[1] in ("--help", "-h"):
            return args
        tt_known = {c.name for c in tt_app.registered_commands}
        j, saw_ddash = _first_pos(args, 1, frozenset({"-n", "--n"}))
        if j >= len(args):
            args.insert(1, "lists")  # bare `ko tt` / `ko tt --json` -> lists
        elif saw_ddash or args[j] not in tt_known:
            args.insert(1, "items")  # `ko tt [--json] Shopping` -> `ko tt items ...`
    elif args[0] == "yt" and args[1:] and args[1] not in ("--help", "-h"):
        # `ko yt <url> [-s]` -> `ko yt transcript <url> [-s]`; subcommands pass through
        if args[1] not in {c.name for c in yt_app.registered_commands}:
            args.insert(1, "transcript")
    elif args[0] in ("polymarket", "odds"):
        # bare `ko polymarket` -> `top`; any keyword -> `search`, flags first or last
        # (`ko odds --json australia`); subcommands and --help pass through
        pm_known = {c.name for c in polymarket_app.registered_commands}
        if "--help" in args[1:] or "-h" in args[1:]:
            return args
        j, saw_ddash = _first_pos(args, 1, frozenset({"-n", "--n"}))
        if j < len(args) and not saw_ddash and args[j] in pm_known:
            return args
        args.insert(1, "search" if j < len(args) else "top")
    elif args[0] == "flight" and args[1:] and args[1] not in ("--help", "-h"):
        # `ko flight EK414 [date]` -> `status`; `ko flight SYD [date]` (three letters, not
        # `ko flight UAE 414`) -> `board`; subcommands pass through. Flags may come first
        # (`ko flight -a SYD`), so judge by the words left once flags and --from's value are out.
        words, skip = [], False
        for a in args[1:]:
            if not skip and not a.startswith("-"):
                words.append(a)
            skip = a in ("--from", "-f")
        if words and words[0] not in {c.name for c in flight_app.registered_commands}:
            board = re.fullmatch(r"[A-Za-z]{3}(,[A-Za-z]{3})*", words[0]) and not (words[1:] and words[1].isdigit())
            args.insert(1, "board" if board else "status")
    elif args[0] == "publish":
        pub_known = {c.name for c in publish_app.registered_commands}
        # `ko publish` / `ko publish ./dir` / `ko publish -n foo` -> `... up ...`,
        # but leave subcommands and `--help` to the group.
        if not args[1:] or (args[1] not in pub_known and args[1] not in ("--help", "-h")):
            args.insert(1, "up")
    elif args[0] in ("wa", "whatsapp"):
        # bare `ko wa` -> `chats`; `ko wa <chat>` / `ko wa --from <name>` -> `read`; subcommands pass
        if "--help" in args[1:] or "-h" in args[1:]:
            return args
        wa_known = {c.name for c in wa_app.registered_commands}
        j, saw_ddash = _first_pos(args, 1, frozenset({"-n", "-s", "--since", "-f", "--from"}))
        if j >= len(args):
            if not any(a in ("-s", "--since", "-f", "--from") for a in args[1:]):
                args.insert(1, "chats")
            else:
                args.insert(1, "read")
        elif saw_ddash or args[j] not in wa_known:
            args.insert(1, "read")
    elif args[0] == "contacts":
        c_known = {c.name for c in contacts_app.registered_commands}
        if "--help" in args[1:] or "-h" in args[1:]:
            return args
        # `ko contacts [-a tag] [--other] [--json] [-n N] <query...>` -> insert `search` after
        # group-level `-a/--account` flags; leave explicit subcommands (`ls`, `search`) alone.
        i = 1
        while i < len(args):
            if args[i] in ("-a", "--account"):
                i += 2
            elif args[i].startswith("--account="):
                i += 1
            else:
                break
        j, saw_ddash = _first_pos(args, i, frozenset({"-a", "--account", "-n", "--n"}))
        if j < len(args) and (saw_ddash or args[j] not in c_known):
            args.insert(i, "search")
    elif args[0] == "models":
        m_known = {c.name for c in models_app.registered_commands}
        if args[1:] and args[1] in ("--help", "-h"):
            return args
        # `ko models [--json] [-y N] <name>...` -> `ko models info ...`; bare `ko models [--json] [--refresh]` lists all.
        j, saw_ddash = _first_pos(args, 1, frozenset({"-y", "--years"}))
        if j < len(args) and (saw_ddash or args[j] not in m_known):
            args.insert(1, "info")
    elif args[0] == "hn":
        if args[1:] and args[1] in ("--help", "-h"):
            return args
        hn_known = {c.name for c in hn_app.registered_commands}
        j, saw_ddash = _first_pos(args, 1, frozenset({"-n", "--n", "-d", "--days", "--depth", "--chars"}))
        if j >= len(args):
            if "--help" in args[1:] or "-h" in args[1:]:
                return args
            args.insert(1, "top")
        elif saw_ddash or args[j] not in hn_known:
            tok = args[j]
            if tok.isdigit() or "news.ycombinator.com/item" in tok:
                args.insert(1, "item")
    elif args[0] == "hf":
        if args[1:] and args[1] in ("--help", "-h"):
            return args
        hf_known = {c.name for c in hf_app.registered_commands}
        j, saw_ddash = _first_pos(args, 1, frozenset({"-n", "--n", "-d", "--date", "-w", "--week", "-m", "--month"}))
        if j >= len(args):
            if "--help" in args[1:] or "-h" in args[1:]:
                return args
            args.insert(1, "top")
        elif saw_ddash or args[j] not in hf_known:
            from . import hf as hf_mod

            if hf_mod.is_paper_ref(args[j]):
                args.insert(1, "info")
    elif args[0] == "arxiv":
        if args[1:] and args[1] in ("--help", "-h"):
            return args
        ax_known = {c.name for c in arxiv_app.registered_commands}
        j, saw_ddash = _first_pos(args, 1, frozenset())
        if j < len(args) and (saw_ddash or args[j] not in ax_known):
            from . import arxiv as arxiv_mod

            if arxiv_mod.is_paper_ref(args[j]):
                args.insert(1, "info")
    elif args[0] == "pkg":
        if args[1:] and args[1] in ("--help", "-h"):
            return args
        pkg_known = {c.name for c in pkg_app.registered_commands}
        j, saw_ddash = _first_pos(args, 1, frozenset())
        if j < len(args) and (saw_ddash or args[j] not in pkg_known):
            args.insert(1, "info")
    elif args[0] == "reddit":
        if args[1:] and args[1] in ("--help", "-h"):
            return args
        r_known = {c.name for c in reddit_app.registered_commands}
        j, saw_ddash = _first_pos(args, 1, frozenset({"-r", "--sub", "--sort", "-d", "--days", "-m", "--months", "-n", "--n", "--depth"}))
        if j < len(args) and (saw_ddash or args[j] not in r_known):
            from . import reddit as reddit_mod

            subcmd = "thread" if reddit_mod.parse_thread_url(args[j]) else "search"
            args.insert(1, subcmd)
    return args


# _die() codes that mean "the user can fix this" — logged as warnings, not errors, so
# `ko logs --errors` level=error is what broke: crashes, upstream and network failures.
_USER_ERRORS = frozenset({"usage", "auth", "config", "not_found"})


def _crash_site(e: BaseException) -> str | None:
    """`file.py:line in func` of the innermost frame inside ko's own code, for a crash's log."""
    import traceback

    try:  # runs mid-crash: must never replace the real exception with its own
        ko_dir = Path(__file__).parent
        frames = [f for f in traceback.extract_tb(e.__traceback__) if Path(f.filename).is_relative_to(ko_dir)]
        if not frames:
            return None
        f = frames[-1]
        return f"{Path(f.filename).relative_to(ko_dir)}:{f.lineno} in {f.name}"
    except Exception:
        return None


def _is_broken_pipe(exc: BaseException | None) -> bool:
    """Did this exit come from a closed stdout pipe (`ko --help | head`)?
    Both Rich (`console.on_broken_pipe`) and Typer/Click (`typer/core.py:359`) catch EPIPE
    and turn it into `SystemExit(1)` with the `BrokenPipeError`/`OSError(EPIPE)` as context."""
    import errno

    seen: set[int] = set()
    cur = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        if isinstance(cur, BrokenPipeError) or (isinstance(cur, OSError) and cur.errno == errno.EPIPE):
            return True
        cur = cur.__cause__ or cur.__context__
    return False


def main() -> None:
    """Entry point with deterministic bare-argument shortcuts (see `_route`): `ko paper.pdf`
    routes to `ko doc`, `ko x ai` to `ko x list ai`, `ko <url>` to `ko fetch <url>`."""
    import os
    import sys
    import time

    from . import google_auth

    try:  # before _route: it reads the registry, and a pruned command must look unknown there too
        off = _prune_commands(app, config.enabled_commands())
        if off and (cmd := next((a for a in sys.argv[1:] if not a.startswith("-")), None)) in off:
            raise config.ConfigError(
                f"ko {cmd} is turned off on this machine: [commands] enabled in "
                f"{dirs.config_dir() / 'config.toml'} lists {', '.join(sorted(config.enabled_commands()))}"
            )
    except config.ConfigError as e:
        try:
            _die_from(e, as_json="--json" in sys.argv)
        except typer.Exit as x:
            raise SystemExit(x.exit_code) from None
    sys.argv[1:] = _route(sys.argv[1:])
    if os.environ.get("_KO_COMPLETE"):  # shell-completion run — never log it
        app()
        return
    # One wide event per command (local JSONL; see logs.py): code anywhere adds fields with
    # logs.add(), this writes them once at the end. Best-effort.
    import shlex

    from . import logs

    logs.reset()
    logs.add(argv=shlex.join(sys.argv[1:]), **logs.caller())
    label = _cmd_label(sys.argv[1:])
    start = time.monotonic()
    code, level, skip_log = 0, None, False
    try:
        app()
    except SystemExit as e:
        # Only treat SystemExit as closed-stdout EPIPE when `_die` did not handle an error
        # (a socket/upload/subprocess BrokenPipeError caught by `_die_from` sets logs["error"]
        # and raises typer.Exit, which must stay exit 1 and remain logged).
        if logs.get("error") is None and not isinstance(e.__context__, typer.Exit) and _is_broken_pipe(e):
            code, skip_log = 0, True
            raise SystemExit(0) from None
        code = e.code if isinstance(e.code, int) else (1 if e.code else 0)
        if logs.get("error") in _USER_ERRORS:  # set by _die(): the user can fix it, nothing broke
            level = "warning"
        raise
    except (google_auth.AuthError, config.ConfigError, config.MissingKeyError) as e:
        # Failures any command can hit before its own error net: no usable Google token, an
        # unreadable config file, an unset key. One line naming the fix, never a traceback
        # (agents read stderr, not frames).
        code, level = 1, "warning"
        try:
            _die_from(e, as_json="--json" in sys.argv)
        except typer.Exit as x:  # outside app() nothing turns typer.Exit into an exit code
            raise SystemExit(x.exit_code) from None
    except BaseException as e:
        if _is_broken_pipe(e):
            code, skip_log = 0, True
            try:
                devnull = os.open(os.devnull, os.O_WRONLY)
                try:
                    os.dup2(devnull, sys.stdout.fileno())
                finally:
                    os.close(devnull)
            except (OSError, ValueError):
                pass
            raise SystemExit(0) from None
        code = 1
        logs.add(error=type(e).__name__, error_msg=str(e) or None, error_at=_crash_site(e))
        raise
    finally:
        if not skip_log:
            logs.command_event(label, int((time.monotonic() - start) * 1000), code, level)


if __name__ == "__main__":
    main()
