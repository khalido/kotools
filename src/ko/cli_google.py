"""Google cluster CLI commands: gsheets, gdocs, drive, cal, gmail, contacts, nb."""

from __future__ import annotations

import json
import os
import re
import sys
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path

import typer

from . import config
from ._cli_shared import (
    PANEL_GOOGLE,
    _die,
    _emit_json,
    _fmt_day,
    _NetTyper,
    _no_results,
    _reject_group_flags,
    _table,
    _tsv_cell,
    _write_doc,
    app,
    lazy,
)

contacts_mod = lazy("contacts")
gcal_mod = lazy("gcal")
gdocs_mod = lazy("gdocs")
gdrive_mod = lazy("gdrive")
gmail_mod = lazy("gmail")
google_auth = lazy("google_auth")
gsheets_mod = lazy("gsheets")
notebook_mod = lazy("notebook")


def _http_error_msg(e) -> str:
    """Clean human-readable message from a Google HttpError.
    Uses the API's own reason string (e.g. 'Unable to parse range: BadTab!A1')
    instead of the full repr which leaks API URLs."""
    status = e.resp.status
    reason = e.reason or str(e.content[:120].decode("utf-8", "replace"))
    return f"[{status}] {reason}"


@contextmanager
def _google_errors(as_json: bool = False):
    """One net for every Google failure mode: a domain error (403/404), a stray HttpError
    (400 bad range, 429 quota, 5xx), AuthError (no usable token — carries its `fix`), or a
    network blip. Turns each into a clean `_die` line instead of a traceback. Every command in
    the Google groups runs inside it (`_GoogleTyper`), so none can forget."""
    from googleapiclient.errors import HttpError

    try:
        yield
    except google_auth.AuthError as e:
        _die(e.msg, as_json=as_json, code="auth", fix=e.fix)
    except google_auth.GoogleError as e:
        _die(str(e), as_json=as_json)
    except HttpError as e:
        _die(_http_error_msg(e), as_json=as_json)
    except BrokenPipeError:  # stdout closed (`| head`): a ConnectionError, but not Google's
        raise
    except google_auth.NETWORK_ERRORS as e:
        _die(f"network error talking to Google: {e}", as_json=as_json, code="network")
    except Exception as e:
        from google.auth.exceptions import RefreshError

        if isinstance(e, RefreshError):
            acct = google_auth.active_account()
            _die(
                f"token for '{acct}' couldn't refresh ({e})",
                as_json=as_json,
                code="auth",
                fix=f"ko google auth {acct}",
            )
        raise


class _GoogleTyper(_NetTyper):
    """A Typer whose commands and callbacks all run inside `_google_errors` (honouring the
    command's own `--json`)."""

    _error_net = staticmethod(_google_errors)


# --- sub-apps ---

gsheets_app = _GoogleTyper(
    help=(
        "Read & write Google Sheets (account from `ko google`). Reads: info / tabs / get / find. "
        "Writes (refuse to clobber non-empty cells unless --overwrite): set / put / "
        "header / add-tab / new / clear. Tab & bulk ops: dup-tab / delete-tab / "
        "insert-rows / insert-cols / replace. Look: style, raw API: batch. History: changes. "
        "Comments: comments / comment / reply. Print: pdf."
    ),
    no_args_is_help=True,
)
app.add_typer(
    gsheets_app,
    name="gsheets",
    short_help="Google Sheets read/write (TSV/JSON), tabs, and aliases.",
    rich_help_panel=PANEL_GOOGLE,
)
app.add_typer(gsheets_app, name="gs", hidden=True)  # shortcut alias

gdocs_app = _GoogleTyper(
    help=(
        "Read & write Google Docs as Markdown (account from `ko google`). "
        "Read: get (Doc→Markdown) / info / tabs / comments. Write: push (Markdown→new or existing "
        "Doc) / replace / append / add-tab / reply / shade-table. Per-client docs use one tab each — "
        "`tabs` lists them; get/replace/append take `--tab`."
    ),
    no_args_is_help=True,
)
app.add_typer(
    gdocs_app,
    name="gdocs",
    short_help="Google Docs ↔ Markdown, tabs, and comments.",
    rich_help_panel=PANEL_GOOGLE,
)
app.add_typer(gdocs_app, name="gd", hidden=True)  # shortcut alias

cal_app = _GoogleTyper(
    help=(
        "Google Calendar across all your accounts: `ko cal` = next 7 days merged (`-a` for one); "
        "also `day`, `find`, `cals`, `add` (lands where `cal use` says)."
    ),
)
app.add_typer(
    cal_app,
    name="cal",
    short_help="Google Calendar across accounts: next 7 days, day, find, add.",
    rich_help_panel=PANEL_GOOGLE,
)

gmail_app = _GoogleTyper(
    help=(
        "Gmail, thread-first (account from `ko google`; every command names it on stderr). Bare "
        "`ko gmail` = recent inbox threads; also `search` (Gmail query syntax), `from <who>`, "
        "`thread <id>` (read one), `view <msg id>`, `attach <msg id>`. `draft reply <thread>` "
        "answers a thread. Sending is opt-in (`draft send`)."
    ),
)
app.add_typer(
    gmail_app,
    name="gmail",
    short_help="Gmail threads, search, attachments, and drafts (send opt-in).",
    rich_help_panel=PANEL_GOOGLE,
)

gmail_draft_app = _GoogleTyper(
    help=(
        "Compose Gmail drafts: new / reply / list / show / update / delete / send. Drafts are the default workflow; "
        "`draft send` is opt-in (`\\[gmail] allow_send = true` / KO_GMAIL_SEND=1). "
        "Write bodies in Markdown via `--md <file|->`: headings, **bold**/*italic*, bulleted + "
        "numbered lists, \\[links](url), GFM tables, ~~strikethrough~~, `code` all render as "
        "formatted mail (no underline — Markdown has none). Plain `--body` stays plain text."
    ),
    no_args_is_help=True,
)
gmail_app.add_typer(gmail_draft_app, name="draft")

drive_app = _GoogleTyper(
    help="Find and list Drive folders (`find`, `ls`, `info`), mirror one locally (`pull`), push edits or one file (`push`), `mkdir`, `mv`; never deletes, refuses both-sides-changed. A folder is a URL, an id, or `root` (My Drive).",
    no_args_is_help=True,
)
app.add_typer(
    drive_app,
    name="drive",
    short_help="Google Drive: find, ls, info, pull, push, mkdir, mv.",
    rich_help_panel=PANEL_GOOGLE,
)

contacts_app = _GoogleTyper(
    help=(
        "Search and list Google Contacts (account from `ko google`). `ko contacts <query>` "
        "searches; `ko contacts ls` lists all (`--other` for emailed-but-unsaved)."
    ),
    no_args_is_help=True,
)
app.add_typer(
    contacts_app,
    name="contacts",
    short_help="Search and list Google Contacts.",
    rich_help_panel=PANEL_GOOGLE,
)

nb_app = _GoogleTyper(
    help=(
        "Gemini Notebook (alias: `notebook`; personal Gmail account from `ko google`). "
        "Commands: `ls`, `show <notebook>`, `new \"<title>\"`, `add <notebook> <url|file|->...`, `rename`."
    ),
    no_args_is_help=True,
)
app.add_typer(
    nb_app,
    name="nb",
    short_help="Gemini Notebook (alias: notebook): list, show, create, add sources.",
    rich_help_panel=PANEL_GOOGLE,
)
app.add_typer(nb_app, name="notebook", hidden=True)


# --- ko google: the one way to sign in, pick and name accounts (one token per account) ---

google_app = _GoogleTyper(
    help=(
        "Google accounts, shared by gsheets/gdocs/drive/cal/gmail/contacts/nb. `auth <name>` signs one in "
        "under a short tag (`home`, `sfl`); `use <name>` makes it the default; `-a <name>` on any "
        "Google command picks one for that call."
    ),
    no_args_is_help=True,
)
app.add_typer(
    google_app,
    name="google",
    short_help="Manage Google OAuth accounts shared by all Google commands.",
    rich_help_panel=PANEL_GOOGLE,
)

_ACCOUNT_OPT = typer.Option(
    None, "--account", "-a", help="Google account tag (default: `ko google use`; `ko google accounts` lists them)"
)
_ACCOUNT_LONG_OPT = typer.Option(
    None, "--account", help="Google account tag (default: `ko google use`; `-a` here is `--attach`)"
)
_NAME_ARG = typer.Argument(None, help="account tag (default: the active account)")


def _set_account(account: str | None) -> None:
    if account:
        os.environ["KO_GOOGLE_ACCOUNT"] = account


def _account(name: str | None) -> str:
    if name is None:
        return google_auth.active_account()
    return google_auth.check_name(name)


def account_lines(lookup: bool = True) -> list[str]:
    """The `accounts` listing, gh-auth-status style: one line per account (`*` = active) with
    the signed-in address, then what its grant can do. Shared with `ko doctor`, which passes
    `lookup=False` offline (no API call for an address the token file lacks)."""
    active = google_auth.active_account()
    lines = []
    for name in sorted(set(google_auth.list_accounts()) | {active}):
        st = google_auth.account_status(name, lookup=lookup)
        mark = "*" if name == active else " "
        if st.kind == "none":
            lines.append(f"{mark} {name}  (no token — `ko google auth {name}`)")
            continue
        who = st.email or f"(address unknown — token stale? re-run `ko google auth {name}`)"
        tag = "  (service account)" if st.kind == "service-account" else ""
        lines.append(f"{mark} {name}  {who}{tag}")
        if st.kind == "service-account":
            lines.append("    read+write on whatever is shared with that address")
        else:
            lines.append(f"    {google_auth.describe_scopes(st.scopes)}")
        lines.append(f"    {st.path}")
    return lines


def account_banner() -> str:
    """`sfl · you@sfl.com` — which account a command is reading/writing.
    Local files only, no API call."""
    name = google_auth.active_account()
    email = google_auth.account_status(name, lookup=False).email
    return f"{name} · {email}" if email else name


@google_app.command("auth")
def google_auth_cmd(
    name: str = _NAME_ARG,
    readonly: bool = typer.Option(False, "--readonly", help="grant read-only scope (default read+write)"),
    sa_key: Path = typer.Option(
        None, "--service-account", exists=True, dir_okay=False,
        help="register a service-account key JSON under this name instead (no browser)",
    ),
) -> None:
    """Sign an account in (browser consent) under a short tag: `ko google auth sfl`. Re-run to re-consent."""
    acct = _account(name)
    first = not google_auth.list_accounts()
    if sa_key is not None:
        shadowed = google_auth.token_file(acct).exists()
        email = google_auth.register_service_account(sa_key, acct)
        if shadowed:
            typer.echo(
                f"note: '{acct}' also has an OAuth token; the service account now takes "
                f"precedence for it. `ko google logout {acct}` clears both.",
                err=True,
            )
        typer.echo(
            f"Registered service account for '{acct}': {email}\n"
            f"Share the Sheets/Docs/Drive files you want it to reach with that address, then "
            f"use `-a {acct}`. (Gmail and personal Calendars need domain-wide delegation — an "
            f"SA can't read them by being shared.)\n"
            f"Key copied to {google_auth.sa_file(acct)} — delete your downloaded copy."
        )
    elif google_auth.sa_file(acct).exists():
        typer.echo(
            f"'{acct}' is a service-account profile — no browser auth needed. "
            f"`ko google logout {acct}` unregisters it."
        )
        return
    else:
        google_auth.authenticate(readonly=readonly, account=acct)
        st = google_auth.account_status(acct)
        typer.echo(f"Signed in: {acct}  {st.email or '(address unknown)'}")
        typer.echo(f"    {google_auth.describe_scopes(st.scopes)}")
        typer.echo(f"    {st.path}")
    if first and google_auth.active_account() != acct:
        google_auth.use_account(acct)
        typer.echo(f"'{acct}' is your first account — now the default.", err=True)


@google_app.command("logout")
def google_logout(name: str = _NAME_ARG) -> None:
    """Remove an account's token (or service-account key)."""
    acct = _account(name)
    removed = google_auth.logout(acct)
    typer.echo(f"Signed out of '{acct}'." if removed else f"'{acct}' wasn't signed in.")


@google_app.command("use")
def google_use(name: str = typer.Argument(..., help="account tag to make the default")) -> None:
    """Make an account the default on this machine until you switch again."""
    google_auth.use_account(name)
    email = google_auth.account_status(name).email
    typer.echo(f"default Google account: {name}" + (f" · {email}" if email else ""))
    if os.environ.get("KO_GOOGLE_ACCOUNT"):
        typer.echo("note: KO_GOOGLE_ACCOUNT is set in this shell and still wins", err=True)


@google_app.command("accounts")
def google_accounts(
    as_json: bool = typer.Option(False, "--json", help="emit JSON: [{name, active, kind, email, scopes, path}]"),
) -> None:
    """Who's signed in: each account's address and what its grant can do; `*` marks the active one."""
    if as_json:
        active = google_auth.active_account()
        rows = []
        for name in google_auth.list_accounts():
            st = google_auth.account_status(name)
            rows.append({"name": name, "active": name == active, "kind": st.kind, "email": st.email,
                         "scopes": st.scopes, "path": str(st.path) if st.path else None})
        typer.echo(json.dumps(rows))
        return
    for line in account_lines():
        typer.echo(line)


@google_app.command("rename")
def google_rename(
    old: str = typer.Argument(..., help="current tag"),
    new: str = typer.Argument(..., help="new tag"),
) -> None:
    """Rename an account's tag, e.g. `ko google rename work kd`. Keeps its token."""
    google_auth.rename_account(old, new)
    typer.echo(f"renamed '{old}' → '{new}'")
    if config.get("google", "account") == old:
        typer.echo(
            f"note: config.toml still says [google] account = \"{old}\" — "
            f"this machine now uses '{new}'; edit config.toml for other machines",
            err=True,
        )


# --- gsheets helpers ---

_SHEET_HELP = "Google Sheet ID, URL, or a learned name (`ko gsheets alias` lists them)"


def _emit_rows(rows: list[list], as_json: bool) -> None:
    if as_json:
        typer.echo(json.dumps(rows, default=str))
        return
    # Default: TSV — survives commas, pipes into cut/awk/mlr cleanly. Cells are sanitized so a
    # multi-line sheet cell (common) doesn't split one logical row across two output lines.
    for row in rows:
        typer.echo("\t".join(_tsv_cell(c) for c in row))


def _parse_cells(text: str) -> list[list]:
    """CLI write data -> 2D values. A JSON array (1D -> one row, 2D -> as-is) if it
    parses; else TSV (newlines = rows, tabs = cells); a bare scalar -> a single cell."""
    raw = text.strip("\r\n")
    trimmed = raw.strip()
    if trimmed[:1] in ("[", "{"):  # tuple, not substring — "" in "[{" is True
        try:
            return _norm_block(json.loads(trimmed))
        except ValueError:
            pass  # plain text like "[BLOCKED] waiting on client" — treat as TSV/scalar
    if "\t" in raw or "\n" in raw:
        return [line.split("\t") for line in raw.splitlines()]  # drops trailing-newline row
    return [[trimmed]]


def _norm_block(val) -> list[list]:
    """A `ko gsheets put` value (scalar | row list | 2D list) -> 2D values."""
    if isinstance(val, list):
        if val and all(isinstance(r, list) for r in val):
            return val
        return [val]  # 1D list -> a single row
    return [[val]]


# --- gsheets commands ---


@gsheets_app.callback()
def _gsheets_account(
    account: str = _ACCOUNT_OPT,
) -> None:
    """Pick the Google account for this command (one token covers Sheets/Docs/Calendar)."""
    _set_account(account)


def _tab_row(t: gsheets_mod.TabDetails) -> list[str]:
    counts = [
        (t.frozen_rows, "frozen row"), (t.frozen_cols, "frozen column"), (t.merges, "merge"),
        (t.charts, "chart"), (t.tables, "table"), (t.filters, "filter"), (t.protected, "protected range"),
        (t.banded, "banded range"), (t.colour_rules, "colour rule"),
    ]
    has = ["hidden"] * t.hidden + [f"{n} {what}{'s' * (n > 1)}" for n, what in counts if n]
    size = "chart only" if t.rows is None else f"{t.rows}×{t.cols}"
    return [t.name, size, ", ".join(has)]


@gsheets_app.command("info")
def gsheets_info(
    spreadsheet_id: str = typer.Argument(..., help=_SHEET_HELP),
    account: str = _ACCOUNT_OPT,
    as_json: bool = typer.Option(
        False, "--json", help="emit JSON instead of plain text"
    ),
) -> None:
    """Show a sheet's title and each tab's shape: grid size, hidden, frozen rows, and counts of merges, charts, filters, colour rules and the like. Names only: `ko gsheets tabs`."""
    _set_account(account)
    info = gsheets_mod.get_info(gsheets_mod.resolve_sheet(spreadsheet_id), details=True)
    if as_json:
        _emit_json(info)
        return
    typer.echo(info.title)
    for line in _table([_tab_row(t) for t in info.details]):
        typer.echo(f"  {line}")


@gsheets_app.command("tabs")
def gsheets_tabs(
    spreadsheet_id: str = typer.Argument(..., help=_SHEET_HELP),
    account: str = _ACCOUNT_OPT,
    as_json: bool = typer.Option(False, "--json", help="emit a JSON array of tab names"),
) -> None:
    """List tab names, one per line (machine-friendly)."""
    _set_account(account)
    info = gsheets_mod.get_info(gsheets_mod.resolve_sheet(spreadsheet_id))
    if as_json:
        typer.echo(json.dumps(info.tabs))
        return
    for t in info.tabs:
        typer.echo(t)


@gsheets_app.command("get")
def gsheets_get(
    spreadsheet_id: str = typer.Argument(..., help=_SHEET_HELP),
    ranges: list[str] = typer.Argument(
        None,
        help="A1 ranges ('Jobs!A4:T10') or bare tab names ('Cars' = that tab's whole used range), as many as "
        "you need; omit entirely for the first tab's used range",
    ),
    account: str = _ACCOUNT_OPT,
    as_json: bool = typer.Option(
        False, "--json", help="emit JSON instead of TSV: a 2D array, or a list of {range, rows} for several ranges"
    ),
    raw: bool = typer.Option(
        False, "--raw", help="return raw unformatted values (numbers stay numbers)"
    ),
    formula: bool = typer.Option(
        False, "--formula", help="return formulas instead of values"
    ),
) -> None:
    """Fetch ranges or whole tabs as TSV, rows padded to a rectangle; several come in one API call,
    each under a `==> range <==` line. Example: `ko gsheets get budget Cars 'Jobs!A1:C9'`."""
    _set_account(account)
    if raw and formula:
        _die("--raw and --formula are mutually exclusive", as_json=as_json, code="usage")
    render = "UNFORMATTED_VALUE" if raw else "FORMULA" if formula else "FORMATTED_VALUE"
    sid = gsheets_mod.resolve_sheet(spreadsheet_id)
    asked = ranges or [gsheets_mod.first_tab(sid)]  # no range -> the first tab (one metadata call)
    # a full 'Tab!A1:Z9' goes as is (the caller owns any quoting); a bare tab name is quoted if it needs it
    api_ranges = [r if ranges and "!" in r else gsheets_mod.quote_tab(r) for r in asked]
    blocks = [gsheets_mod.pad_rectangular(b) for b in gsheets_mod.batch_get(sid, api_ranges, value_render=render)]
    if len(asked) == 1:
        _emit_rows(blocks[0], as_json)
    elif as_json:
        _emit_json([{"range": r, "rows": rows} for r, rows in zip(asked, blocks, strict=True)])
    else:
        for i, (r, rows) in enumerate(zip(asked, blocks, strict=True)):
            if i:
                typer.echo()
            typer.echo(f"==> {r} <==")
            _emit_rows(rows, as_json=False)


@gsheets_app.command("set")
def gsheets_set(
    spreadsheet_id: str = typer.Argument(..., help=_SHEET_HELP),
    range_name: str = typer.Argument(..., help="target anchor, e.g. 'Tab!A2' (top-left cell)"),
    data: str = typer.Argument(
        None, help="value, TSV, or JSON 2D array (omit or '-' to read stdin)"
    ),
    account: str = _ACCOUNT_OPT,
    raw: bool = typer.Option(
        False, "--raw", help="write literally (default parses formulas/dates like typing)"
    ),
    overwrite: bool = typer.Option(False, "--overwrite", help="replace occupied cells"),
) -> None:
    """Write to a sheet from a top-left anchor; the range comes from the data shape.
    Refuses to clobber non-empty cells unless --overwrite (the error lists them)."""
    _set_account(account)
    text = sys.stdin.read() if (data is None or data == "-") else data
    anchor = range_name.split(":")[0]
    try:
        n = gsheets_mod.write_values(
            gsheets_mod.resolve_sheet(spreadsheet_id),
            anchor,
            _parse_cells(text),
            raw=raw,
            overwrite=overwrite,
        )
    except ValueError as e:  # incl. json.JSONDecodeError
        _die(str(e))
    typer.echo(f"{n} cell(s) updated", err=True)


@gsheets_app.command("put")
def gsheets_put(
    spreadsheet_id: str = typer.Argument(..., help=_SHEET_HELP),
    json_file: Path = typer.Argument(
        None, help="JSON {anchor: value} file (omit or '-' to read stdin)"
    ),
    account: str = _ACCOUNT_OPT,
    raw: bool = typer.Option(
        False, "--raw", help="write literally (default parses like typing)"
    ),
    overwrite: bool = typer.Option(False, "--overwrite", help="replace occupied cells"),
) -> None:
    """Bulk-write many ranges in ONE API call. JSON maps each top-left anchor to a value
    (scalar | row list | 2D list): {"Tab!A1": [["h1","h2"],[1,2]], "Tab!E1": "note"}.
    Same overwrite guard as `set`, checked across every target."""
    _set_account(account)
    raw_json = sys.stdin.read() if (json_file is None or str(json_file) == "-") else json_file.read_text()
    try:
        obj = json.loads(raw_json)
        if not isinstance(obj, dict):
            raise ValueError('`put` expects a JSON object: {"anchor": value, ...}')  # noqa: TRY004 — user input, caught with the JSON errors
        data = [(anchor, _norm_block(val)) for anchor, val in obj.items()]
        n = gsheets_mod.write_ranges(
            gsheets_mod.resolve_sheet(spreadsheet_id), data, raw=raw, overwrite=overwrite
        )
    except ValueError as e:  # incl. json.JSONDecodeError
        _die(str(e))
    typer.echo(f"{n} cell(s) updated", err=True)


@gsheets_app.command("find")
def gsheets_find(
    spreadsheet_id: str = typer.Argument(..., help=_SHEET_HELP),
    text: str = typer.Argument(..., help="case-insensitive substring to find"),
    formula: bool = typer.Option(
        False, "--formula", help="search formulas, not displayed values"
    ),
    tab: list[str] = typer.Option(None, "--tab", help="limit to these tab(s); repeatable"),
    account: str = _ACCOUNT_OPT,
    as_json: bool = typer.Option(False, "--json", help="emit JSON array of {tab, ref, cell}"),
) -> None:
    """Search every cell of every tab. TSV: tab, A1 ref, cell."""
    _set_account(account)
    hits = gsheets_mod.find_cells(
        gsheets_mod.resolve_sheet(spreadsheet_id), text, formula=formula, tabs=tab or None
    )
    if not hits:
        _no_results("no matches", as_json)
    if as_json:
        typer.echo(json.dumps([{"tab": t, "ref": ref, "cell": cell} for t, ref, cell in hits]))
        return
    for t, ref, cell in hits:
        typer.echo(f"{t}\t{ref}\t{_tsv_cell(cell)}")


@gsheets_app.command("alias")
def gsheets_alias(
    name: str = typer.Argument(None, help="alias to set (omit both args to list known aliases)"),
    target: str = typer.Argument(None, help="sheet id or URL the alias points at"),
    as_json: bool = typer.Option(False, "--json", help="emit JSON (list mode)"),
) -> None:
    """List learned sheet aliases, or pin one by hand.

    No Drive scope means ko can't browse Drive by name — so it LEARNS a sheet's own title -> id
    whenever a command fetches sheet metadata (`info`, `tabs`, or a `get` without an explicit
    range). Then `ko gsheets get Cars` works instead of pasting the id. Bare `alias` lists what
    ko knows (TSV: alias, id, last_used, newest first); `alias <name> <id-or-url>` pins a custom
    name — pins outrank learned titles and learning never overwrites them."""
    if name and target:
        try:
            sid = gsheets_mod.set_alias(name, target)
        except gsheets_mod.SheetsAliasError as e:
            _die(str(e), as_json=as_json, code="usage")
        typer.echo(f"{name} -> {sid}", err=True)
        return
    if name and not target:
        _die("`alias <name> <id-or-url>` needs both, or pass neither to list", as_json=as_json, code="usage")
    aliases = gsheets_mod.load_aliases()
    if not aliases:
        _no_results(
            "no aliases yet — ko learns a sheet's title from `info`/`tabs` or a range-less `get`",
            as_json,
        )
    rows = sorted(aliases.items(), key=lambda kv: kv[1].get("last_used", ""), reverse=True)
    if as_json:
        typer.echo(
            json.dumps(
                [{"alias": a, "id": r["id"], "last_used": r.get("last_used", "")} for a, r in rows]
            )
        )
        return
    for a, r in rows:
        typer.echo(f"{a}\t{r['id']}\t{r.get('last_used', '')}")


@gsheets_app.command("header")
def gsheets_header(
    spreadsheet_id: str = typer.Argument(..., help=_SHEET_HELP),
    range_name: str = typer.Argument(..., help="header range, e.g. 'Tab!A3:T3'"),
    no_bold: bool = typer.Option(False, "--no-bold", help="don't bold"),
    no_fill: bool = typer.Option(False, "--no-fill", help="don't add a background fill"),
    freeze: bool = typer.Option(
        False, "--freeze", help="freeze rows up to and including this one (needs a bounded range)"
    ),
    account: str = _ACCOUNT_OPT,
) -> None:
    """Format a row as a header: bold + fill, optionally frozen."""
    _set_account(account)
    try:
        gsheets_mod.format_header(
            gsheets_mod.resolve_sheet(spreadsheet_id),
            range_name,
            bold=not no_bold,
            bg=None if no_fill else gsheets_mod.DEFAULT_HEADER_BG,
            freeze=freeze,
        )
    except ValueError as e:
        _die(str(e))
    typer.echo("header formatted", err=True)


@gsheets_app.command("style")
def gsheets_style(
    spreadsheet_id: str = typer.Argument(..., help=_SHEET_HELP),
    tab: str = typer.Argument(..., help="tab name"),
    header: int = typer.Option(1, "--header", help="the header's row number; rows above it freeze with it"),
    widths: str = typer.Option(None, "--widths", help="column widths in pixels from column A, e.g. 60,110,200 (the rest fit their text)"),
    dropdown: list[str] = typer.Option(None, "--dropdown", help="a column's allowed values below the header, e.g. C=Open,Done (repeatable)"),
    account: str = _ACCOUNT_OPT,
) -> None:
    """House style for a table: bold filled header, frozen to it, text wrapped, columns sized to fit, optional dropdowns. Anything else (colours, rules): `ko gsheets batch`."""
    _set_account(account)
    try:
        px = [int(w) for w in widths.split(",")] if widths else None
    except ValueError:
        _die(f"--widths takes pixel numbers, e.g. 60,110,200 — got {widths!r}", code="usage")
    drops = {}
    for d in dropdown or []:
        col, eq, vals = d.partition("=")
        if not eq or not re.fullmatch(r"[A-Za-z]{1,3}", col.strip()) or not vals.strip():
            _die(f"--dropdown takes COLUMN=value,value, e.g. C=Open,Done — got {d!r}", code="usage")
        drops[col.strip().upper()] = [v.strip() for v in vals.split(",") if v.strip()]
    try:
        done = gsheets_mod.style(gsheets_mod.resolve_sheet(spreadsheet_id), tab, header=header, widths=px, dropdowns=drops)
    except ValueError as e:
        _die(str(e), code="usage")
    extra = "".join(f", dropdown {k}={','.join(v)}" for k, v in drops.items())
    typer.echo(f"styled {tab}: header row {header} frozen, widths {','.join(map(str, done)) or 'none (empty tab)'}{extra}", err=True)


@gsheets_app.command("batch")
def gsheets_batch(
    spreadsheet_id: str = typer.Argument(..., help=_SHEET_HELP),
    requests: str = typer.Argument("-", help="a JSON file of batchUpdate requests, or - for stdin"),
    yes: bool = typer.Option(False, "--yes", "-y", help="allow delete* requests (deleteSheet, deleteRange, …); others run without it"),
    account: str = _ACCOUNT_OPT,
) -> None:
    """Send Sheets API `spreadsheets.batchUpdate` requests as-is (the `requests` list, or the whole body); ko signs in, and `"sheetId": "Tab name"` works. Prints the API reply. Example: `echo '[{"setDataValidation": …}]' | ko gsheets batch <sheet>`."""
    _set_account(account)
    if requests != "-" and not Path(requests).is_file():
        _die(f"no such file: {requests}", code="usage")
    text = sys.stdin.read() if requests == "-" else Path(requests).read_text()
    try:
        body = json.loads(text)
    except json.JSONDecodeError as e:
        _die(f"requests aren't JSON: {e}", code="usage")
    if isinstance(body, dict) and "requests" in body:
        body = body["requests"]
    try:
        reply = gsheets_mod.raw_batch(gsheets_mod.resolve_sheet(spreadsheet_id), body, yes=yes)
    except (ValueError, PermissionError) as e:
        _die(str(e), code="usage")
    _emit_json(reply)
    typer.echo(f"sent {len(body)} request(s)", err=True)


@gsheets_app.command("changes")
def gsheets_changes(
    spreadsheet_id: str = typer.Argument(..., help=_SHEET_HELP),
    since: str = typer.Option("7d", "--since", help="how far back: 30m, 2h, 3d, 2w, or a date (YYYY-MM-DD)"),
    n: int = typer.Option(10, "-n", "--n", help="newest saves to show (default 10)"),
    tab: str = typer.Option(None, "--tab", help="one tab only (faster: each tab of each save is one export)"),
    account: str = _ACCOUNT_OPT,
    as_json: bool = typer.Option(False, "--json", help="JSON list of edits instead of text"),
) -> None:
    """Who changed what, newest first: each save in Drive's history with what it changed (tab!cell: old → new; an added or removed row as one line)."""
    from datetime import UTC, datetime, timedelta

    _set_account(account)
    m = re.fullmatch(r"(\d+)([mhdw])", since)
    try:
        unit = {"m": "minutes", "h": "hours", "d": "days", "w": "weeks"}
        start = (datetime.now(UTC) - timedelta(**{unit[m[2]]: int(m[1])}) if m
                 else datetime.fromisoformat(since).replace(tzinfo=datetime.now().astimezone().tzinfo))
    except ValueError:
        _die(f"--since takes 30m, 2h, 3d, 2w or YYYY-MM-DD, not {since!r}", code="usage", as_json=as_json)
    try:
        edits, notes = gsheets_mod.changes(gsheets_mod.resolve_sheet(spreadsheet_id), since=start, n=n, tab=tab)
    except ValueError as e:
        _die(str(e), code="usage", as_json=as_json)
    for note in notes:
        typer.echo(note, err=True)
    if not edits:
        _no_results(f"no saves since {start:%Y-%m-%d %H:%M}", as_json)
    if as_json:
        _emit_json([{"at": e.at, "who": e.who, "compared": e.compared, "changes": [c.__dict__ for c in e.changes]} for e in edits])
        return
    for e in edits:
        local = datetime.fromisoformat(e.at).astimezone()
        typer.echo(f"{local:%Y-%m-%d %H:%M}\t{e.who}\t" + (f"{len(e.changes)} change(s)" if e.changes else "no values changed (formatting, or a tab not compared)" if e.compared else "cells not checked"))
        for c in e.changes[:50]:
            where = f"{c.tab} {c.cell}" if c.cell.startswith("row ") else f"{c.tab}!{c.cell}"
            typer.echo(f"  {where}: {_tsv_cell(c.old) or '(empty)'} → {_tsv_cell(c.new) or '(empty)'}")
        if len(e.changes) > 50:
            typer.echo(f"  … {len(e.changes) - 50} more (--json has them all)")


@gsheets_app.command("comments")
def gsheets_comments(
    spreadsheet_id: str = typer.Argument(..., help=_SHEET_HELP),
    resolved: bool = typer.Option(False, "--resolved", help="include resolved threads"),
    account: str = _ACCOUNT_OPT,
    as_json: bool = typer.Option(False, "--json", help="JSON list (with ids, replies, quoted cell text)"),
) -> None:
    """Comment threads, oldest first: tab!cell, author, date, text, assignee, then replies indented. Open ones unless --resolved."""
    _set_account(account)
    found = gsheets_mod.comments(gsheets_mod.resolve_sheet(spreadsheet_id), resolved=resolved)
    if not found:
        _no_results("no open comments" if not resolved else "no comments", as_json)
    if as_json:
        _emit_json([c.__dict__ for c in found])
        return
    for c in found:
        where = f"{c.tab}!{c.cell}" if c.cell else "(anchor gone)"
        flag = f" → {c.assignee}" if c.assignee else ""
        done = " [resolved]" if c.status == "RESOLVED" else ""
        typer.echo(f"{where}\t{c.author}\t{c.at[:10]}\t{_tsv_cell(c.text)}{flag}{done}\t{c.id}")
        for r in c.replies:
            typer.echo(f"  {r['author']}\t{r['at'][:10]}\t{_tsv_cell(r['text'])}")


@gsheets_app.command("comment")
def gsheets_comment(
    spreadsheet_id: str = typer.Argument(..., help=_SHEET_HELP),
    cell: str = typer.Argument(..., help="one cell, e.g. 'Lab!B4'"),
    text: str = typer.Argument(..., help="the comment (plain text, up to 2,048 characters); +email mentions someone"),
    assign: str = typer.Option(None, "--assign", help="email to assign it to; Google emails them (mentions too, if they can open the sheet)"),
    account: str = _ACCOUNT_OPT,
) -> None:
    """Comment on a cell, optionally assigned to someone to flag it; prints the comment id (for `reply`)."""
    _set_account(account)
    try:
        cid = gsheets_mod.add_comment(gsheets_mod.resolve_sheet(spreadsheet_id), cell, text, assign=assign)
    except ValueError as e:
        _die(str(e), code="usage")
    typer.echo(cid)
    typer.echo(f"commented on {cell}" + (f", assigned to {assign}" if assign else ""), err=True)


@gsheets_app.command("reply")
def gsheets_reply(
    spreadsheet_id: str = typer.Argument(..., help=_SHEET_HELP),
    comment_id: str = typer.Argument(..., help="the thread's id (`ko gsheets comments` shows it)"),
    text: str = typer.Argument(..., help="the reply"),
    assign: str = typer.Option(None, "--assign", help="email to (re)assign the thread to"),
    resolve: bool = typer.Option(False, "--resolve", help="resolve the thread with this reply"),
    account: str = _ACCOUNT_OPT,
) -> None:
    """Reply to a comment thread; --resolve closes it."""
    _set_account(account)
    gsheets_mod.reply_comment(gsheets_mod.resolve_sheet(spreadsheet_id), comment_id, text, assign=assign, resolve=resolve)
    typer.echo("replied" + (" and resolved" if resolve else ""), err=True)


@gsheets_app.command("add-tab")
def gsheets_add_tab(
    spreadsheet_id: str = typer.Argument(..., help=_SHEET_HELP),
    title: str = typer.Argument(..., help="new tab name"),
    account: str = _ACCOUNT_OPT,
) -> None:
    """Add a tab; prints its sheetId (gid)."""
    _set_account(account)
    gid = gsheets_mod.add_tab(gsheets_mod.resolve_sheet(spreadsheet_id), title)
    typer.echo(str(gid))


@gsheets_app.command("dup-tab")
def gsheets_dup_tab(
    spreadsheet_id: str = typer.Argument(..., help=_SHEET_HELP),
    source: str = typer.Argument(..., help="tab to duplicate (by name)"),
    new_name: str = typer.Argument(
        None, help="name for the copy (default: 'Copy of <tab>'); must not already exist"
    ),
    account: str = _ACCOUNT_OPT,
) -> None:
    """Duplicate a tab — formatting, formulas and all — right after the source; prints the new gid.

    The invoice move: dup last month's tab, then `set`/`replace` the values."""
    _set_account(account)
    gid = gsheets_mod.duplicate_tab(gsheets_mod.resolve_sheet(spreadsheet_id), source, new_name)
    typer.echo(f"duplicated {source!r} -> {new_name or f'Copy of {source}'!r}", err=True)
    typer.echo(str(gid))


@gsheets_app.command("delete-tab")
def gsheets_delete_tab(
    spreadsheet_id: str = typer.Argument(..., help=_SHEET_HELP),
    title: str = typer.Argument(..., help="tab to delete (by name)"),
    yes: bool = typer.Option(
        False, "--yes", "-y", help="skip the confirm (required when not a TTY)"
    ),
    account: str = _ACCOUNT_OPT,
) -> None:
    """Delete a tab by name. Destructive — checks the tab exists, then confirms first."""
    _set_account(account)
    sid = gsheets_mod.resolve_sheet(spreadsheet_id)
    info = gsheets_mod.get_info(sid)
    if title not in info.tabs:
        _die(f"no tab named {title!r} in {info.title!r} — tabs: {', '.join(info.tabs)}")
    if not yes:
        if sys.stdin.isatty():
            typer.confirm(f"delete tab {title!r} from {info.title!r}?", abort=True)
        else:
            typer.echo("refusing to delete without a TTY — pass --yes", err=True)
            raise typer.Exit(2)
    gsheets_mod.delete_tab(sid, title)
    typer.echo(f"deleted tab {title!r} from {info.title!r}", err=True)


@gsheets_app.command("pdf")
def gsheets_pdf(
    spreadsheet_id: str = typer.Argument(..., help=_SHEET_HELP),
    tab: str = typer.Argument(None, help="tab to export (default: the whole spreadsheet)"),
    out: Path = typer.Option(
        None, "-o", "--out", help="output file (default: <tab or sheet title>.pdf in cwd)"
    ),
    size: str = typer.Option("A4", "--size", help="paper size (A4, letter, legal, A3, …)"),
    landscape: bool = typer.Option(False, "--landscape", help="landscape instead of portrait"),
    gridlines: bool = typer.Option(False, "--gridlines", help="include gridlines"),
    account: str = _ACCOUNT_OPT,
) -> None:
    """Print a tab (or the whole sheet) to PDF — A4 portrait, fit-to-width by default.

    The invoice move: `ko gsheets pdf <sheet> kodev-008` → kodev-008.pdf, ready to send.
    Prints the saved path (stdout)."""
    _set_account(account)
    sid = gsheets_mod.resolve_sheet(spreadsheet_id)
    pdf = gsheets_mod.export_pdf(
        sid, tab, size=size, landscape=landscape, gridlines=gridlines
    )
    name = tab or gsheets_mod.get_info(sid).title.strip()
    path = out or Path(f"{name.replace(chr(47), chr(45))}.pdf")
    path.write_bytes(pdf)
    typer.echo(f"{len(pdf) / 1024:.0f} KB, {size} {'landscape' if landscape else 'portrait'}", err=True)
    typer.echo(str(path))


@gsheets_app.command("insert-rows")
def gsheets_insert_rows(
    spreadsheet_id: str = typer.Argument(..., help=_SHEET_HELP),
    tab: str = typer.Argument(..., help="tab to insert into (by name)"),
    row: int = typer.Argument(..., help="1-based row number to insert before (as shown in the sheet)"),
    n: int = typer.Option(1, "--n", "-n", help="how many rows to insert"),
    no_inherit: bool = typer.Option(
        False, "--no-inherit", help="blank rows instead of inheriting formatting from the row above"
    ),
    account: str = _ACCOUNT_OPT,
) -> None:
    """Insert blank rows before ROW. Formatting/formulas inherit from the row above by default.

    The line-items move: insert mid-table and the layout (and =SUM ranges) stretch."""
    _set_account(account)
    if row < 1:
        _die("row is 1-based — the first row is 1", code="usage")
    gsheets_mod.insert_dimension(
        gsheets_mod.resolve_sheet(spreadsheet_id),
        tab,
        dimension="ROWS",
        start_index=row - 1,
        n=n,
        inherit_from_before=False if no_inherit else None,
    )
    typer.echo(f"inserted {n} row(s) before row {row} in {tab!r}", err=True)


@gsheets_app.command("insert-cols")
def gsheets_insert_cols(
    spreadsheet_id: str = typer.Argument(..., help=_SHEET_HELP),
    tab: str = typer.Argument(..., help="tab to insert into (by name)"),
    col: str = typer.Argument(..., help="column letter (or 1-based number) to insert before"),
    n: int = typer.Option(1, "--n", "-n", help="how many columns to insert"),
    no_inherit: bool = typer.Option(
        False, "--no-inherit", help="blank columns instead of inheriting formatting from the left"
    ),
    account: str = _ACCOUNT_OPT,
) -> None:
    """Insert blank columns before COL. Formatting inherits from the column to the left by default."""
    _set_account(account)
    if col.isdigit():
        col_n = int(col)
    elif col.isalpha():
        col_n = gsheets_mod.col_num(col)
    else:
        _die(f"bad column {col!r} — want a letter like C or a 1-based number", code="usage")
    if col_n < 1:
        _die("column is 1-based — the first column is 1 (A)", code="usage")
    gsheets_mod.insert_dimension(
        gsheets_mod.resolve_sheet(spreadsheet_id),
        tab,
        dimension="COLUMNS",
        start_index=col_n - 1,
        n=n,
        inherit_from_before=False if no_inherit else None,
    )
    typer.echo(f"inserted {n} column(s) before {col.upper()} in {tab!r}", err=True)


@gsheets_app.command("replace")
def gsheets_replace(
    spreadsheet_id: str = typer.Argument(..., help=_SHEET_HELP),
    find: str = typer.Argument(..., help="text to find (substring within a cell)"),
    replacement: str = typer.Argument(..., help="replacement text"),
    tab: str = typer.Option(None, "--tab", "-t", help="limit to one tab (by name)"),
    all_tabs: bool = typer.Option(
        False, "--all-tabs", help="search every tab (required when no --tab — deliberate friction)"
    ),
    match_case: bool = typer.Option(False, "--match-case", help="case-sensitive match"),
    in_formulas: bool = typer.Option(
        False, "--in-formulas", help="also replace inside formulas (default: values only)"
    ),
    account: str = _ACCOUNT_OPT,
) -> None:
    """Find & replace across a tab. Prints how many occurrences changed.

    Pairs with dup-tab: duplicate an invoice, then swap the old id/dates for new ones."""
    _set_account(account)
    if not tab and not all_tabs:
        _die("pick a --tab, or pass --all-tabs to touch the whole spreadsheet", code="usage")
    n = gsheets_mod.find_replace(
        gsheets_mod.resolve_sheet(spreadsheet_id),
        find,
        replacement,
        tab=tab,
        match_case=match_case,
        include_formulas=in_formulas,
    )
    typer.echo(str(n))


@gsheets_app.command("new")
def gsheets_new(
    title: str = typer.Argument(..., help="title for the new spreadsheet"),
    folder: str = typer.Option(None, "--folder", help="Drive folder URL or id to create it in (default: the top of My Drive)"),
    account: str = _ACCOUNT_OPT,
) -> None:
    """Create a new spreadsheet; prints its ID (stdout) and URL (stderr)."""
    _set_account(account)
    if folder:  # straight into the folder: create-then-move could strand it in My Drive
        new_id = gdrive_mod.create_in(title, "application/vnd.google-apps.spreadsheet", folder)
    else:
        new_id = gsheets_mod.create_spreadsheet(title)
    typer.echo(new_id)
    typer.echo(f"https://docs.google.com/spreadsheets/d/{new_id}/edit", err=True)


@gsheets_app.command("clear")
def gsheets_clear(
    spreadsheet_id: str = typer.Argument(..., help=_SHEET_HELP),
    range_name: str = typer.Argument(..., help="range to clear (values only; formatting survives)"),
    account: str = _ACCOUNT_OPT,
) -> None:
    """Clear the values in a range. Formatting, notes, and validation survive."""
    _set_account(account)
    cleared = gsheets_mod.clear_range(gsheets_mod.resolve_sheet(spreadsheet_id), range_name)
    typer.echo(f"cleared {cleared}", err=True)


# --- gdocs commands ---


@gdocs_app.callback()
def _gdocs_account(
    account: str = _ACCOUNT_OPT,
) -> None:
    """Pick the Google account for this command (one token covers Sheets/Docs/Calendar)."""
    _set_account(account)


def _guard_multi_tab(doc: str, extra: str = "") -> None:
    """Refuse a whole-doc write on a MULTI-TAB doc (exit 2). A bare `replaceAllText` with no
    tabsCriteria rewrites EVERY tab — on a per-client doc that silently clobbers all clients. A
    single-tab (or no-tabs) doc passes through untouched, so the common case keeps no friction.
    `extra` names the escape hatch(es) in the message (e.g. ' or --all-tabs')."""
    tabs = gdocs_mod.list_tabs(doc)
    if len(tabs) > 1:
        _die(f"this doc has {len(tabs)} tabs — pass --tab <title|id>{extra}", code="usage")


def _guard_comment_orphans(doc: str, find: str) -> None:
    """Before a tab-scoped replace: if the text being replaced is (or contains) an open comment's
    quoted anchor, that thread would lose its anchor. List the hits and refuse (exit 1) — the
    caller passes --force to proceed. Comments are a whole-doc list (the API doesn't scope them by
    tab), so this can over-warn on a same-worded quote in another tab; --force is the escape hatch."""
    try:
        comments = gdrive_mod.list_comments(doc)
    except gdrive_mod.DriveError:
        return  # can't read comments (e.g. doc not made by ko) → don't block the edit
    hits = gdocs_mod.find_orphan_comments(comments, find)
    if not hits:
        return
    typer.echo(
        f"refusing: replacing {find!r} would orphan {len(hits)} comment anchor(s) — pass --force to proceed:",
        err=True,
    )
    for c in hits:
        quote = c.get("quoted_text", "")[:60]
        typer.echo(f"  {c.get('author', '?')}: > {quote}", err=True)
    raise typer.Exit(1)


@gdocs_app.command("tabs")
def gdocs_tabs(
    doc: str = typer.Argument(..., help="Google Doc ID or URL"),
    account: str = _ACCOUNT_OPT,
    as_json: bool = typer.Option(False, "--json", help="emit a JSON array of {index,title,tab_id,nesting_level}"),
) -> None:
    """List a doc's tabs (TSV: index, title, tabId; sub-tabs indented). Per-client shared docs
    keep one tab per client — feed a tabId or title to get/replace/append `--tab`."""
    _set_account(account)
    tabs = gdocs_mod.list_tabs(doc)
    if as_json:
        _emit_json(tabs)
        return
    for t in tabs:
        typer.echo(f"{t.index}\t{'  ' * t.nesting_level}{t.title}\t{t.tab_id}")


@gdocs_app.command("get")
def gdocs_get(
    doc: str = typer.Argument(..., help="Google Doc ID or URL"),
    out: Path = typer.Option(None, "--out", "-o", help="write to a file instead of stdout"),
    tab: str = typer.Option(
        None, "--tab", help="read just one tab (title, case-insensitive, or a raw tabId) — see `tabs`"
    ),
    account: str = _ACCOUNT_OPT,
) -> None:
    """Read a Doc as Markdown (tables included) — pipe it to an LLM/agent, or save with -o.
    `--tab` reads one tab as markdown-ish plain text (Drive export can't scope to a tab, so it's
    walked from the Docs API — headings/bullets kept, tables noted)."""
    _set_account(account)
    md = gdocs_mod.get_tab_text(doc, tab) if tab else gdrive_mod.export_markdown(doc)
    _write_doc(md, out)


@gdocs_app.command("info")
def gdocs_info(
    doc: str = typer.Argument(..., help="Google Doc ID or URL"),
    account: str = _ACCOUNT_OPT,
) -> None:
    """Show a doc's title (stdout) and id (stderr)."""
    _set_account(account)
    info = gdocs_mod.get_info(doc)
    typer.echo(info.title)
    typer.echo(info.id, err=True)


@gdocs_app.command("append")
def gdocs_append(
    doc: str = typer.Argument(..., help="Google Doc ID or URL"),
    text: str = typer.Argument(None, help="text to append (omit or '-' to read stdin)"),
    tab: str = typer.Option(
        None, "--tab", help="append to the end of one tab (title or tabId); else the whole doc"
    ),
    account: str = _ACCOUNT_OPT,
) -> None:
    """Append text to the end of a doc (or of one tab with --tab). On a multi-tab doc `--tab` is
    required (a bare append would land in the first tab only — surprising)."""
    _set_account(account)
    body = sys.stdin.read() if (text is None or text == "-") else text
    if tab is None:
        _guard_multi_tab(doc)  # multi-tab: force an explicit --tab (bare append hits tab 0)
    n = gdocs_mod.append_text(doc, body, tab=tab)
    typer.echo(f"appended {n} char(s)", err=True)


@gdocs_app.command("replace")
def gdocs_replace(
    doc: str = typer.Argument(..., help="Google Doc ID or URL"),
    find: str = typer.Argument(..., help="text to find"),
    replace: str = typer.Argument(..., help="replacement text"),
    match_case: bool = typer.Option(False, "--match-case", help="case-sensitive match"),
    tab: str = typer.Option(
        None, "--tab", help="scope the replace to one tab (title or tabId); else the whole doc"
    ),
    all_tabs: bool = typer.Option(
        False, "--all-tabs", help="rewrite EVERY tab (required on a multi-tab doc when no --tab)"
    ),
    force: bool = typer.Option(
        False, "--force", help="with --tab: replace even if it would orphan a comment's anchor"
    ),
    account: str = _ACCOUNT_OPT,
) -> None:
    """Replace every occurrence of FIND with REPLACE. `--tab` scopes it to one tab; a bare replace
    hits the whole doc. On a MULTI-TAB doc a bare replace refuses (it would rewrite every tab —
    e.g. every client in a per-client doc) — pass `--tab` or `--all-tabs`. With --tab, first
    checks open comments and refuses if the replaced text is a comment's quoted anchor (would
    orphan the thread) — `--force` overrides."""
    _set_account(account)
    if tab is not None:
        tab_id = gdocs_mod.resolve_tab(doc, tab)
        if not force:
            _guard_comment_orphans(doc, find)
        n = gdocs_mod.replace_text(doc, find, replace, match_case=match_case, tab_ids=[tab_id])
    else:
        if not all_tabs:
            _guard_multi_tab(doc, extra=" or --all-tabs")  # bare replace clobbers all tabs
        n = gdocs_mod.replace_text(doc, find, replace, match_case=match_case)
    typer.echo(f"replaced {n} occurrence(s)", err=True)


@gdocs_app.command("add-tab")
def gdocs_add_tab(
    doc: str = typer.Argument(..., help="Google Doc ID or URL"),
    title: str = typer.Argument(..., help="title for the new tab"),
    account: str = _ACCOUNT_OPT,
) -> None:
    """Add a tab to a Doc (e.g. a new client/topic in a shared doc); prints its tabId (stdout).
    Then `append --tab <title>` to fill it. Creates a top-level tab at the end."""
    _set_account(account)
    tab_id = gdocs_mod.add_tab(doc, title)
    typer.echo(tab_id)
    typer.echo(f"added tab {title!r}", err=True)


_DRIVE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{20,}$")


def _resolve_folder(folder: str | None) -> str | None:
    """A `--folder` value → a folder ID. A `/folders/` URL or a bare ID passes through; anything
    else is treated as a name and find-or-created (so `--folder Proposals` just works)."""
    if not folder:
        return None
    if "/folders/" in folder or _DRIVE_ID_RE.match(folder):
        return folder
    return gdrive_mod.ensure_folder(folder)


def _ask_tty(prompt: str, flag: str = "--force", as_json: bool = False) -> bool:
    """Yes/no from the controlling terminal — works even when stdin is piped Markdown. No TTY →
    exit 2 naming `flag` (AGENTS.md: non-TTY callers never hang); a typed "n" → False."""
    try:
        with open("/dev/tty", "r+") as tty:
            tty.write(prompt)
            tty.flush()
            return tty.readline().strip().lower() in ("y", "yes")
    except OSError:
        _die(f"no TTY for confirmation — pass {flag}", code="usage", as_json=as_json)


def _confirm_overwrite(target: str, new_md: str, force: bool) -> None:
    """Guard an in-place doc overwrite: pull the current doc, show its title + a diff vs the new
    Markdown, and confirm — unless --force. Aborts if declined or there's no TTY. The title is the
    real wrong-id catch (you notice 'Overwrite "Budget 2026"?' when you meant the proposal)."""
    from googleapiclient.errors import HttpError

    try:
        current = gdrive_mod.export_markdown(target)  # first: a Sheet/Slides id 400s here
        title = gdocs_mod.get_info(target).title
    except HttpError as e:
        if e.resp.status == 400:  # Drive won't export it as markdown: a Sheet/Slides/file id
            _die(f"{target} isn't a Google Doc — `gdocs push` only updates Docs")
        raise
    summary, diff = gdrive_mod.diff_summary(current, new_md)
    typer.echo(f'Overwrite "{title}" ({gdocs_mod.doc_id(target)[:8]}…): {summary}', err=True)
    if force:
        return
    for ln in diff[:80]:
        typer.echo(ln, err=True)
    if len(diff) > 80:
        typer.echo(f"… (+{len(diff) - 80} more diff lines)", err=True)
    if not _ask_tty("Overwrite? [y/N] "):
        _die("aborted — not overwriting (pass --force to skip this check)", code="aborted")


@gdocs_app.command("push")
def gdocs_push(
    markdown_file: Path = typer.Argument(..., help="Markdown file, or '-' for stdin"),
    target: str = typer.Argument(
        None, help="existing doc id or URL to update in place; omit to create a new doc"
    ),
    title: str = typer.Option(
        None, "--title", "-t", help="title for a NEW doc (default: file stem; ignored on update)"
    ),
    folder: str = typer.Option(
        None, "--folder", "-f", help="folder for a NEW doc: id, /folders/ URL, or a name to find-or-create"
    ),
    force: bool = typer.Option(False, "--force", help="skip the overwrite diff/confirm when updating"),
    account: str = _ACCOUNT_OPT,
) -> None:
    """Markdown → Google Doc: prints the id (stdout) + URL (stderr); with TARGET, re-imports into that
    Doc in place after a diff + confirm. Example: `ko gdocs push proposal.md -f Proposals`."""
    _set_account(account)
    if str(markdown_file) == "-":
        md = sys.stdin.read()
    elif not markdown_file.is_file():
        _die(f"no such file: {markdown_file}", code="usage")
    else:
        md = markdown_file.read_text()
    if not md.strip():
        _die("nothing to push — the Markdown is empty", code="usage")
    if target:
        _confirm_overwrite(target, md, force)
        doc = gdrive_mod.push_markdown(md, "", update_id=target)
        typer.echo(doc)
        typer.echo(f"updated: https://docs.google.com/document/d/{doc}/edit", err=True)
        return
    doc_title = title or (markdown_file.stem if str(markdown_file) != "-" else "Untitled")
    new_id = gdrive_mod.push_markdown(md, doc_title, folder_id=_resolve_folder(folder))
    typer.echo(new_id)
    typer.echo(f"created: https://docs.google.com/document/d/{new_id}/edit", err=True)


@gdocs_app.command("comments")
def gdocs_comments(
    doc: str = typer.Argument(..., help="Google Doc ID or URL"),
    show_all: bool = typer.Option(False, "--all", help="include resolved comments"),
    account: str = _ACCOUNT_OPT,
    as_json: bool = typer.Option(False, "--json", help="emit JSON instead of pretty text"),
) -> None:
    """Read review comments + replies off a Doc. Resolved are hidden unless --all."""
    _set_account(account)
    comments = gdrive_mod.list_comments(doc, include_resolved=show_all)
    if as_json:
        typer.echo(json.dumps(comments, default=str))
        return
    if not comments:
        _no_results("no comments", False)
    for c in comments:
        flag = " (resolved)" if c["resolved"] else ""
        head = f"{c['author']} · {c['created_time']}{flag}  [{c['id']}]"
        typer.echo(head)
        if c["quoted_text"]:
            typer.echo(f"  > {c['quoted_text']}")
        typer.echo(f"  {c['content']}")
        for r in c["replies"]:
            typer.echo(f"    ↳ {r['author']} · {r['created_time']}: {r['content']}")
        typer.echo("")


@gdocs_app.command("reply")
def gdocs_reply(
    doc: str = typer.Argument(..., help="Google Doc ID or URL"),
    comment_id: str = typer.Argument(..., help="comment ID (the \\[bracketed] id from `ko gdocs comments`)"),
    text: str = typer.Argument(None, help="reply text (omit or '-' to read stdin)"),
    account: str = _ACCOUNT_OPT,
) -> None:
    """Reply to a comment thread on a Doc (needs the read+write grant)."""
    _set_account(account)
    body = sys.stdin.read() if (text is None or text == "-") else text
    r = gdrive_mod.reply_comment(doc, comment_id, body)
    typer.echo(f"replied to {comment_id} ({r['id']})", err=True)


@gdocs_app.command("shade-table")
def gdocs_shade_table(
    doc: str = typer.Argument(..., help="Google Doc ID or URL"),
    rows: str = typer.Option(None, "--rows", help="comma-sep 0-based rows to shade (-1=last), e.g. 0 = header"),
    cols: str = typer.Option(None, "--cols", help="comma-sep 0-based columns to shade (-1=last)"),
    color: str = typer.Option("#EFEFEF", "--color", help="hex background (default a light grey)"),
    table: int = typer.Option(0, "--table", help="which table if the doc has several (0 = first)"),
    all_tables: bool = typer.Option(
        False, "--all-tables", help="apply to every table in the doc (e.g. shade all headers at once)"
    ),
    account: str = _ACCOUNT_OPT,
) -> None:
    """Background-shade table rows/columns — the bit Markdown can't do. Defaults to the header row
    (row 0); `--cols -1` adds a totals column. `--all-tables` does every table at once (the common
    'shade all headers' shortcut). Re-run after a `push` (a fresh push has no shading)."""
    _set_account(account)
    def _parse(s: str | None) -> list[int] | None:
        if not s:
            return None
        try:
            return [int(x) for x in s.split(",")]
        except ValueError:
            _die(f"bad index list {s!r} — want comma-separated integers like '0,-1'")

    rows_l, cols_l = _parse(rows), _parse(cols)
    if rows_l is None and cols_l is None:
        rows_l = [0]  # convenience default: shade the header row
    n = gdocs_mod.shade_table(
        doc, rows=rows_l, cols=cols_l, color=color, table_index=(None if all_tables else table)
    )
    typer.echo(f"shaded {n} range(s)", err=True)


# --- cal helpers ---


def _fmt_events(events, window_start: str | None = None) -> None:
    """Print events grouped by day, human-readable, in the local zone.

    `window_start` (YYYY-MM-DD) clamps the grouping date for all-day events that started
    before the requested window — so a multi-day event returned by the API shows under the
    queried day rather than its original start date."""
    from datetime import datetime

    zone = gcal_mod.tz()
    last_day = None
    multi = len({ev.account for ev in events}) > 1
    for ev in events:
        if ev.all_day:
            # Clamp: an ongoing all-day event whose start precedes the window boundary should
            # appear under the first day the user asked about, not the day it originally started.
            raw_day = ev.start
            day = max(raw_day, window_start) if window_start and raw_day < window_start else raw_day
            when = "all day"
        else:
            dt = datetime.fromisoformat(ev.start).astimezone(zone)
            day = dt.date().isoformat()
            if ev.end:
                end_dt = datetime.fromisoformat(ev.end).astimezone(zone)
                when = f"{dt:%H:%M}–{end_dt:%H:%M}"
            else:
                when = dt.strftime("%H:%M")
        if day != last_day:
            header = datetime.strptime(day, "%Y-%m-%d").strftime("%a %d %b")
            typer.echo(f"\n{header}")
            last_day = day
        loc = f"  @ {ev.location.replace(chr(10), ', ').replace(chr(13), '')}" if ev.location else ""
        where = f"{ev.account} · {ev.calendar_name}" if multi else ev.calendar_name
        typer.echo(f"  {when:>11}  {ev.summary}  [{where}]{loc}")


def _cal_accounts() -> list[str]:
    """Accounts a cal read covers: the one `-a`/KO_GOOGLE_ACCOUNT names, else all signed in.
    Prints them on stderr — which calendars you're looking at is never a guess."""
    one = os.environ.get("KO_GOOGLE_ACCOUNT")
    accts = [one] if one else (gcal_mod.calendar_accounts() or [google_auth.active_account()])
    typer.echo(f"# cal: {', '.join(accts)}", err=True)
    return accts


def _merged_events(fetch, calendar: list[str] | None, as_json: bool):
    """Events across `_cal_accounts()`; per-account failures go to stderr, not the floor."""
    try:
        events, warnings = gcal_mod.merged(fetch, _cal_accounts(), calendar)
    except ValueError as e:
        _die(str(e), as_json=as_json)
    for w in warnings:
        typer.echo(f"warning: skipped {w}", err=True)
    return events


def _emit_events(events, as_json: bool, empty_note: str, window_start: str | None = None) -> None:
    """JSON or grouped text; no events -> `empty_note` on stderr (and `[]` under --json).

    `window_start` (YYYY-MM-DD) is forwarded to `_fmt_events` to clamp all-day event headers
    for bounded views like `--today` / `cal day`."""
    if not events:
        _no_results(empty_note, as_json)
    if as_json:
        _emit_json(events)
        return
    _fmt_events(events, window_start=window_start)


# --- cal commands ---


@cal_app.callback(invoke_without_command=True)
def _cal_main(
    ctx: typer.Context,
    account: str = _ACCOUNT_OPT,
    days: int = typer.Option(7, "--days", "-d", help="days of agenda (default 7)"),
    today: bool = typer.Option(False, "--today", help="just today"),
    calendar: list[str] = typer.Option(
        None, "--calendar", "-c", help="limit to these calendar(s) by name or id; repeatable"
    ),
    as_json: bool = typer.Option(False, "--json", help="emit JSON (see shape below)"),
) -> None:
    """Agenda across every signed-in account's calendars, merged (bare `ko cal`; `-a` for one).

    `--json` emits an array of events; timed `start`/`end` are ISO8601 in the configured tz
    (with offset), all-day events use bare `YYYY-MM-DD` dates with `all_day: true` and an
    inclusive `end` (a single-day event has end == start)."""
    _set_account(account)
    if ctx.invoked_subcommand is not None:
        _reject_group_flags(
            ctx, days="--days", today="--today", calendar="--calendar", as_json="--json"
        )
        return
    from datetime import datetime as _dt
    n = 1 if today else days
    # For bounded views, clamp all-day event headers to today so ongoing multi-day events
    # don't appear under their original start date header (e.g. a Jul 5–12 event shows
    # under "today" when you run `ko cal --today`, not under "Sun 05 Jul").
    win_start = _dt.now(gcal_mod.tz()).date().isoformat()
    events = _merged_events(
        lambda a, ids: gcal_mod.list_events(days=n, calendar_ids=ids, account=a), calendar, as_json
    )
    _emit_events(events, as_json, f"nothing in the next {n} day(s)", window_start=win_start)


@cal_app.command("day")
def cal_day(
    date_str: str = typer.Argument("today", help="YYYY-MM-DD, 'today', or 'tomorrow'"),
    calendar: list[str] = typer.Option(
        None, "--calendar", "-c", help="limit to these calendar(s) by name or id; repeatable"
    ),
    account: str = _ACCOUNT_OPT,
    as_json: bool = typer.Option(
        False, "--json", help="emit JSON (timed start/end in the configured tz w/ offset; all-day = bare dates + all_day)"
    ),
) -> None:
    """All events for a single day."""
    from datetime import datetime, timedelta

    _set_account(account)
    try:
        _, val = gcal_mod.parse_when(date_str)
    except ValueError as e:
        _die(str(e), as_json=as_json)
    d = val.date() if isinstance(val, datetime) else val
    start = datetime(d.year, d.month, d.day, tzinfo=gcal_mod.tz())
    events = _merged_events(
        lambda a, ids: gcal_mod.list_events(
            time_min=start, time_max=start + timedelta(days=1), calendar_ids=ids, account=a
        ),
        calendar,
        as_json,
    )
    _emit_events(events, as_json, f"nothing on {date_str}", window_start=d.isoformat())


@cal_app.command("add")
def cal_add(
    title: str = typer.Argument(..., help="event title"),
    when: str = typer.Argument(
        ..., help="'YYYY-MM-DDTHH:MM' / 'YYYY-MM-DD HH:MM' (timed) or 'YYYY-MM-DD'/'today'/'tomorrow' (all-day)"
    ),
    end: str = typer.Option(None, "--end", help="end time/date (timed default: +--minutes)"),
    minutes: int = typer.Option(60, "--minutes", "-m", help="duration for a timed event with no --end"),
    cal: str = typer.Option(None, "--cal", help="calendar name or id (default: the `ko cal use` target)"),
    account: str = _ACCOUNT_OPT,
    as_json: bool = typer.Option(False, "--json", help="emit the created event as JSON"),
) -> None:
    """Create an event in the `ko cal use` calendar (`-a`/`--cal` override). Timed if WHEN has a
    time, else all-day. Prints the event id."""
    _set_account(account)
    try:
        acct, cal_id = gcal_mod.add_target(os.environ.get("KO_GOOGLE_ACCOUNT"))
        if cal:
            cal_id = gcal_mod.resolve_calendar_ids([cal], gcal_mod.list_calendars(acct))[0]
        ev = gcal_mod.create_event(title, when, end=end, calendar_id=cal_id, minutes=minutes, account=acct)
    except ValueError as e:
        _die(str(e), as_json=as_json)
    typer.echo(f"created: {ev.summary}  {ev.start}  [{acct} · {ev.calendar_id}]", err=True)
    typer.echo(json.dumps(asdict(ev)) if as_json else ev.id)


@cal_app.command("use")
def cal_use(
    account: str = typer.Argument(None, help="account tag new events go to (omit to show the current target)"),
    calendar: str = typer.Argument(None, help="calendar name or id in that account (default: primary)"),
) -> None:
    """Where `cal add` puts new events — set apart from `ko google use`, so switching mail
    accounts doesn't move your events."""
    if account is not None:
        gcal_mod.set_add_target(account, calendar)
    acct, cal_id = gcal_mod.add_target()
    typer.echo(f"new events → {acct} · {calendar or cal_id}")


@cal_app.command("find")
def cal_find(
    text: str = typer.Argument(..., help="match event titles (case-insensitive substring)"),
    days: int = typer.Option(60, "--days", "-d", help="how far to look (default 60)"),
    past: bool = typer.Option(
        False, "--past", "-p", help="search the past, not the future ('when was my last X')"
    ),
    calendar: list[str] = typer.Option(
        None, "--calendar", "-c", help="limit to these calendar(s) by name or id; repeatable"
    ),
    account: str = _ACCOUNT_OPT,
    as_json: bool = typer.Option(
        False, "--json", help="emit JSON (timed start/end in the configured tz w/ offset; all-day = bare dates + all_day)"
    ),
) -> None:
    """Find events whose title matches TEXT. Forward by default; `--past` for 'when was my last X'."""
    _set_account(account)
    events = _merged_events(
        lambda a, ids: gcal_mod.search_events(text, days=days, past=past, calendar_ids=ids, account=a),
        calendar,
        as_json,
    )
    if past:
        events.reverse()  # merged() sorts ascending; "when was my last X" wants most recent first
    _emit_events(events, as_json, f"no {'past' if past else 'upcoming'} '{text}' within {days} day(s)")


@cal_app.command("cals")
def cal_cals(
    account: str = _ACCOUNT_OPT,
    as_json: bool = typer.Option(False, "--json", help="emit JSON"),
) -> None:
    """List calendars across accounts (TSV: account, id, name, role, primary)."""
    from googleapiclient.errors import HttpError

    _set_account(account)

    rows = []
    for acct in _cal_accounts():
        try:
            rows += [(acct, c) for c in gcal_mod.list_calendars(acct)]
        except (google_auth.GoogleError, google_auth.AuthError, HttpError, *google_auth.NETWORK_ERRORS) as e:
            typer.echo(f"warning: skipped {acct}: {e}", err=True)
    if as_json:
        typer.echo(json.dumps([{"account": a, **asdict(c)} for a, c in rows]))
        return
    for a, c in rows:
        typer.echo(f"{a}\t{c.id}\t{c.name}\t{c.role}\t{'primary' if c.primary else ''}")


# --- gmail helpers ---


def _short_from(raw: str) -> str:
    """'Name <email>' -> Name (or the email if unnamed)."""
    raw = raw.strip()
    if "<" in raw:
        name = raw.split("<", 1)[0].strip().strip('"')
        return name or raw.split("<", 1)[1].rstrip(">")
    return raw


def _who(raw: str, me: str | None) -> str:
    return "me" if me and gmail_mod.email_of(raw) == me.lower() else _short_from(raw)


def _message_json(meta, body: str) -> dict:
    """One message for --json: every header field, the whole body, and the account it came from."""
    return {"account": google_auth.active_account(), **asdict(meta), "body": body}


def _emit_threads(threads, as_json: bool) -> None:
    """One row per thread: unread mark, thread id, latest date, who (count), subject, then the
    latest snippet. `--json` rows carry the account too."""
    if not threads:
        _no_results("no threads", as_json)
    acct = google_auth.active_account()
    if as_json:
        _emit_json([{"account": acct, **asdict(t)} for t in threads])
        return
    me = google_auth.account_status(acct, lookup=False).email
    for t in threads:
        mark = "●" if t.unread else " "
        who = ", ".join(_who(p, me) for p in t.people) or "?"
        count = f" ({t.count})" if t.count > 1 else ""
        typer.echo(f"{mark} {t.id}  {t.date}  {who}{count}  —  {t.subject}")
        if t.snippet:
            typer.echo(f"    {t.snippet[:160].rstrip()}")


def _resolve_body(
    body: str | None,
    body_file: Path | None,
    md: Path | None,
    *,
    required: bool = True,
) -> tuple[str | None, str | None]:
    """Exactly one of --body / --body-file / --md (or none when `required=False`) -> (plain_text, html_or_None).
    `--body-file -` and `--md -` read from stdin. `--md` renders HTML for multipart/alternative."""
    given = [x for x in (body, body_file, md) if x is not None]
    if not given and not required:
        return None, None
    if len(given) != 1:
        _die("pass exactly one of --body / --body-file / --md", code="usage")
    if body is not None:
        return body, None
    src = body_file if body_file is not None else md
    assert src is not None
    if str(src) == "-":
        text = sys.stdin.read()
        base_dir = Path.cwd()
    else:
        try:
            text = src.read_text()
        except OSError as e:
            _die(f"can't read {src}: {e}")
        base_dir = src.parent
    if md is not None:
        html_body = gmail_mod.md_to_html(text, base_dir=base_dir)
        if bare := gmail_mod.images_without_alt(html_body):
            typer.echo(f"[note] no alt text on {', '.join(bare)}: write ![what it shows](file)", err=True)
        return text, html_body
    return text, None


def _gmail_use(account: str | None) -> None:
    """Apply optional subcommand `--account` and print the active Gmail account banner to stderr."""
    _set_account(account)
    typer.echo(f"# gmail: {account_banner()}", err=True)


# --- gmail commands ---


@gmail_app.callback(invoke_without_command=True)
def _gmail_main(
    ctx: typer.Context,
    account: str = _ACCOUNT_OPT,
    n: int = typer.Option(10, "-n", "--n", "--max", help="how many threads (default 10)"),
    unread: bool = typer.Option(False, "--unread", help="only threads with unread mail"),
    as_json: bool = typer.Option(False, "--json", help="emit JSON"),
) -> None:
    """Recent inbox threads (bare `ko gmail`).

    `--json` adds `labels` (union of Gmail labelIds) and `list_unsubscribe` (empty on human
    mail) per thread — newsletter-vs-human triage data."""
    _set_account(account)
    if ctx.invoked_subcommand is not None:
        _reject_group_flags(ctx, n="-n", unread="--unread", as_json="--json")
        return
    typer.echo(f"# gmail: {account_banner()}", err=True)
    threads = gmail_mod.recent_threads(n=n, unread=unread)
    _emit_threads(threads, as_json)


@gmail_app.command("search")
def gmail_search(
    query: list[str] = typer.Argument(..., help="Gmail query, e.g. from:alice newer_than:7d"),
    n: int = typer.Option(10, "-n", "--n", "--max", help="how many (default 10)"),
    unread: bool = typer.Option(False, "--unread", help="only unread"),
    account: str = _ACCOUNT_OPT,
    as_json: bool = typer.Option(False, "--json", help="emit JSON"),
) -> None:
    """Threads matching Gmail's own query syntax (passed verbatim): `ko gmail search is:unread newer_than:2d`."""
    _gmail_use(account)
    q = " ".join(query) + (" is:unread" if unread else "")
    threads = gmail_mod.search_threads(q, n=n)
    _emit_threads(threads, as_json)


@gmail_app.command("from")
def gmail_from(
    who: str = typer.Argument(..., help="sender name or email"),
    n: int = typer.Option(10, "-n", "--n", "--max", help="how many (default 10)"),
    unread: bool = typer.Option(False, "--unread", help="only unread"),
    account: str = _ACCOUNT_OPT,
    as_json: bool = typer.Option(False, "--json", help="emit JSON"),
) -> None:
    """Recent threads with mail from a person (shortcut for `search from:<who>`)."""
    _gmail_use(account)
    sender = who.strip()
    if " " in sender and not (sender.startswith('"') and sender.endswith('"')):
        sender = f'"{sender}"'
    q = f"from:{sender}" + (" is:unread" if unread else "")
    threads = gmail_mod.search_threads(q, n=n)
    _emit_threads(threads, as_json)


@gmail_app.command("view")
def gmail_view(
    msg_id: str = typer.Argument(..., help="message id (from `ko gmail thread`)"),
    full: bool = typer.Option(
        False, "--full", help="print the whole body (default: first ~1500 chars)"
    ),
    account: str = _ACCOUNT_OPT,
    as_json: bool = typer.Option(False, "--json", help="emit JSON (headers + whole body + account)"),
) -> None:
    """Read one message: headers, attachments, and readable body."""
    _gmail_use(account)
    meta, body = gmail_mod.get_message(msg_id)
    if as_json:
        typer.echo(json.dumps(_message_json(meta, body), default=str))
        return
    shown = gmail_mod.readable_body(body)
    typer.echo(f"From:    {meta.from_}")
    if meta.to:
        typer.echo(f"To:      {meta.to}")
    typer.echo(f"Date:    {meta.date}")
    if meta.cc:
        typer.echo(f"Cc:      {meta.cc}")
    typer.echo(f"Subject: {meta.subject}")
    if meta.attachments:
        typer.echo(f"Attachments: {', '.join(meta.attachments)} ({len(meta.attachments)})")
    typer.echo("")
    typer.echo(shown if full else shown[:1500])
    if not full and len(shown) > 1500:
        typer.echo(f"\n… {len(shown) - 1500} more chars — pass --full", err=True)


@gmail_app.command("thread")
def gmail_thread(
    thread_id: str = typer.Argument(..., help="thread id from a list row (or any message id in it)"),
    full: bool = typer.Option(
        False, "--full", help="print each whole body (default: first ~800 chars per message)"
    ),
    account: str = _ACCOUNT_OPT,
    as_json: bool = typer.Option(False, "--json", help="emit a JSON array of messages (whole bodies)"),
) -> None:
    """Read a whole conversation, oldest first; each message shows its id (for `view`, `attach`, `draft reply --msg`)."""
    _gmail_use(account)
    msgs = gmail_mod.get_thread(thread_id)
    if as_json:
        typer.echo(json.dumps([_message_json(m, b) for m, b in msgs], default=str))
        return
    if not msgs:
        typer.echo("no messages", err=True)
        return
    cap = 800
    for i, (meta, body) in enumerate(msgs):
        if i:
            typer.echo("\n" + "─" * 40 + "\n")
        shown = gmail_mod.readable_body(body)
        typer.echo(f"Id:      {meta.id}")
        typer.echo(f"From:    {meta.from_}")
        if meta.to:
            typer.echo(f"To:      {meta.to}")
        typer.echo(f"Date:    {meta.date}")
        if meta.cc:
            typer.echo(f"Cc:      {meta.cc}")
        typer.echo(f"Subject: {meta.subject}")
        if meta.attachments:
            typer.echo(f"Attachments: {', '.join(meta.attachments)} ({len(meta.attachments)})")
        typer.echo("")
        typer.echo(shown if full else shown[:cap])
        if not full and len(shown) > cap:
            typer.echo(f"\n… {len(shown) - cap} more chars — pass --full", err=True)


@gmail_app.command("attach")
def gmail_attach(
    msg_id: str = typer.Argument(..., help="message id (from `ko gmail thread`)"),
    n: int = typer.Argument(
        None, help="which attachment to download (1-based; omit in download mode = all)"
    ),
    out: Path = typer.Option(None, "-o", "--out", help="output dir for downloads (default: cwd)"),
    account: str = _ACCOUNT_OPT,
    as_json: bool = typer.Option(False, "--json", help="emit the attachment list as JSON"),
) -> None:
    """List a message's attachments, or download them.

    Bare `ko gmail attach <id>` lists (TSV: index, filename, size, mimeType; `--json` for the
    array agents parse). Pass N or -o DIR to download: the Nth attachment, or all if N is
    omitted, to DIR (default cwd). Never overwrites — appends -1, -2, …; prints saved paths.
    Downloads compose with `ko doc <file>` (PDF/Office/image → text)."""
    _gmail_use(account)
    download = n is not None or out is not None
    if download:
        paths = gmail_mod.download_attachments(msg_id, index=n, out_dir=out)
        for p in paths:
            typer.echo(str(p))
        typer.echo(f"saved {len(paths)} file(s)", err=True)
        return
    atts = gmail_mod.list_attachments(msg_id)
    if not atts:
        _no_results("no attachments", as_json)
    if as_json:
        _emit_json(atts)
        return
    for a in atts:
        typer.echo(f"{a.index}\t{_tsv_cell(a.filename)}\t{a.size}\t{a.mime_type}")


@gmail_draft_app.command("new")
def gmail_draft_new(
    to: str = typer.Option(..., "--to", help="recipient(s), comma-separated"),
    subject: str = typer.Option(..., "--subject", "-s", help="subject line"),
    body: str = typer.Option(None, "--body", help="body text (plain text/plain)"),
    body_file: Path = typer.Option(None, "--body-file", help="read plain-text body from a file (or `-` for stdin)"),
    md: Path = typer.Option(
        None, "--md", help="Markdown file (or `-` for stdin) → formatted mail (headings, lists, \\[links](url), GFM tables, inline !\\[alt](file))"
    ),
    cc: str = typer.Option(None, "--cc", help="cc recipient(s), comma-separated"),
    attach: list[Path] = typer.Option(
        None, "--attach", "-a", exists=True, dir_okay=False,
        help="attach a file (repeatable); keep the total under ~10 MB",
    ),
    account: str = _ACCOUNT_LONG_OPT,
) -> None:
    """Create a new draft. Prints the draft id (stable across updates). Nothing is sent."""
    _gmail_use(account)
    text, html_body = _resolve_body(body, body_file, md)
    assert text is not None
    draft_id = gmail_mod.create_draft(
        to, subject, text, cc=cc or "", html_body=html_body, attachments=attach or None
    )
    typer.echo(draft_id)
    typer.echo(f"draft created — review/send in Gmail, or `ko gmail draft send {draft_id}`", err=True)


@gmail_draft_app.command("reply")
def gmail_draft_reply(
    thread: str = typer.Argument(..., help="thread id to reply in (or any message id in it)"),
    msg: str = typer.Option(
        None, "--msg", help="answer this message in the thread (default: the latest)"
    ),
    body: str = typer.Option(None, "--body", help="reply text (plain text/plain)"),
    body_file: Path = typer.Option(None, "--body-file", help="read plain-text reply from a file (or `-` for stdin)"),
    md: Path = typer.Option(None, "--md", help="Markdown file (or `-` for stdin) → formatted mail (headings, lists, \\[links](url), GFM tables, inline !\\[alt](file))"),
    all_: bool = typer.Option(False, "--all", help="reply-all (cc the original To+Cc, minus you)"),
    cc: str = typer.Option(
        None, "--cc", help="extra cc recipient(s), comma-separated — added on top of --all's list"
    ),
    attach: list[Path] = typer.Option(
        None, "--attach", "-a", exists=True, dir_okay=False,
        help="attach a file (repeatable); keep the total under ~10 MB",
    ),
    subject: str = typer.Option(
        None, "--subject", "-s", help="override the 'Re: …' subject (a different subject drops threading)"
    ),
    account: str = _ACCOUNT_LONG_OPT,
) -> None:
    """Draft a reply in a thread, to its latest message (`--msg` picks another); replying to your
    own message goes to its recipients. Prints the draft id. Nothing is sent."""
    _gmail_use(account)
    text, html_body = _resolve_body(body, body_file, md)
    assert text is not None
    draft_id, r = gmail_mod.create_reply_draft(
        thread,
        text,
        msg_id=msg,
        html_body=html_body,
        reply_all=all_,
        subject_override=subject,
        extra_cc=cc or "",
        attachments=attach or None,
    )
    typer.echo(draft_id)
    typer.echo(f"reply draft to {r.to} — `ko gmail draft send {draft_id}` to send", err=True)


@gmail_draft_app.command("list")
def gmail_draft_list(
    n: int = typer.Option(10, "-n", "--n", "--max", help="how many (default 10)"),
    account: str = _ACCOUNT_OPT,
    as_json: bool = typer.Option(False, "--json", help="emit JSON"),
) -> None:
    """List drafts (TSV: draft id, to, subject, cc)."""
    _gmail_use(account)
    drafts = gmail_mod.list_drafts(n=n)
    if not drafts:
        _no_results("no drafts", as_json)
    if as_json:
        _emit_json(drafts)
        return
    for d in drafts:
        typer.echo(f"{d.id}\t{_tsv_cell(d.to)}\t{_tsv_cell(d.subject)}\t{_tsv_cell(d.cc)}")


@gmail_draft_app.command("show")
def gmail_draft_show(
    draft_id: str = typer.Argument(..., help="draft id (from `ko gmail draft list`)"),
    account: str = _ACCOUNT_OPT,
    as_json: bool = typer.Option(False, "--json", help="emit JSON (headers, body, attachment names)"),
) -> None:
    """Show a draft: headers, then the body as Markdown (inline images in place as
    `!\\[alt](inline:N)`). Attached files are listed apart, so you can confirm an `--attach` stuck."""
    _gmail_use(account)
    d = gmail_mod.get_draft(draft_id)
    meta = d.meta
    if d.gmail_only_images:
        typer.echo(
            f"[warn] {d.gmail_only_images} image(s) link to your Gmail, so recipients can't see them; "
            "rebuild with `draft update --md` and send without editing in Gmail",
            err=True,
        )
    if as_json:
        typer.echo(json.dumps({
            "draft_id": d.id, **_message_json(meta, d.body), "markdown": d.markdown,
            "attachments": d.attachments,
            "inline_images": d.inline_images, "gmail_only_images": d.gmail_only_images,
        }, default=str))
        return
    typer.echo(f"To:      {meta.to}")
    if meta.cc:
        typer.echo(f"Cc:      {meta.cc}")
    if meta.bcc:
        typer.echo(f"Bcc:     {meta.bcc}")
    typer.echo(f"Subject: {meta.subject}")
    if d.inline_images:
        typer.echo(f"Inline images: {d.inline_images} (in the body)")
    if d.attachments:
        typer.echo(f"Attachments: {', '.join(d.attachments)} ({len(d.attachments)})")
    typer.echo("")
    typer.echo(d.markdown)


@gmail_draft_app.command("update")
def gmail_draft_update(
    draft_id: str = typer.Argument(..., help="draft id to update"),
    body: str = typer.Option(None, "--body", help="new body text (plain text/plain); omit to keep existing body"),
    body_file: Path = typer.Option(None, "--body-file", help="read new plain-text body from a file (or `-` for stdin)"),
    md: Path = typer.Option(None, "--md", help="new Markdown body (or `-` for stdin) → formatted mail (headings, lists, \\[links](url), GFM tables, inline !\\[alt](file))"),
    subject: str = typer.Option(None, "--subject", "-s", help="new subject (else keep the existing)"),
    to: str = typer.Option(None, "--to", help="new To recipient(s) (else keep the existing)"),
    cc: str = typer.Option(
        None, "--cc", help="new Cc list, comma-separated — replaces the existing ('' clears it)"
    ),
    attach: list[Path] = typer.Option(
        None, "--attach", "-a", exists=True, dir_okay=False, help="add a file (repeatable); existing ones stay"
    ),
    drop: bool = typer.Option(False, "--drop-attachments", help="remove the draft's existing attachments"),
    force: bool = typer.Option(False, "--force", hidden=True),  # old name for --drop-attachments
    account: str = _ACCOUNT_LONG_OPT,
) -> None:
    """Update a draft's body, headers, or attachments; anything omitted stays unchanged.
    Draft id is unchanged."""
    _gmail_use(account)
    text, html_body = _resolve_body(body, body_file, md, required=False)
    if text is None and all(x is None for x in (subject, to, cc)) and not attach and not (drop or force):
        _die("nothing to update — pass --body/--md, --to/--cc/--subject, --attach, or --drop-attachments", code="usage")
    u = gmail_mod.update_draft(
        draft_id,
        text,
        html_body=html_body,
        subject_override=subject,
        to_override=to,
        cc_override=cc,
        attachments=attach or None,
        drop_attachments=drop or force,
    )
    typer.echo(f"updated draft {draft_id}", err=True)
    for label, names in (("kept", u.kept), ("added", u.added), ("dropped", u.dropped)):
        if names:
            typer.echo(f"{label}: {', '.join(names)}", err=True)
    if u.inline_dropped:
        typer.echo(f"dropped the old body's {u.inline_dropped} inline image(s)", err=True)


@gmail_draft_app.command("delete")
def gmail_draft_delete(
    draft_id: str = typer.Argument(..., help="draft id (from `ko gmail draft list`)"),
    yes: bool = typer.Option(False, "--yes", "-y", help="skip the confirm (required when not a TTY)"),
    account: str = _ACCOUNT_OPT,
) -> None:
    """Delete a draft for good (it skips Trash). Shows to/subject/attachments and confirms first."""
    _gmail_use(account)
    info = gmail_mod.draft_summary(draft_id)
    if not yes:
        prompt = (
            f"delete draft to {info['to'] or '(no one)'} — {info['subject']!r} "
            f"({info['attachments']} attachment(s))? It skips Trash"
        )
        if sys.stdin.isatty():
            typer.confirm(prompt, abort=True)
        else:
            typer.echo(f"{prompt}: refusing without a TTY — pass --yes", err=True)
            raise typer.Exit(2)
    gmail_mod.delete_draft(draft_id, yes=True)
    typer.echo(f"deleted draft {draft_id}: {info['subject']!r}", err=True)


@gmail_draft_app.command("send")
def gmail_draft_send(
    draft_id: str = typer.Argument(..., help="draft id to send"),
    yes: bool = typer.Option(False, "--yes", "-y", help="skip the confirm (required when not a TTY)"),
    account: str = _ACCOUNT_OPT,
) -> None:
    """Send a draft. OPT-IN: refuses unless `\\[gmail] allow_send = true` in config.toml or
    KO_GMAIL_SEND=1 — drafting is the default; a human sends from Gmail. Confirms first (shows
    to/subject/attachment count). Also refuses if the body says 'attached' but nothing is attached
    (--yes overrides). No scheduled-send API — create the draft, schedule it in Gmail's UI."""
    _gmail_use(account)
    if not gmail_mod.send_allowed():
        _die(
            "sending is disabled — drafts are the default workflow. Enable with "
            "`[gmail] allow_send = true` in config.toml or KO_GMAIL_SEND=1."
        )
    info = gmail_mod.draft_summary(draft_id)
    if info["mentions_attachment"] and info["attachments"] == 0 and not yes:
        _die(
            "body says 'attached' but the draft has no attachments — attach or pass --yes",
            code="usage",
        )
    if not yes:
        prompt = (
            f"send draft to {info['to']}"
            + (f" cc {info['cc']}" if info["cc"] else "")
            + f" — {info['subject']!r} ({info['attachments']} attachment(s))?"
        )
        if sys.stdin.isatty():
            typer.confirm(prompt, abort=True)
        else:
            typer.echo("refusing to send without a TTY — pass --yes", err=True)
            raise typer.Exit(2)
    sent_id = gmail_mod.send_draft(draft_id)
    typer.echo(sent_id)
    typer.echo("sent", err=True)


# --- drive commands ---


@drive_app.callback()
def _drive_account(
    account: str = _ACCOUNT_OPT,
) -> None:
    """Pick the Google account for this command (one token covers Sheets/Docs/Drive/Calendar)."""
    _set_account(account)


def _drive_file_row(f: gdrive_mod.DriveFile) -> dict:
    return {
        "path": f.rel.as_posix(),  # a "/" in a Drive name becomes "_" here; `name` is the real one
        "name": f.name,
        "id": f.id,
        "mime": f.mime,
        "size": f.size,
        "modified": f.modified.isoformat(),
    }


@drive_app.command("find")
def drive_find(
    name: list[str] = typer.Argument(..., help="words in the name (Drive matches word starts)"),
    n: int = typer.Option(30, "-n", "--n", min=1, max=100, help="max results (default 30, max 100)"),
    account: str = _ACCOUNT_OPT,
    as_json: bool = typer.Option(False, "--json", help="JSON list (adds url) instead of TSV"),
) -> None:
    """Find folders and files by name, folders first. TSV: kind, name, in folder, modified, id."""
    _set_account(account)
    q = " ".join(name).strip()
    found = gdrive_mod.find(q, n=n)
    if not found:
        _no_results(f"nothing named like {q!r}", as_json)
    if as_json:
        _emit_json([{"kind": "folder" if f.folder else "file", "name": f.name, "parent": f.parent, "modified": f.modified.isoformat(), "id": f.id, "url": f.url, "mime": f.mime} for f in found])
        return
    for f in found:
        typer.echo("\t".join(_tsv_cell(v) for v in ("folder" if f.folder else "file", f.name, f.parent, f"{f.modified:%Y-%m-%d}", f.id)))


@drive_app.command("ls")
def drive_ls(
    folder: str = typer.Argument(..., help="Drive folder URL, id, or `root` (My Drive)"),
    top: bool = typer.Option(False, "-1", "--top", help="this folder only, subfolders included (ending in /)"),
    account: str = _ACCOUNT_OPT,
    as_json: bool = typer.Option(False, "--json", help="JSON list instead of TSV"),
) -> None:
    """List every file under a folder, recursively; `-1` for one level. TSV: path, size, modified, id."""
    _set_account(account)
    if top:
        items = gdrive_mod.children(folder)
        if not items:
            _no_results("folder is empty", as_json)
        if as_json:
            _emit_json([{**_drive_file_row(f), "path": f.name + ("/" if f.mime == gdrive_mod.FOLDER_MIME else "")} for f in items])
            return
        for f in items:
            is_dir = f.mime == gdrive_mod.FOLDER_MIME
            size = "-" if f.size is None else str(f.size)
            typer.echo(f"{f.rel.as_posix() + ('/' if is_dir else '')}\t{size}\t{f.modified:%Y-%m-%d}\t{f.id}")
        return
    tree = gdrive_mod.walk(folder)
    for f in tree.unsupported:
        typer.echo(f"skipped {f.rel.as_posix()} ({f.mime.rsplit('.', 1)[-1]}: no export)", err=True)
    if not tree.files:
        _no_results("folder is empty", as_json)
    if as_json:
        typer.echo(json.dumps([_drive_file_row(f) for f in tree.files], indent=2))
        return
    for f in tree.files:
        size = "-" if f.size is None else str(f.size)
        typer.echo(f"{f.rel.as_posix()}\t{size}\t{f.modified:%Y-%m-%d}\t{f.id}")


def _pull_target(target: str, dest: Path | None) -> tuple[str, Path]:
    """`pull <dir>` re-syncs a dir that has a manifest; otherwise target is a folder URL/id and
    dest defaults to a slug of the folder's name in the cwd."""
    p = Path(target)
    if dest is None and (p / gdrive_mod.MANIFEST).exists():
        return gdrive_mod.Manifest.load(p).folder, p
    from .publish import slugify

    return target, dest or Path(slugify(gdrive_mod.folder_name(target)))


def _emit_sync(rows: list[tuple[str, str]], summary: str, as_json: bool, payload: dict) -> None:
    if as_json:
        typer.echo(json.dumps(payload, indent=2))
    else:
        for action, path in rows:
            typer.echo(f"{action}\t{path}")
    typer.echo(summary, err=True)


@drive_app.command("pull")
def drive_pull(
    target: str = typer.Argument(..., help="Drive folder URL/id, or a local dir pulled before"),
    dest: Path = typer.Argument(None, help="local dir (default: ./<folder-name-slug>)"),
    dry_run: bool = typer.Option(False, "--dry-run", "-n", help="report only; download nothing"),
    force: bool = typer.Option(False, "--force", help="on a both-sides-changed file, Drive wins"),
    account: str = _ACCOUNT_OPT,
    as_json: bool = typer.Option(False, "--json", help="JSON result instead of TSV"),
) -> None:
    """Sync a folder down (never deletes; Docs/Sheets/Slides arrive as docx/xlsx/pptx). Example: `ko drive pull <url> data/acme`, later `ko drive pull data/acme`."""
    _set_account(account)
    folder, dest = _pull_target(target, dest)
    res = gdrive_mod.pull(folder, dest, dry_run=dry_run, force=force)
    rows = (
        [("added", f.rel.as_posix()) for f in res.added]
        + [("updated", f.rel.as_posix()) for f in res.updated]
        + [("conflict", f.rel.as_posix()) for f in res.conflicts]
        + [("local-edit", f.rel.as_posix()) for f in res.local_edits]
        + [("local-only", p.as_posix()) for p in res.local_only]
        + [("duplicate", f.rel.as_posix()) for f in res.duplicates]
        + [("unsupported", f.rel.as_posix()) for f in res.unsupported]
    )
    verb = "would download" if dry_run else "downloaded"
    summary = (
        f"{verb} {len(res.added)} new + {len(res.updated)} changed, {len(res.skipped)} unchanged"
        f" → {dest}"
    )
    if dry_run and (todo := res.added + res.updated):
        size = sum(f.size or 0 for f in todo)
        natives = sum(f.size is None for f in todo)
        summary += f" ({size / 1e6:.1f} MB" + (f" + {natives} Google file(s), size unknown until exported" if natives else "") + ")"
    if res.local_edits:
        summary += f"; {len(res.local_edits)} local edit(s) kept (`ko drive push` sends them)"
    if res.conflicts:
        summary += f"; {len(res.conflicts)} conflict(s) left alone — --force lets Drive win"
    if res.duplicates:
        summary += f"; {len(res.duplicates)} skipped: same name as another file, case ignored — rename one in Drive"
    payload = {
        "dest": str(dest),
        **{k: [f.rel.as_posix() for f in getattr(res, k)] for k in ("added", "updated", "skipped", "conflicts", "local_edits", "duplicates", "unsupported")},
        "local_only": [p.as_posix() for p in res.local_only],
    }
    _emit_sync(rows, summary, as_json, payload)
    if res.conflicts:
        raise typer.Exit(1)


def _push_rows(res: gdrive_mod.PushResult) -> tuple[list[tuple[str, str]], dict]:
    rows = (
        [("create", p.as_posix()) for p in res.created]
        + [("update", p.as_posix()) for p in res.updated]
        + [("conflict", p.as_posix()) for p in res.conflicts]
        + [("remote-edit", p.as_posix()) for p in res.remote_edits]
        + [("native", p.as_posix()) for p in res.native]
    )
    keys = ("created", "updated", "skipped", "conflicts", "remote_edits", "native")
    return rows, {k: [p.as_posix() for p in getattr(res, k)] for k in keys}


@drive_app.command("push")
def drive_push(
    src: Path = typer.Argument(..., help="local dir (pulled before, or a fresh dir + FOLDER), or one file"),
    folder: str = typer.Argument(None, help="Drive folder URL/id (default: the dir's manifest); for one file, a folder or the file to replace"),
    dry_run: bool = typer.Option(False, "--dry-run", "-n", help="show the plan; upload nothing"),
    force: bool = typer.Option(False, "--force", help="on conflicts, local wins (else nothing uploads)"),
    yes: bool = typer.Option(False, "--yes", "-y", help="skip the confirm (required without a TTY)"),
    account: str = _ACCOUNT_OPT,
    as_json: bool = typer.Option(False, "--json", help="JSON result instead of TSV"),
) -> None:
    """Upload local changes: new files created, changed ones updated in place (same id + sharing); refuses both-sides-changed unless --force. One file: `ko drive push report.pdf <folder>` adds it, or replaces the file of that name in place."""
    _set_account(account)
    if not src.exists():
        _die(f"{src} doesn't exist", code="usage", as_json=as_json)
    if src.is_file():
        _push_one(src, folder, dry_run=dry_run, yes=yes, as_json=as_json)
        return
    plan = gdrive_mod.push(src, folder, dry_run=True, force=force)
    rows, payload = _push_rows(plan)
    n = len(plan.created) + len(plan.updated)
    if plan.conflicts:
        _emit_sync(rows, f"{len(plan.conflicts)} conflict(s) — nothing uploaded. Pull first, or --force to make local win", as_json, payload)
        raise typer.Exit(1)
    if dry_run or n == 0:
        _emit_sync(rows, f"would upload {n} file(s) ({len(plan.skipped)} unchanged)" if dry_run else "nothing to upload", as_json, payload)
        return
    if not yes:
        for action, path in rows:
            typer.echo(f"{action}\t{path}", err=True)
        if not _ask_tty(f"Upload {n} file(s) to Drive? [y/N] ", "--yes", as_json):
            _die("aborted — nothing uploaded (pass --yes to skip this check)", code="aborted", as_json=as_json)
    res = gdrive_mod.push(src, folder, force=force)
    rows, payload = _push_rows(res)
    _emit_sync(rows, f"uploaded {len(res.created)} new + {len(res.updated)} changed", as_json, payload)


def _push_one(src: Path, target: str | None, *, dry_run: bool, yes: bool, as_json: bool) -> None:
    if not target:
        _die("one file needs a target: a Drive folder, or the file to replace", code="usage", as_json=as_json)
    plan = gdrive_mod.plan_push_file(src, target)
    if plan.file_id:
        what = f"replace {plan.name} in {plan.folder} with {plan.path.name} (owner {plan.owner}, last edit {plan.modified})"
    else:
        what = f"add {plan.path.name} to {plan.folder}"
    payload = {"action": "replace" if plan.file_id else "create", "name": plan.path.name, "folder": plan.folder,
               "id": plan.file_id, "owner": plan.owner or None, "modified": plan.modified or None}
    if dry_run:
        _emit_sync([], f"would {what}", as_json, payload)
        return
    if not yes and not _ask_tty(f"{what[0].upper()}{what[1:]}? [y/N] ", "--yes", as_json):
        _die("aborted — nothing uploaded (pass --yes to skip this check)", code="aborted", as_json=as_json)
    done = gdrive_mod.push_file(plan)
    payload["id"] = done["id"]
    if as_json:
        _emit_json(payload)
    else:
        typer.echo(done["id"])
    typer.echo(("replaced " if plan.file_id else "added ") + f"{plan.path.name} in {plan.folder}", err=True)


@drive_app.command("info")
def drive_info(
    item: str = typer.Argument(..., help="file or folder URL or id"),
    account: str = _ACCOUNT_OPT,
    as_json: bool = typer.Option(False, "--json", help="one JSON object instead of lines"),
) -> None:
    """A file's or folder's name, folder path, owner, last edit, link, and who has access."""
    _set_account(account)
    i = gdrive_mod.info(item)
    if as_json:
        _emit_json({**i.__dict__})
        return
    for k, v in (("name", i.name), ("path", i.path), ("owner", i.owner), ("edited", i.modified), ("url", i.url), ("id", i.id)):
        typer.echo(f"{k}\t{v}")
    for a in i.access:
        typer.echo(f"access\t{a['role']}\t{a['who']}")
    if not i.access:
        typer.echo("sharing hidden: only owners and editors can see it", err=True)


@drive_app.command("mkdir")
def drive_mkdir(
    name: str = typer.Argument(..., help="folder name"),
    parent: str = typer.Argument("root", help="parent folder URL or id (default: the top of My Drive)"),
    account: str = _ACCOUNT_OPT,
) -> None:
    """Make a folder, or find the one already there by that name; prints its id."""
    _set_account(account)
    fid, created = gdrive_mod.make_folder(name, parent)
    typer.echo(fid)
    typer.echo(f"{'created' if created else 'already there'}: https://drive.google.com/drive/folders/{fid}", err=True)


@drive_app.command("mv")
def drive_mv(
    items: list[str] = typer.Argument(..., help="files or folders (URL or id; `ko drive find` / `ls` give ids), then the target folder"),
    dry_run: bool = typer.Option(False, "--dry-run", "-n", help="show the plan; move nothing"),
    yes: bool = typer.Option(False, "--yes", "-y", help="skip the confirm (required without a TTY)"),
    account: str = _ACCOUNT_OPT,
    as_json: bool = typer.Option(False, "--json", help="JSON result instead of TSV"),
) -> None:
    """Move files or folders into a folder; ids and links stay the same, sharing becomes the target folder's. Example: `ko drive mv <id> <id> <folder>`."""
    _set_account(account)
    if len(items) < 2:
        _die("give at least one file and a target folder", code="usage", as_json=as_json)
    *what, folder = items
    plan = gdrive_mod.plan_move(what, folder)
    target, moves = plan.folder, plan.moves
    rows = [("already-there" if m.already else "move", f"{m.name}\t{m.src} → {target}") for m in moves]
    todo = [m for m in moves if not m.already]
    payload = {"target": target, "moves": [{"id": m.id, "name": m.name, "from": m.src, "already": m.already} for m in moves]}
    if dry_run or not todo:
        _emit_sync(rows, f"would move {len(todo)} item(s) to {target}" if dry_run else "nothing to move", as_json, payload)
        return
    if not yes:
        for action, line in rows:
            typer.echo(f"{action}\t{line}", err=True)
        if not _ask_tty(f"Move {len(todo)} item(s) to {target}? They take on its sharing. [y/N] ", "--yes", as_json):
            _die("aborted — nothing moved (pass --yes to skip this check)", code="aborted", as_json=as_json)
    gdrive_mod.move(plan)
    _emit_sync(rows, f"moved {len(todo)} item(s) to {target}", as_json, payload)


# --- contacts commands ---


def _emit_contacts(people, as_json: bool, empty_note: str) -> None:
    if not people:
        _no_results(empty_note, as_json)
    if as_json:
        _emit_json(people)
        return
    for p in people:
        org = f"{p.org} ({p.title})" if p.org and p.title else (p.org or p.title)
        typer.echo(
            "\t".join(
                _tsv_cell(v)
                for v in (p.name, ", ".join(p.emails), ", ".join(p.phones), org)
            )
        )


@contacts_app.callback()
def _contacts_account(
    account: str = _ACCOUNT_OPT,
) -> None:
    """Pick the Google account for this command."""
    _set_account(account)


@contacts_app.command("search")
def contacts_search(
    query: list[str] = typer.Argument(..., help="name, email, phone, or org to search for"),
    n: int = typer.Option(10, "-n", "--n", help="max matches per source (default 10, max 30)"),
    other: bool = typer.Option(
        False, "--other", help="also search Other contacts (people you've emailed but never saved)"
    ),
    account: str = _ACCOUNT_OPT,
    as_json: bool = typer.Option(False, "--json", help="emit JSON instead of TSV"),
) -> None:
    """Search Google Contacts (also bare `ko contacts <query>`). TSV: name, emails, phones, org."""
    _set_account(account)
    typer.echo(f"# contacts: {account_banner()}", err=True)
    q = " ".join(query).strip()
    try:
        people = contacts_mod.search(q, n=n, include_other=other)
    except ValueError as e:
        _die(str(e), as_json=as_json, code="usage")
    miss = (
        f"no contacts matching {q!r}"
        if other
        else f"no saved contacts matching {q!r} — try `--other` for emailed-but-unsaved"
    )
    _emit_contacts(people, as_json, miss)


@contacts_app.command("ls")
def contacts_ls(
    n: int = typer.Option(50, "-n", "--n", help="max contacts (default 50; 0 = all)"),
    other: bool = typer.Option(
        False, "--other", help="list Other contacts (people you've emailed but never saved)"
    ),
    account: str = _ACCOUNT_OPT,
    as_json: bool = typer.Option(False, "--json", help="emit JSON instead of TSV"),
) -> None:
    """List saved Google Contacts (or `--other` for emailed-but-unsaved). TSV: name, emails, phones, org."""
    _set_account(account)
    typer.echo(f"# contacts: {account_banner()}", err=True)
    try:
        people = contacts_mod.list_other(n=n) if other else contacts_mod.list_contacts(n=n)
    except ValueError as e:
        _die(str(e), as_json=as_json, code="usage")
    _emit_contacts(people, as_json, "no other contacts" if other else "no contacts")


# --- nb (Gemini Notebook) commands ---

_NB_HELP = "notebook title (exact or unique substring), ID, resource name, or URL"


@nb_app.callback()
def _nb_account(
    account: str = _ACCOUNT_OPT,
) -> None:
    """Pick the Google account for this command (must be a personal Gmail account)."""
    _set_account(account)


@nb_app.command("ls")
def nb_ls(
    n: int = typer.Option(0, "-n", "--n", help="max notebooks (0 = all)"),
    include_shared: bool = typer.Option(False, "--all", help="include shared notebooks (default: owned only)"),
    account: str = _ACCOUNT_OPT,
    as_json: bool = typer.Option(False, "--json", help="emit JSON instead of TSV"),
) -> None:
    """List Gemini Notebooks (TSV: title, created, id)."""
    _set_account(account)
    typer.echo(f"# nb: {account_banner()}", err=True)
    try:
        notebooks = notebook_mod.list_notebooks(owned_only=not include_shared, n=n)
    except ValueError as e:
        _die(str(e), as_json=as_json, code="usage")
    if not notebooks:
        _no_results("no notebooks", as_json)
    if as_json:
        _emit_json(notebooks)
        return
    for nb in notebooks:
        typer.echo(
            "\t".join(_tsv_cell(v) for v in (nb.title, _fmt_day(nb.created), nb.id))
        )


@nb_app.command("show")
def nb_show(
    notebook: str = typer.Argument(..., help=_NB_HELP),
    account: str = _ACCOUNT_OPT,
    as_json: bool = typer.Option(False, "--json", help="emit JSON instead of TSV"),
) -> None:
    """List sources in a notebook (TSV: title, type, url, state)."""
    _set_account(account)
    typer.echo(f"# nb: {account_banner()}", err=True)
    nb = notebook_mod.resolve_notebook(notebook)
    typer.echo(f"# notebook: {nb.title} ({nb.id})", err=True)
    sources = notebook_mod.list_sources(nb.id)
    if not sources:
        _no_results(f"no sources in {nb.title!r}", as_json)
    if as_json:
        _emit_json(sources)
        return
    for s in sources:
        typer.echo(
            "\t".join(_tsv_cell(v) for v in (s.title, s.kind, s.url, s.state))
        )


@nb_app.command("new")
def nb_new(
    title: str = typer.Argument(..., help="notebook title"),
    account: str = _ACCOUNT_OPT,
    as_json: bool = typer.Option(False, "--json", help="emit the created notebook as JSON"),
) -> None:
    """Create a Gemini Notebook; prints the new notebook id."""
    _set_account(account)
    typer.echo(f"# nb: {account_banner()}", err=True)
    try:
        nb = notebook_mod.create_notebook(title)
    except ValueError as e:
        _die(str(e), as_json=as_json, code="usage")
    typer.echo(f"created: {nb.title} ({nb.id})", err=True)
    if as_json:
        _emit_json(nb)
    else:
        typer.echo(nb.id)


@nb_app.command("rename")
def nb_rename(
    notebook: str = typer.Argument(..., help=_NB_HELP),
    title: str = typer.Argument(..., help="new notebook title"),
    account: str = _ACCOUNT_OPT,
    as_json: bool = typer.Option(False, "--json", help="emit the updated notebook as JSON"),
) -> None:
    """Rename a Gemini Notebook; prints its id."""
    _set_account(account)
    typer.echo(f"# nb: {account_banner()}", err=True)
    if not title.strip():
        _die("notebook title cannot be empty", as_json=as_json, code="usage")
    nb = notebook_mod.resolve_notebook(notebook)
    try:
        updated = notebook_mod.rename_notebook(nb.id, title)
    except ValueError as e:
        _die(str(e), as_json=as_json, code="usage")
    typer.echo(f"renamed: {nb.title!r} → {updated.title!r} ({updated.id})", err=True)
    if as_json:
        _emit_json(updated)
    else:
        typer.echo(updated.id)


@nb_app.command("add")
def nb_add(
    notebook: str = typer.Argument(..., help=_NB_HELP),
    targets: list[str] = typer.Argument(..., help="URL(s), local file(s), or `-` for Markdown from stdin"),
    fetch_urls: bool = typer.Option(
        False, "--fetch", help="push URLs through `ko fetch` and add as Markdown (for logins/paywalls)"
    ),
    title: str = typer.Option(None, "--title", "-t", help="display name (single source only)"),
    account: str = _ACCOUNT_OPT,
    as_json: bool = typer.Option(False, "--json", help="emit JSON results instead of TSV"),
) -> None:
    """Add URL(s), local file(s) (up to 200 MiB), or stdin (`-`) to a notebook and wait until ready."""
    _set_account(account)
    typer.echo(f"# nb: {account_banner()}", err=True)
    if targets.count("-") > 1:
        _die("`-` (stdin) can only be passed once", as_json=as_json, code="usage")
    if title and len(targets) > 1:
        _die("--title can only be used when adding a single source", as_json=as_json, code="usage")
    stdin_text = sys.stdin.read() if "-" in targets else None
    nb = notebook_mod.resolve_notebook(notebook)
    typer.echo(f"# notebook: {nb.title} ({nb.id})", err=True)
    try:
        results = notebook_mod.add_sources(
            nb.id,
            targets,
            stdin_text=stdin_text,
            fetch_urls=fetch_urls,
            title=title,
        )
    except ValueError as e:
        _die(str(e), as_json=as_json, code="usage")

    if as_json:
        _emit_json(results)
    else:
        for r in results:
            src = r.source
            typer.echo(
                "\t".join(
                    _tsv_cell(v)
                    for v in (
                        r.status,
                        src.title if src else r.target,
                        src.kind if src else "",
                        src.id if src else "",
                    )
                )
            )

    failed = [r for r in results if r.status == "failed"]
    for r in results:
        if r.status == "skipped":
            typer.echo(f"skipped {r.target}: {r.error}", err=True)
        elif r.status == "failed":
            typer.echo(f"FAILED {r.target}: {r.error}", err=True)
    if failed:
        raise typer.Exit(1)
