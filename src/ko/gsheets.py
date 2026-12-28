"""Google Sheets reader/writer — generic primitives over the Sheets v4 API.

Designed so an agent (or me at a terminal) can understand a sheet's structure and
safely read/write it. No project-specific shortcuts — this module stays generic;
project-specific shortcuts belong in the calling project.

Reads use the read-only scope; writes use the read+write scope (run `ko google auth`
once — it grants write access, which also covers reads). Write safety: the shape-aware
writers (`write_values`, `write_ranges`, `write_row`/`write_column`, `write_df`) refuse
to clobber occupied cells — including formulas that currently display blank — unless
`overwrite=True`, and the error lists exactly which cells are in the way. The low-level
primitives (`write_range`, `batch_update`, `add_tab`, `delete_tab`, `create_spreadsheet`)
have no guard; prefer the shape-aware ones.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import NoReturn

import httpx2 as httpx
from googleapiclient.errors import HttpError

from ko.dirs import state_dir, write_atomic
from ko.google_auth import (
    GoogleError,
    get_credentials,
    id_from_url,
    raise_for_status,
    service,
)


@dataclass
class TabDetails:
    """One tab's shape, no cell data. `rows` and `cols` are the grid's size, not the used range
    (None on a tab that is only a chart); the rest count what the tab carries."""
    name: str
    gid: int
    rows: int | None
    cols: int | None
    hidden: bool
    frozen_rows: int
    frozen_cols: int
    merges: int
    charts: int
    tables: int
    filters: int  # 1 when the tab's filter is on (saved filter views aren't counted)
    protected: int
    banded: int
    colour_rules: int


@dataclass
class SheetInfo:
    id: str
    title: str
    tabs: list[str]
    details: list[TabDetails] = field(default_factory=list)  # filled by get_info(details=True)


class SheetsError(GoogleError):
    pass


class SheetsNotFound(SheetsError):
    pass


class SheetsPermissionDenied(SheetsError):
    pass


class SheetsOverwriteError(SheetsError):
    pass


class SheetsAliasError(SheetsError):
    pass


def _handle(e: HttpError, context: str) -> NoReturn:
    raise_for_status(
        e,
        context,
        not_found=SheetsNotFound,
        permission=SheetsPermissionDenied,
        hint="Is the sheet accessible to the signed-in account, and for a write did you `ko google auth`?",
    )


def _svc(write: bool = False):
    """The Sheets service — read-only by default, read+write when write=True."""
    return service("sheets", readonly=not write)


# --- helpers ------------------------------------------------------------


def sheet_id(value: str) -> str:
    """Accept a Google Sheets URL or a bare spreadsheet ID; return the ID."""
    return id_from_url(value, "spreadsheets")


# --- learned sheet aliases ----------------------------------------------
#
# No Drive scope exists (ko can't browse Drive), so it can't look a sheet up by name — instead it
# LEARNS names from use: every read through get_info() upserts the sheet's own title -> id into a
# small JSON cache, so next time you can say `ko gsheets get Cars` instead of pasting the id. The
# title is the natural alias and stays current: the id is stable, so each read refreshes it.

_ALIASES_FILE = "gsheets_aliases.json"
_SHEET_ID_RE = re.compile(r"^[A-Za-z0-9_-]{40,}$")  # real Google file IDs are long (~44 chars)


def aliases_path() -> Path:
    return state_dir() / _ALIASES_FILE


def load_aliases() -> dict[str, dict]:
    """The alias cache {alias: {"id", "title", "last_used"}} — {} if missing or unreadable."""
    try:
        return json.loads(aliases_path().read_text())
    except (OSError, ValueError):
        return {}


def save_aliases(data: dict) -> None:
    # Atomic: hand-pinned aliases aren't rebuildable, and load_aliases() answers a corrupt file
    # with {}, so a crash mid-write would silently drop every pin.
    write_atomic(aliases_path(), json.dumps(data, indent=2, sort_keys=True))


def alias_key(name: str) -> str:
    """A name reduced to a comparable key: strip leading non-word chars, casefold — the same
    normalisation `ko tt` uses for list names, so 'Cars ' and 'cars' match."""
    return re.sub(r"^\W+", "", name.strip()).casefold()


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def remember_sheet(spreadsheet_id: str, title: str) -> None:
    """Upsert `title` -> id into the alias cache. Best-effort — a read must never fail because the
    cache couldn't be written."""
    if not title:
        return
    try:
        data = load_aliases()
        if data.get(title, {}).get("pinned"):
            return  # a hand-pinned alias is the human's word — learning never overwrites it
        data[title] = {"id": spreadsheet_id, "title": title, "last_used": _now()}
        save_aliases(data)
    except OSError:
        pass


def looks_like_id(value: str) -> bool:
    """Does this look like a bare Google Sheet ID (long base64ish token) rather than a name?"""
    return bool(_SHEET_ID_RE.match(value.strip()))


def set_alias(name: str, id_or_url: str) -> str:
    """Pin a custom alias by hand; returns the resolved spreadsheet id it now points at.
    Pins outrank learned titles in resolve_sheet and are never overwritten by learning."""
    if "/spreadsheets/d/" in name or looks_like_id(name):
        raise SheetsAliasError(f"{name!r} looks like a sheet id/URL — resolve_sheet would never "
                               "reach it as a name. Pick a human name for the alias.")
    if "/spreadsheets/d/" not in id_or_url and not looks_like_id(id_or_url):
        raise SheetsAliasError(f"{id_or_url!r} doesn't look like a sheet id or URL — a typo here "
                               "would only fail later, at API time")
    sid = sheet_id(id_or_url)
    data = load_aliases()
    data[name] = {"id": sid, "title": name, "last_used": _now(), "pinned": True}
    save_aliases(data)
    return sid


def resolve_sheet(ref: str) -> str:
    """A URL, bare ID, or learned name -> spreadsheet id. A URL or long ID passes straight through
    (via sheet_id); a name is matched against the alias cache — exact match-key first, then a
    unique substring. Ambiguous or unknown names raise SheetsAliasError (never guess — the `ko tt
    done` pattern)."""
    v = ref.strip()
    if "/spreadsheets/d/" in v or looks_like_id(v):
        return sheet_id(v)
    aliases = load_aliases()
    key = alias_key(v)
    # ALL exact-key matches, pins first: a hand-pinned "cars" must not be shadowed by a learned
    # title "Cars" (dict order is sort_keys — capitals sort first). Distinct ids with no pin to
    # break the tie is ambiguity, not a coin toss — this feeds writes.
    exact = [(name, rec) for name, rec in aliases.items() if alias_key(name) == key]
    if exact:
        pinned = [rec for _, rec in exact if rec.get("pinned")]
        if pinned:
            return pinned[0]["id"]
        ids = {rec["id"] for _, rec in exact}
        if len(ids) == 1:
            return exact[0][1]["id"]
        names = ", ".join(sorted(name for name, _ in exact))
        raise SheetsAliasError(
            f"{len(exact)} known sheets match {ref!r} exactly ({names}) but point at different "
            "spreadsheets — pin one (`ko gsheets alias`) or pass the id/URL"
        )
    matches = [(name, rec) for name, rec in aliases.items() if key and key in alias_key(name)]
    if len(matches) == 1:
        return matches[0][1]["id"]
    if len(matches) > 1:
        names = ", ".join(sorted(name for name, _ in matches))
        raise SheetsAliasError(
            f"{len(matches)} known sheets match {ref!r}: {names} — use a more specific name, or the id/URL"
        )
    raise SheetsAliasError(
        f"no sheet named {ref!r} — ko only knows sheets it has already touched. Pass the id or URL "
        "once (ko learns its title), or pin it: `ko gsheets alias <name> <id-or-url>`"
    )


def quote_tab(title: str) -> str:
    """A bare tab title -> an A1 range naming that whole tab, single-quoting when the title has
    spaces or A1-special characters ('New biz props' -> "'New biz props'", an embedded ' doubled).
    A title that's already a safe bareword (letters/digits/underscore) is passed through. Pure."""
    if re.fullmatch(r"[A-Za-z0-9_]+", title):
        return title
    return "'" + title.replace("'", "''") + "'"


def pad_rectangular(rows: list[list]) -> list[list]:
    """Pad every row out to the width of the widest with '' so the block is a true rectangle. The
    Sheets API truncates each row at its last non-empty cell, so a read comes back ragged — column
    7 silently becomes column 5 under `cut -f` or JSON indexing. Pure — no API call."""
    if not rows:
        return rows
    width = max(len(r) for r in rows)
    return [r + [""] * (width - len(r)) for r in rows]


def col_letter(n: int) -> str:
    """1-based column number -> spreadsheet letters: 1->A, 27->AA."""
    s = ""
    while n > 0:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def col_num(letters: str) -> int:
    """Inverse of col_letter: 'A'->1, 'AA'->27."""
    n = 0
    for ch in letters.upper():
        n = n * 26 + (ord(ch) - 64)
    return n


_ANCHOR_RE = re.compile(r"^(?:(?P<tab>.+)!)?(?P<col>[A-Za-z]+)(?P<row>[0-9]+)$")
_A1_PART_RE = re.compile(r"^\$?(?P<col>[A-Za-z]+)?\$?(?P<row>[0-9]+)?$")
_RANGE_START_RE = re.compile(r"^(?:(?P<tab>.+)!)?(?P<col>[A-Za-z]+)(?P<row>[0-9]+)")


def a1_to_grid(range_name: str, sheet_gid: int) -> dict:
    """A1 range -> API GridRange dict (for batchUpdate requests). Handles
    'Tab!A3:T10', unbounded 'Tab!A3:T', whole columns 'B:D', single cells.
    The tab part is ignored (you supply the numeric gid). Pure — no API call;
    use grid_range() to resolve the gid by tab title."""
    rng = range_name.rsplit("!", 1)[-1].strip()
    parts = rng.split(":")
    if len(parts) > 2:
        raise ValueError(f"not an A1 range: {range_name!r}")
    m1 = _A1_PART_RE.match(parts[0])
    m2 = _A1_PART_RE.match(parts[1]) if len(parts) == 2 else m1
    if not m1 or not m2 or not (m1.group("col") or m1.group("row")):
        raise ValueError(f"not an A1 range: {range_name!r}")
    out: dict = {"sheetId": sheet_gid}
    if m1.group("col"):
        out["startColumnIndex"] = col_num(m1.group("col")) - 1
    if m1.group("row"):
        out["startRowIndex"] = int(m1.group("row")) - 1
    if m2.group("col"):
        out["endColumnIndex"] = col_num(m2.group("col"))
    if m2.group("row"):
        out["endRowIndex"] = int(m2.group("row"))
    return out


def grid_range(spreadsheet_id: str, range_name: str) -> dict:
    """'Tab!A3:T10' -> GridRange with the tab's sheetId resolved by title.
    Raises SheetsNotFound if the tab doesn't exist."""
    tab = range_name.rsplit("!", 1)[0].strip("'") if "!" in range_name else None
    if tab is None:
        raise ValueError(f"range must include a tab: {range_name!r}")
    gid = tab_id(spreadsheet_id, tab)
    if gid is None:
        raise SheetsNotFound(f"no tab named {tab!r} in {spreadsheet_id}")
    return a1_to_grid(range_name, gid)


def range_from_anchor(anchor: str, n_rows: int, n_cols: int) -> str:
    """Expand a single top-left anchor cell + a shape into a full A1 range:
    ('Costs!A1', 3, 2) -> 'Costs!A1:B3'. The tab part (quoted or not) is kept
    verbatim. Raises if `anchor` isn't a single cell."""
    m = _ANCHOR_RE.match(anchor.strip())
    if not m:
        raise ValueError(
            f"anchor must be a single top-left cell like 'Tab!A1', got {anchor!r}"
        )
    c0 = col_num(m.group("col"))
    r0 = int(m.group("row"))
    start = f"{col_letter(c0)}{r0}"
    end = f"{col_letter(c0 + n_cols - 1)}{r0 + n_rows - 1}"
    tab = m.group("tab")
    return f"{tab}!{start}:{end}" if tab else f"{start}:{end}"


# --- read primitives ----------------------------------------------------


_DETAIL_FIELDS = (
    "properties.title,sheets(properties(sheetId,title,hidden,gridProperties),merges,basicFilter.range,"
    "charts.chartId,tables.tableId,protectedRanges.protectedRangeId,bandedRanges.bandedRangeId,"
    "conditionalFormats.ranges)"
)


def get_info(spreadsheet_id: str, *, details: bool = False) -> SheetInfo:
    """Fetch a sheet's title and tab names; `details` adds each tab's shape. One call either way."""
    fields = _DETAIL_FIELDS if details else "properties.title,sheets.properties.title"
    try:
        result = _svc().spreadsheets().get(spreadsheetId=spreadsheet_id, fields=fields).execute(num_retries=3)
    except HttpError as e:
        _handle(e, spreadsheet_id)
    sheets = result.get("sheets", [])
    info = SheetInfo(
        id=spreadsheet_id,
        title=result["properties"]["title"],
        tabs=[s["properties"]["title"] for s in sheets],
        details=[_tab_details(s) for s in sheets] if details else [],
    )
    remember_sheet(spreadsheet_id, info.title)  # learn this sheet's title -> id for name lookups
    return info


def _tab_details(sheet: dict) -> TabDetails:
    p = sheet["properties"]
    grid = p.get("gridProperties", {})

    def count(key: str) -> int:
        return len(sheet.get(key, []))

    return TabDetails(
        name=p["title"],
        gid=p.get("sheetId", 0),
        rows=grid.get("rowCount"),
        cols=grid.get("columnCount"),
        hidden=p.get("hidden", False),
        frozen_rows=grid.get("frozenRowCount", 0),
        frozen_cols=grid.get("frozenColumnCount", 0),
        merges=count("merges"),
        charts=count("charts"),
        tables=count("tables"),
        filters=int("basicFilter" in sheet),
        protected=count("protectedRanges"),
        banded=count("bandedRanges"),
        colour_rules=count("conditionalFormats"),
    )


def first_tab(spreadsheet_id: str) -> str:
    """The first tab's title (one metadata call) — the used range `get` reads when no range is
    given. Raises SheetsNotFound if the sheet somehow has no tabs."""
    tabs = get_info(spreadsheet_id).tabs
    if not tabs:
        raise SheetsNotFound(f"{spreadsheet_id} has no tabs")
    return tabs[0]


def get_range(
    spreadsheet_id: str,
    range_name: str,
    value_render: str = "FORMATTED_VALUE",
) -> list[list]:
    """Fetch a single A1 range. value_render: FORMATTED_VALUE | UNFORMATTED_VALUE | FORMULA."""
    try:
        result = (
            _svc()
            .spreadsheets()
            .values()
            .get(spreadsheetId=spreadsheet_id, range=range_name, valueRenderOption=value_render)
            .execute(num_retries=3)
        )
    except HttpError as e:
        _handle(e, f"{spreadsheet_id} {range_name}")
    return result.get("values", [])


def batch_get(
    spreadsheet_id: str,
    ranges: list[str],
    value_render: str = "FORMATTED_VALUE",
) -> list[list[list]]:
    """Fetch multiple ranges in one API call. Returns each range's rows in the same
    order as `ranges`. (Don't key results by range string — the API normalises those,
    so order-by-key is unreliable.)"""
    if not ranges:
        return []
    try:
        result = (
            _svc()
            .spreadsheets()
            .values()
            .batchGet(spreadsheetId=spreadsheet_id, ranges=ranges, valueRenderOption=value_render)
            .execute(num_retries=3)
        )
    except HttpError as e:
        _handle(e, f"{spreadsheet_id} {ranges}")
    return [vr.get("values", []) for vr in result.get("valueRanges", [])]


def get_ranges(
    spreadsheet_id: str,
    ranges: list[str],
    value_render: str = "FORMATTED_VALUE",
) -> dict[str, list[list]]:
    """Like batch_get but keyed by the API-normalised range string. Kept for the
    `ko gsheets` CLI; prefer batch_get when order matters."""
    try:
        result = (
            _svc()
            .spreadsheets()
            .values()
            .batchGet(spreadsheetId=spreadsheet_id, ranges=ranges, valueRenderOption=value_render)
            .execute(num_retries=3)
        )
    except HttpError as e:
        _handle(e, f"{spreadsheet_id} {ranges}")
    return {vr["range"]: vr.get("values", []) for vr in result.get("valueRanges", [])}


# --- search -------------------------------------------------------------


def scan_rows(rows: list[list], text: str) -> list[tuple[str, str]]:
    """Case-insensitive substring scan of a 2D block read from A1. Returns
    [(A1 ref, cell as str), ...]. Pure — no API call."""
    needle = text.lower()
    out: list[tuple[str, str]] = []
    for ri, row in enumerate(rows):
        for ci, cell in enumerate(row):
            s = "" if cell is None else str(cell)
            if needle in s.lower():
                out.append((f"{col_letter(ci + 1)}{ri + 1}", s))
    return out


def find_cells(
    spreadsheet_id: str,
    text: str,
    formula: bool = False,
    tabs: list[str] | None = None,
) -> list[tuple[str, str, str]]:
    """Search every cell of every tab (or just `tabs`) for `text`, case-insensitive
    substring. Returns [(tab, A1 ref, cell), ...] in sheet order. formula=True searches
    formulas. One batchGet for the whole sheet."""
    titles = get_info(spreadsheet_id).tabs
    if tabs:
        missing = [t for t in tabs if t not in titles]
        if missing:
            raise SheetsNotFound(f"No such tab(s): {missing}. Tabs: {titles}")
        titles = [t for t in titles if t in tabs]
    render = "FORMULA" if formula else "FORMATTED_VALUE"
    quoted = ["'" + t.replace("'", "''") + "'" for t in titles]
    blocks = batch_get(spreadsheet_id, quoted, value_render=render)
    return [
        (title, ref, cell)
        for title, rows in zip(titles, blocks)
        for ref, cell in scan_rows(rows, text)
    ]


# --- tab / sheet ops ----------------------------------------------------


def create_spreadsheet(title: str) -> str:
    """Create a brand-new spreadsheet in My Drive root and return its ID (`gdrive.create_in`
    makes one straight in a folder)."""
    try:
        result = (
            _svc(write=True)
            .spreadsheets()
            .create(body={"properties": {"title": title}}, fields="spreadsheetId")
            .execute(num_retries=3)
        )
    except HttpError as e:
        _handle(e, f"create spreadsheet '{title}'")
    return result["spreadsheetId"]


def add_tab(spreadsheet_id: str, title: str) -> int:
    """Create a new tab. Returns its sheetId. Errors if a tab with that title already
    exists — check `get_info(...).tabs` first."""
    try:
        result = (
            _svc(write=True)
            .spreadsheets()
            .batchUpdate(
                spreadsheetId=spreadsheet_id,
                body={"requests": [{"addSheet": {"properties": {"title": title}}}]},
            )
            .execute(num_retries=3)
        )
    except HttpError as e:
        _handle(e, f"{spreadsheet_id} addSheet '{title}'")
    return result["replies"][0]["addSheet"]["properties"]["sheetId"]


def tab_id(spreadsheet_id: str, title: str) -> int | None:
    """The sheetId (gid) of a tab by title, or None if there's no such tab."""
    try:
        meta = (
            _svc()
            .spreadsheets()
            .get(spreadsheetId=spreadsheet_id, fields="sheets.properties(sheetId,title)")
            .execute(num_retries=3)
        )
    except HttpError as e:
        _handle(e, spreadsheet_id)
    return next(
        (s["properties"]["sheetId"] for s in meta.get("sheets", []) if s["properties"]["title"] == title),
        None,
    )


def delete_tab(spreadsheet_id: str, title: str) -> bool:
    """Delete a tab by title. Returns True if it existed and was deleted."""
    sid = tab_id(spreadsheet_id, title)
    if sid is None:
        return False
    batch_update(spreadsheet_id, [{"deleteSheet": {"sheetId": sid}}])
    return True


def duplicate_tab(spreadsheet_id: str, title: str, new_title: str | None = None) -> int:
    """Duplicate a tab — formatting, formulas, validation and all — placing the copy right
    after the source. Returns the new tab's sheetId. new_title defaults to the API's
    'Copy of <title>'; a new_title that already exists is an error."""
    try:
        meta = (
            _svc()
            .spreadsheets()
            .get(spreadsheetId=spreadsheet_id, fields="sheets.properties(sheetId,title,index)")
            .execute(num_retries=3)
        )
    except HttpError as e:
        _handle(e, spreadsheet_id)
    props = next(
        (s["properties"] for s in meta.get("sheets", []) if s["properties"]["title"] == title),
        None,
    )
    if props is None:
        tabs = ", ".join(s["properties"]["title"] for s in meta.get("sheets", []))
        raise SheetsNotFound(f"no tab named {title!r} — tabs: {tabs}")
    req: dict = {"sourceSheetId": props["sheetId"], "insertSheetIndex": props["index"] + 1}
    if new_title:
        req["newSheetName"] = new_title
    result = batch_update(spreadsheet_id, [{"duplicateSheet": req}])
    return result["replies"][0]["duplicateSheet"]["properties"]["sheetId"]


def export_pdf(
    spreadsheet_id: str,
    tab: str | None = None,
    size: str = "A4",
    landscape: bool = False,
    gridlines: bool = False,
    fitw: bool = True,
) -> bytes:
    """Render one tab (or the whole spreadsheet when tab is None) as print-ready PDF bytes.

    Uses the sheet's own export endpoint (docs.google.com/…/export) with our OAuth token —
    the Sheets v4 API has no PDF export, and Drive's does the whole file with no layout
    control. Defaults: A4 portrait, fit-to-width, no gridlines (invoice-shaped)."""
    params: dict[str, str] = {
        "format": "pdf",
        "size": size,
        "portrait": str(not landscape).lower(),
        "fitw": str(fitw).lower(),
        "gridlines": str(gridlines).lower(),
        "sheetnames": "false",
        "printtitle": "false",
    }
    if tab is not None:
        sid = tab_id(spreadsheet_id, tab)
        if sid is None:
            raise SheetsNotFound(f"no tab named {tab!r} — check `get_info(...).tabs`")
        params["gid"] = str(sid)
    creds = get_credentials(readonly=True)
    if not creds.valid:
        from google.auth.transport.requests import Request as _AuthRequest

        creds.refresh(_AuthRequest())
    r = httpx.get(
        f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}/export",
        params=params,
        headers={"Authorization": f"Bearer {creds.token}"},
        follow_redirects=True,
        timeout=60,
    )
    if r.status_code != 200:
        raise SheetsError(f"PDF export failed: HTTP {r.status_code} — is the sheet accessible?")
    if not r.content.startswith(b"%PDF"):
        raise SheetsError("export returned non-PDF (auth redirect?) — try `ko google auth`")
    return r.content


def insert_dimension(
    spreadsheet_id: str,
    tab: str,
    dimension: str = "ROWS",
    start_index: int = 0,
    n: int = 1,
    inherit_from_before: bool | None = None,
) -> None:
    """Insert n blank rows/columns at zero-based start_index (SDK semantics: the new ones
    occupy [start_index, start_index+n) and everything after shifts). dimension is
    "ROWS" or "COLUMNS". inherit_from_before=None auto-picks: inherit formatting from the
    row/column before when there is one (the mid-table case — formulas and formatting
    stretch), blank at index 0 (the API rejects inheriting there)."""
    sid = tab_id(spreadsheet_id, tab)
    if sid is None:
        raise SheetsNotFound(f"no tab named {tab!r} — check `get_info(...).tabs`")
    if inherit_from_before is None:
        inherit_from_before = start_index > 0
    batch_update(
        spreadsheet_id,
        [
            {
                "insertDimension": {
                    "range": {
                        "sheetId": sid,
                        "dimension": dimension,
                        "startIndex": start_index,
                        "endIndex": start_index + n,
                    },
                    "inheritFromBefore": inherit_from_before,
                }
            }
        ],
    )


def find_replace(
    spreadsheet_id: str,
    find: str,
    replacement: str,
    tab: str | None = None,
    match_case: bool = False,
    include_formulas: bool = False,
) -> int:
    """Find & replace cell text. tab=None searches EVERY tab — scope to one tab when you
    can. Substring match within a cell (not whole-cell); values only unless
    include_formulas=True. Returns how many occurrences changed."""
    req: dict = {
        "find": find,
        "replacement": replacement,
        "matchCase": match_case,
        "includeFormulas": include_formulas,
    }
    if tab is None:
        req["allSheets"] = True
    else:
        sid = tab_id(spreadsheet_id, tab)
        if sid is None:
            raise SheetsNotFound(f"no tab named {tab!r} — check `get_info(...).tabs`")
        req["sheetId"] = sid
    result = batch_update(spreadsheet_id, [{"findReplace": req}])
    return result["replies"][0].get("findReplace", {}).get("occurrencesChanged", 0)


def clear_range(spreadsheet_id: str, range_name: str) -> str:
    """Clear the VALUES in a range — formatting, notes, and validation survive (like
    Apps Script's clearContents()). Returns the cleared range as reported by the API."""
    try:
        result = (
            _svc(write=True)
            .spreadsheets()
            .values()
            .clear(spreadsheetId=spreadsheet_id, range=range_name, body={})
            .execute(num_retries=3)
        )
    except HttpError as e:
        _handle(e, f"{spreadsheet_id} clear {range_name}")
    return result.get("clearedRange", "")


def batch_update(spreadsheet_id: str, requests: list[dict]) -> dict:
    """Apply a list of Sheets batchUpdate requests (formatting, freezing, charts, …).
    Returns the API reply."""
    try:
        return (
            _svc(write=True)
            .spreadsheets()
            .batchUpdate(spreadsheetId=spreadsheet_id, body={"requests": requests})
            .execute(num_retries=3)
        )
    except HttpError as e:
        _handle(e, f"{spreadsheet_id} batchUpdate")


# --- write primitives ---------------------------------------------------


def write_range(
    spreadsheet_id: str,
    range_name: str,
    values: list[list],
    raw: bool = True,
) -> int:
    """Write a 2D array to a range. Returns the number of cells updated. No overwrite
    guard — prefer write_values. raw=True writes literally (RAW); raw=False parses like
    a user typing (a leading '=' becomes a formula, '1/7/25' a date)."""
    try:
        result = (
            _svc(write=True)
            .spreadsheets()
            .values()
            .update(
                spreadsheetId=spreadsheet_id,
                range=range_name,
                valueInputOption="RAW" if raw else "USER_ENTERED",
                body={"values": values},
            )
            .execute(num_retries=3)
        )
    except HttpError as e:
        _handle(e, f"{spreadsheet_id} {range_name}")
    return result.get("updatedCells", 0)


def occupied_cells(range_name: str, existing: list[list]) -> list[str]:
    """List the non-empty cells in `existing` (rows read from `range_name`) as
    "Tab!B5: value" strings. Pure — no API call; used to build overwrite errors."""
    m = _RANGE_START_RE.match(range_name.strip())
    if not m:
        raise ValueError(f"can't parse range start from {range_name!r}")
    prefix = f"{m.group('tab')}!" if m.group("tab") else ""
    c0, r0 = col_num(m.group("col")), int(m.group("row"))
    return [
        f"{prefix}{col_letter(c0 + ci)}{r0 + ri}: {cell!r}"
        for ri, row in enumerate(existing)
        for ci, cell in enumerate(row)
        if cell not in (None, "")
    ]


def _guard_overwrite(spreadsheet_id: str, range_names: list[str]) -> None:
    """Raise SheetsOverwriteError listing the occupied cells (first 10) if any target
    range already has content. Reads with FORMULA render so a formula that currently
    *displays* blank still counts as occupied — and the error shows it."""
    existing = batch_get(spreadsheet_id, range_names, value_render="FORMULA")
    occupied = [
        line for rng, rows in zip(range_names, existing) for line in occupied_cells(rng, rows)
    ]
    if not occupied:
        return
    shown = "\n  ".join(occupied[:10])
    more = len(occupied) - 10
    raise SheetsOverwriteError(
        f"Refusing to overwrite — {len(occupied)} target cell(s) already have content:\n"
        f"  {shown}"
        + (f"\n  … and {more} more" if more > 0 else "")
        + "\nPass overwrite=True (CLI: --overwrite) to replace."
    )


def _shape_range(anchor: str, values: list[list]) -> str:
    """Anchor + 2D data -> the full A1 range it occupies. Validates the data."""
    if not values or not any(values):
        raise ValueError("values must be a non-empty 2D list")
    return range_from_anchor(anchor, len(values), max(len(r) for r in values))


def write_values(
    spreadsheet_id: str,
    anchor: str,
    values: list[list],
    raw: bool = True,
    overwrite: bool = False,
) -> int:
    """Write a 2D array starting at top-left `anchor` (e.g. 'Costs!A1') — the target
    range is computed from the data shape, no manual A1 math. Returns cells updated.

    overwrite=False (default) refuses to clobber: it reads the target first and raises
    SheetsOverwriteError listing the occupied cells. raw as in write_range."""
    range_name = _shape_range(anchor, values)
    if not overwrite:
        _guard_overwrite(spreadsheet_id, [range_name])
    return write_range(spreadsheet_id, range_name, values, raw=raw)


def write_ranges(
    spreadsheet_id: str,
    data: list[tuple[str, list[list]]],
    raw: bool = True,
    overwrite: bool = False,
) -> int:
    """Write many (anchor, 2D values) blocks in ONE values.batchUpdate call. Each anchor
    is a single top-left cell; the range comes from each block's shape. Same overwrite
    guard as write_values, checked across all targets in one batchGet. Returns total
    cells updated."""
    targets = [(_shape_range(anchor, values), values) for anchor, values in data]
    if not targets:
        raise ValueError("data must be a non-empty list of (anchor, values)")
    if not overwrite:
        _guard_overwrite(spreadsheet_id, [rng for rng, _ in targets])
    body = {
        "valueInputOption": "RAW" if raw else "USER_ENTERED",
        "data": [{"range": rng, "values": values} for rng, values in targets],
    }
    try:
        result = (
            _svc(write=True)
            .spreadsheets()
            .values()
            .batchUpdate(spreadsheetId=spreadsheet_id, body=body)
            .execute(num_retries=3)
        )
    except HttpError as e:
        _handle(e, f"{spreadsheet_id} batch write of {len(targets)} range(s)")
    return result.get("totalUpdatedCells", 0)


def write_column(
    spreadsheet_id: str,
    anchor: str,
    items: list,
    raw: bool = True,
    overwrite: bool = False,
) -> int:
    """Write a 1D list down a column from `anchor`. See write_values for the guard."""
    return write_values(spreadsheet_id, anchor, [[x] for x in items], raw=raw, overwrite=overwrite)


def write_row(
    spreadsheet_id: str,
    anchor: str,
    items: list,
    raw: bool = True,
    overwrite: bool = False,
) -> int:
    """Write a 1D list across a row from `anchor`. See write_values for the guard."""
    return write_values(spreadsheet_id, anchor, [list(items)], raw=raw, overwrite=overwrite)


def _cell(v):
    """Coerce a value to something the Sheets API accepts: None/NaN -> '', primitives
    pass through, everything else (dates, Decimals, …) -> str."""
    if v is None:
        return ""
    if isinstance(v, float) and math.isnan(v):  # json.dumps would emit invalid JSON
        return ""
    if isinstance(v, (str, int, float, bool)):
        return v
    return str(v)


def df_to_values(df, header: bool = True) -> list[list]:
    """polars OR pandas DataFrame -> 2D list (column names first unless header=False).
    Duck-typed so neither library is imported here — bring your own DataFrame."""
    cols = list(df.columns)
    if hasattr(df, "iter_rows"):  # polars
        rows = [list(r) for r in df.iter_rows()]
    elif hasattr(df, "itertuples"):  # pandas
        rows = [list(r) for r in df.itertuples(index=False, name=None)]
    else:
        raise TypeError("write_df expects a polars or pandas DataFrame")
    data = ([cols] if header else []) + rows
    return [[_cell(v) for v in row] for row in data]


def write_df(
    spreadsheet_id: str,
    anchor: str,
    df,
    header: bool = True,
    raw: bool = True,
    overwrite: bool = False,
) -> int:
    """Write a polars/pandas DataFrame to a sheet from `anchor` — header row of column
    names (unless header=False) then the data. Same shape inference + overwrite guard as
    write_values. For dates/formulas to parse, pass raw=False (USER_ENTERED)."""
    return write_values(
        spreadsheet_id, anchor, df_to_values(df, header=header), raw=raw, overwrite=overwrite
    )


# --- formatting ---------------------------------------------------------

DEFAULT_HEADER_BG = {"red": 0.89, "green": 0.93, "blue": 0.98}  # soft blue


def format_header(
    spreadsheet_id: str,
    range_name: str,
    bold: bool = True,
    bg: dict | None = DEFAULT_HEADER_BG,
    freeze: bool = False,
) -> None:
    """Mark a range as a header: bold + background fill, optionally freezing every row up
    to and including it. bg=None for no fill."""
    g = grid_range(spreadsheet_id, range_name)
    cell: dict = {"textFormat": {"bold": bold}}
    fields = ["textFormat.bold"]
    if bg is not None:
        cell["backgroundColor"] = bg
        fields.append("backgroundColor")
    requests: list[dict] = [
        {
            "repeatCell": {
                "range": g,
                "cell": {"userEnteredFormat": cell},
                "fields": f"userEnteredFormat({','.join(fields)})",
            }
        }
    ]
    if freeze:
        if "endRowIndex" not in g:
            raise ValueError(
                f"freeze needs a bounded header range (e.g. 'Tab!A3:T3'), got {range_name!r} — "
                "an open-ended range would freeze only row 1."
            )
        requests.append(
            {
                "updateSheetProperties": {
                    "properties": {
                        "sheetId": g["sheetId"],
                        "gridProperties": {"frozenRowCount": g["endRowIndex"]},
                    },
                    "fields": "gridProperties.frozenRowCount",
                }
            }
        )
    batch_update(spreadsheet_id, requests)


def add_chart(
    spreadsheet_id: str,
    anchor: str,
    title: str,
    domain: str,
    series: list[str],
    chart_type: str = "COLUMN",
    legend: str = "BOTTOM_LEGEND",
) -> int:
    """Add a basic chart. domain = A1 range of the x-axis labels, series = list of A1
    ranges (one per plotted series; include the header cell so the legend gets names),
    anchor = top-left cell the chart floats over. chart_type: COLUMN | BAR | LINE | AREA |
    SCATTER | STEPPED_AREA. Returns the chartId."""
    anchor_g = grid_range(spreadsheet_id, anchor)
    spec = {
        "title": title,
        "basicChart": {
            "chartType": chart_type,
            "legendPosition": legend,
            "headerCount": 1,
            "domains": [
                {"domain": {"sourceRange": {"sources": [grid_range(spreadsheet_id, domain)]}}}
            ],
            "series": [
                {
                    "series": {"sourceRange": {"sources": [grid_range(spreadsheet_id, s)]}},
                    "targetAxis": "LEFT_AXIS",
                }
                for s in series
            ],
        },
    }
    result = batch_update(
        spreadsheet_id,
        [
            {
                "addChart": {
                    "chart": {
                        "spec": spec,
                        "position": {
                            "overlayPosition": {
                                "anchorCell": {
                                    "sheetId": anchor_g["sheetId"],
                                    "rowIndex": anchor_g.get("startRowIndex", 0),
                                    "columnIndex": anchor_g.get("startColumnIndex", 0),
                                }
                            }
                        },
                    }
                }
            }
        ],
    )
    return result["replies"][0]["addChart"]["chart"]["chartId"]


def set_conditional_rules(spreadsheet_id: str, tab: str, rules: list[dict]) -> None:
    """REPLACE all conditional-format rules on `tab` with `rules` — idempotent by design
    (addConditionalFormatRule alone appends duplicates on every re-run). Each rule:
    {'range': 'Tab!D17:D25', 'booleanRule': {...}} or {'range': ..., 'gradientRule': {...}}."""
    gid = tab_id(spreadsheet_id, tab)
    if gid is None:
        raise SheetsNotFound(f"no tab named {tab!r} in {spreadsheet_id}")
    try:
        meta = (
            _svc()
            .spreadsheets()
            .get(spreadsheetId=spreadsheet_id, fields="sheets(properties.sheetId,conditionalFormats)")
            .execute(num_retries=3)
        )
    except HttpError as e:
        _handle(e, spreadsheet_id)
    existing = next(
        (len(s.get("conditionalFormats", [])) for s in meta["sheets"] if s["properties"]["sheetId"] == gid),
        0,
    )
    requests: list[dict] = [
        {"deleteConditionalFormatRule": {"sheetId": gid, "index": 0}} for _ in range(existing)
    ]
    for i, rule in enumerate(rules):
        body = {k: v for k, v in rule.items() if k != "range"}
        body["ranges"] = [grid_range(spreadsheet_id, rule["range"])]
        requests.append({"addConditionalFormatRule": {"rule": body, "index": i}})
    if requests:
        batch_update(spreadsheet_id, requests)


# --- house style and raw requests ----------------------------------------------------------

STYLE_MIN_PX, STYLE_MAX_PX = 60, 320  # auto widths: a column fits its longest line, within these


def _tab_ids(spreadsheet_id: str) -> dict[str, int]:
    try:
        meta = _svc().spreadsheets().get(spreadsheetId=spreadsheet_id, fields="sheets.properties(sheetId,title)").execute(num_retries=3)
    except HttpError as e:
        _handle(e, spreadsheet_id)
    return {s["properties"]["title"]: s["properties"]["sheetId"] for s in meta.get("sheets", [])}


def style_requests(gid: int, rows: list[list], *, header: int = 1, widths: list[int] | None = None,
                   dropdowns: dict[str, list[str]] | None = None) -> tuple[list[dict], list[int]]:
    """The house style as batchUpdate requests: row `header` bold, filled, wrapped and
    centred vertically; rows 1..header frozen; everything below wrapped and top-aligned;
    column widths from `widths` (pixels), else fitted to each column's longest line."""
    if header < 1:
        raise ValueError("--header is the header's row number, 1 or more")
    n_cols = max((len(r) for r in rows), default=0)
    if widths and len(widths) > n_cols:
        n_cols = len(widths)
    auto = []
    for c in range(n_cols):
        longest = max((len(line) for r in rows if c < len(r) for line in str(r[c]).splitlines() or [""]), default=0)
        auto.append(min(max(longest * 7 + 16, STYLE_MIN_PX), STYLE_MAX_PX))
    px = [w for w in (widths or [])] + auto[len(widths or []):]
    reqs: list[dict] = [
        {"repeatCell": {
            "range": {"sheetId": gid, "startRowIndex": header - 1, "endRowIndex": header},
            "cell": {"userEnteredFormat": {"textFormat": {"bold": True}, "backgroundColor": DEFAULT_HEADER_BG,
                                           "wrapStrategy": "WRAP", "verticalAlignment": "MIDDLE"}},
            "fields": "userEnteredFormat(textFormat.bold,backgroundColor,wrapStrategy,verticalAlignment)",
        }},
        {"repeatCell": {
            "range": {"sheetId": gid, "startRowIndex": header},
            "cell": {"userEnteredFormat": {"wrapStrategy": "WRAP", "verticalAlignment": "TOP"}},
            "fields": "userEnteredFormat(wrapStrategy,verticalAlignment)",
        }},
        {"updateSheetProperties": {
            "properties": {"sheetId": gid, "gridProperties": {"frozenRowCount": header}},
            "fields": "gridProperties.frozenRowCount",
        }},
    ]
    reqs += [
        {"updateDimensionProperties": {
            "range": {"sheetId": gid, "dimension": "COLUMNS", "startIndex": c, "endIndex": c + 1},
            "properties": {"pixelSize": w}, "fields": "pixelSize",
        }}
        for c, w in enumerate(px)
    ]
    for col, values in (dropdowns or {}).items():
        c = col_num(col) - 1
        reqs.append({"setDataValidation": {
            "range": {"sheetId": gid, "startRowIndex": header, "startColumnIndex": c, "endColumnIndex": c + 1},
            "rule": {"condition": {"type": "ONE_OF_LIST", "values": [{"userEnteredValue": v} for v in values]},
                     "showCustomUi": True, "strict": True},
        }})
    return reqs, px


def style(spreadsheet_id: str, tab: str, *, header: int = 1, widths: list[int] | None = None,
          dropdowns: dict[str, list[str]] | None = None) -> list[int]:
    """Apply the house style to a tab (see `style_requests`); returns the column widths set."""
    tabs = _tab_ids(spreadsheet_id)
    if (gid := tabs.get(tab)) is None:
        raise ValueError(f"no tab named {tab!r} (tabs: {', '.join(tabs)})")
    rows = get_range(spreadsheet_id, quote_tab(tab))
    reqs, px = style_requests(gid, rows, header=header, widths=widths, dropdowns=dropdowns)
    batch_update(spreadsheet_id, reqs)
    return px


def resolve_tabs(requests: list[dict], tabs: dict[str, int]) -> list[dict]:
    """Swap every `"sheetId": "<tab name>"` for the tab's numeric id, so raw requests can
    name tabs. An unknown name is an error, never a guess."""
    def walk(x):
        if isinstance(x, dict):
            out = {}
            for k, v in x.items():
                if k == "sheetId" and isinstance(v, str):
                    if v not in tabs:
                        raise ValueError(f"no tab named {v!r} (tabs: {', '.join(tabs)})")
                    v = tabs[v]
                out[k] = walk(v)
            return out
        if isinstance(x, list):
            return [walk(v) for v in x]
        return x

    return walk(requests)


def raw_batch(spreadsheet_id: str, requests: list[dict], *, yes: bool = False) -> dict:
    """Send Sheets batchUpdate requests as given, tab names allowed for sheetId. A request that
    deletes (deleteSheet, deleteRange, …) needs yes=True."""
    if not isinstance(requests, list) or not all(isinstance(r, dict) and len(r) == 1 for r in requests):
        raise ValueError('requests must be a JSON list of one-key objects, e.g. [{"repeatCell": {...}}]')
    deletes = sorted({k for r in requests for k in r if k.startswith("delete")})
    if deletes and not yes:
        raise PermissionError(f"these requests delete ({', '.join(deletes)}); pass --yes to send them")
    if any('"sheetId": "' in json.dumps(r) for r in requests):  # a tab named, not numbered
        requests = resolve_tabs(requests, _tab_ids(spreadsheet_id))
    return batch_update(spreadsheet_id, requests)


# --- changes: who edited what, from Drive's revision history ---------------------------------

@dataclass
class CellChange:
    tab: str
    cell: str  # A1, e.g. "B2"
    old: str
    new: str


@dataclass
class Edit:
    at: str  # ISO time of the revision
    who: str
    changes: list[CellChange]
    compared: bool = True  # False when the export cap left this save's cells unchecked


MAX_EXPORTS = 60  # revision × tab CSV exports per run; each is one call to a rate-limited endpoint


def _export_csv(session, sid: str, rev: str, gid: int) -> list[list[str]] | None:
    """One tab of one revision as rows; None when Google won't export it (400/404: the tab
    didn't exist yet, or that revision can't be exported). Google answers 429 to quick
    repeats: back off and retry."""
    import csv
    import io
    import time

    import requests

    url = f"https://docs.google.com/spreadsheets/export?id={sid}&revision={rev}&exportFormat=csv&gid={gid}"
    for wait in (0, 2, 5, 10, 20):
        time.sleep(wait)
        try:
            resp = session.get(url, timeout=30)
            if resp.status_code == 429:
                continue
            if resp.status_code in (400, 404):
                return None
            resp.raise_for_status()
        except requests.RequestException as e:
            raise SheetsError(f"couldn't export revision {rev} of {sid}: {e}") from e
        return list(csv.reader(io.StringIO(resp.content.decode("utf-8"))))
    raise SheetsError("Google kept refusing revision exports (429); try again in a minute or narrow --since")


def _cells(tab: str, row: int, a: list[str], b: list[str]) -> list[CellChange]:
    out = []
    for c in range(max(len(a), len(b))):
        x = a[c] if c < len(a) else ""
        y = b[c] if c < len(b) else ""
        if x != y:
            out.append(CellChange(tab, f"{col_letter(c + 1)}{row}", x, y))
    return out


def diff_rows(tab: str, old: list[list[str]], new: list[list[str]]) -> list[CellChange]:
    """Changes between two snapshots of a tab. Rows are matched first (difflib), so an inserted
    or deleted row shows as one "row N" change, not every cell below it; matched rows that
    differ show cell by cell. Row numbers are the new snapshot's (the old one's for a removal)."""
    import difflib

    def key(r: list[str]) -> tuple:
        while r and r[-1] == "":
            r = r[:-1]
        return tuple(r)

    out: list[CellChange] = []
    sm = difflib.SequenceMatcher(None, [key(r) for r in old], [key(r) for r in new], autojunk=False)
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            continue
        pairs = min(i2 - i1, j2 - j1) if op == "replace" else 0
        for k in range(pairs):  # same-position edits: cell by cell
            out += _cells(tab, j1 + k + 1, old[i1 + k], new[j1 + k])
        for i in range(i1 + pairs, i2):
            if any(old[i]):
                out.append(CellChange(tab, f"row {i + 1}", " | ".join(key(old[i])), "(removed)"))
        for j in range(j1 + pairs, j2):
            if any(new[j]):
                out.append(CellChange(tab, f"row {j + 1}", "(added)", " | ".join(key(new[j]))))
    return out


def changes(spreadsheet_id: str, *, since: datetime, n: int = 10, tab: str | None = None) -> tuple[list[Edit], list[str]]:
    """Edits since `since`, newest first, at most `n`: who saved each Drive revision and which
    cells it changed against the revision before. Drive merges quick edits into one revision,
    so an edit is a save, not a keystroke. Only today's tabs are compared (a deleted tab's
    history is gone), by value, row by row. Returns (edits, notes)."""
    from google.auth.transport.requests import AuthorizedSession

    from ko.google_auth import get_credentials, service

    drive = service("drive", True)
    revs, token = [], None
    while True:
        try:
            page = drive.revisions().list(
                fileId=spreadsheet_id, pageSize=200, pageToken=token,
                fields="nextPageToken, revisions(id, modifiedTime, lastModifyingUser(displayName, emailAddress))",
            ).execute(num_retries=3)
        except HttpError as e:
            _handle(e, f"{spreadsheet_id} revisions")
        revs += page.get("revisions", [])
        if not (token := page.get("nextPageToken")):
            break
    notes = []
    recent = [i for i, r in enumerate(revs) if datetime.fromisoformat(r["modifiedTime"]) >= since]
    if len(recent) > n:
        notes.append(f"{len(recent)} saves since then; showing the newest {n} (-n for more)")
        recent = recent[-n:]
    tabs = _tab_ids(spreadsheet_id)
    if tab is not None:
        if tab not in tabs:
            raise ValueError(f"no tab named {tab!r} (tabs: {', '.join(tabs)})")
        tabs = {tab: tabs[tab]}
    if len(recent) * len(tabs) + len(tabs) > MAX_EXPORTS:
        keep = max(1, MAX_EXPORTS // max(len(tabs), 1) - 1)
        notes.append(f"{len(tabs)} tabs × {len(recent)} saves is too many exports; cell changes for the newest {keep} only (--tab narrows it)")
    else:
        keep = len(recent)
    session = AuthorizedSession(get_credentials(True))
    snap: dict[tuple[str, int], list[list[str]]] = {}

    def rows(rev: str, gid: int) -> list[list[str]] | None:
        if (rev, gid) not in snap:
            snap[rev, gid] = _export_csv(session, spreadsheet_id, rev, gid)
        return snap[rev, gid]

    edits = []
    for k, i in enumerate(reversed(recent)):
        r = revs[i]
        who = (r.get("lastModifyingUser") or {})
        edit = Edit(r["modifiedTime"], who.get("displayName") or who.get("emailAddress") or "someone", [])
        if k < keep:
            prev = revs[i - 1]["id"] if i > 0 else None
            for title, gid in tabs.items():
                new = rows(r["id"], gid)
                old = rows(prev, gid) if prev else []
                if new is None or old is None:  # never diff against a missing copy: it'd blame someone for every row
                    notes.append(f"{title} at {r['modifiedTime'][:16]}: no earlier copy to compare (a new tab, or Google wouldn't export it)")
                    edit.compared = False
                    continue
                edit.changes += diff_rows(title, old, new)
        else:
            edit.compared = False
        edits.append(edit)
    return edits, notes


# --- comments (Sheets API, GA 2026-09) -------------------------------------------------------

@dataclass
class Comment:
    id: str
    tab: str
    cell: str  # "B4", or "B4:C6"; "" when the anchor is gone
    status: str  # OPEN / RESOLVED
    author: str
    at: str
    text: str
    assignee: str
    replies: list[dict]  # {author, at, text}
    quote: str = ""  # the cell text when the comment was made


def _a1(g: dict) -> str:
    r0, c0 = g.get("startRowIndex", 0), g.get("startColumnIndex", 0)
    r1, c1 = g.get("endRowIndex", r0 + 1), g.get("endColumnIndex", c0 + 1)
    first = f"{col_letter(c0 + 1)}{r0 + 1}"
    return first if (r1 - r0, c1 - c0) == (1, 1) else f"{first}:{col_letter(c1)}{r1}"


def _post(p: dict) -> dict:
    a = p.get("author") or {}
    return {"author": a.get("displayName") or ("me" if a.get("me") else "anonymous"),
            "at": p.get("createTime", ""), "text": p.get("content", "")}


def comments(spreadsheet_id: str, *, resolved: bool = False) -> list[Comment]:
    """Comment threads with their tab and cell, oldest first; open ones only unless `resolved`."""
    try:
        meta = _svc().spreadsheets().get(
            spreadsheetId=spreadsheet_id, commentsViewMode="COMMENTS_VIEW_MODE_INCLUDED",
            fields="comments,sheets(properties(sheetId,title),commentAnchors)",
        ).execute(num_retries=3)
    except HttpError as e:
        _handle(e, f"{spreadsheet_id} comments")
    anchors = {
        a["anchorId"]: (sh["properties"]["title"], _a1(a.get("range") or {}))
        for sh in meta.get("sheets", []) for a in sh.get("commentAnchors", [])
    }
    out = []
    for t in meta.get("comments", []):
        if t.get("status") == "RESOLVED" and not resolved:
            continue
        head = t.get("headPost") or {}
        tab, cell = anchors.get(t.get("anchorId"), ("", ""))
        out.append(Comment(
            id=t["commentId"], tab=tab, cell=cell, status=t.get("status", "OPEN"), **_post(head),
            assignee=head.get("assigneeEmail", ""),
            replies=[_post(r) for r in t.get("replies", []) if not r.get("deleted")],
            quote=t.get("plainTextQuote", ""),
        ))
    return sorted(out, key=lambda c: c.at)


def add_comment(spreadsheet_id: str, ref: str, text: str, *, assign: str | None = None) -> str:
    """Comment on one cell (`Tab!B4`, or `B4` on the first tab); `assign` an email to flag it
    for someone (Google notifies them). Returns the comment id."""
    tab, _, cell = ref.rpartition("!")
    tab = tab.strip("'") or first_tab(spreadsheet_id)
    tabs = _tab_ids(spreadsheet_id)
    if tab not in tabs:
        raise ValueError(f"no tab named {tab!r} (tabs: {', '.join(tabs)})")
    m = re.fullmatch(r"([A-Za-z]{1,3})(\d+)", cell.strip())
    if not m:
        raise ValueError(f"comment on one cell, e.g. 'Sheet1!B4' — got {ref!r}")
    req: dict = {"content": text, "coordinate": {"sheetId": tabs[tab], "rowIndex": int(m[2]) - 1, "columnIndex": col_num(m[1]) - 1}}
    if assign:
        req["assigneeEmailAddress"] = assign
    reply = batch_update(spreadsheet_id, [{"insertComment": req}])
    got = (reply.get("replies") or [{}])[0].get("insertComment") or {}
    return (got.get("commentThread") or got).get("commentId", "")


def reply_comment(spreadsheet_id: str, comment_id: str, text: str, *, assign: str | None = None, resolve: bool = False) -> None:
    """Reply to a comment thread; `resolve` closes it with the reply."""
    post: dict = {"content": text}
    if assign:
        post["assigneeEmail"] = assign
    if resolve:
        post["commentAction"] = "RESOLVE"
    batch_update(spreadsheet_id, [{"addCommentReply": {"commentId": comment_id, "post": post}}])
