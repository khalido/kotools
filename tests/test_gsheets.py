"""Smoke tests for ko.gsheets. Live tests skip unless a cached OAuth token exists."""

from __future__ import annotations

from datetime import UTC

import pytest

from ko import google_auth, gsheets


def test_error_types_exist():
    # these are imported/referenced by callers; verify the public surface
    assert issubclass(gsheets.SheetsNotFound, gsheets.SheetsError)
    assert issubclass(gsheets.SheetsPermissionDenied, gsheets.SheetsError)
    assert issubclass(gsheets.SheetsOverwriteError, gsheets.SheetsError)


# --- request builders (network monkeypatched away) -----------------------


class _FakeService:
    """Just enough of the googleapiclient chain for a metadata get()."""

    def __init__(self, meta: dict):
        self._meta = meta

    def spreadsheets(self):
        return self

    def get(self, **kwargs):
        return self

    def execute(self, num_retries=0):
        return self._meta


_META = {
    "sheets": [
        {"properties": {"sheetId": 11, "title": "Summary", "index": 0}},
        {"properties": {"sheetId": 22, "title": "kodev-007", "index": 1}},
    ]
}


def test_duplicate_tab_builds_request(monkeypatch):
    sent = {}

    def fake_batch_update(sid, requests):
        sent["requests"] = requests
        return {"replies": [{"duplicateSheet": {"properties": {"sheetId": 33}}}]}

    monkeypatch.setattr(gsheets, "_svc", lambda write=False: _FakeService(_META))
    monkeypatch.setattr(gsheets, "batch_update", fake_batch_update)

    gid = gsheets.duplicate_tab("sheet1", "kodev-007", "kodev-008")
    assert gid == 33
    req = sent["requests"][0]["duplicateSheet"]
    assert req["sourceSheetId"] == 22
    assert req["insertSheetIndex"] == 2  # right after the source
    assert req["newSheetName"] == "kodev-008"

    gsheets.duplicate_tab("sheet1", "Summary")  # no name -> API's "Copy of" default
    assert "newSheetName" not in sent["requests"][0]["duplicateSheet"]


def test_duplicate_tab_missing_tab_lists_tabs(monkeypatch):
    monkeypatch.setattr(gsheets, "_svc", lambda write=False: _FakeService(_META))
    with pytest.raises(gsheets.SheetsNotFound, match="kodev-007"):
        gsheets.duplicate_tab("sheet1", "nope")


def test_export_pdf_builds_request(monkeypatch):
    sent = {}

    class _FakeCreds:
        valid = True
        token = "tok"

    class _FakeResp:
        status_code = 200
        content = b"%PDF-1.4 fake"

    def fake_get(url, params=None, headers=None, **kw):
        sent.update(url=url, params=params, headers=headers)
        return _FakeResp()

    monkeypatch.setattr(gsheets, "get_credentials", lambda readonly=True: _FakeCreds())
    monkeypatch.setattr(gsheets.httpx, "get", fake_get)
    monkeypatch.setattr(gsheets, "tab_id", lambda sid, title: 22 if title == "kodev-007" else None)

    pdf = gsheets.export_pdf("sheet1", "kodev-007")
    assert pdf.startswith(b"%PDF")
    assert sent["url"].endswith("/sheet1/export")
    assert sent["headers"]["Authorization"] == "Bearer tok"
    p = sent["params"]
    assert p["gid"] == "22" and p["size"] == "A4" and p["portrait"] == "true"
    assert p["fitw"] == "true" and p["gridlines"] == "false"

    gsheets.export_pdf("sheet1", landscape=True)  # whole spreadsheet, landscape
    assert "gid" not in sent["params"] and sent["params"]["portrait"] == "false"

    with pytest.raises(gsheets.SheetsNotFound):
        gsheets.export_pdf("sheet1", "nope")

    _FakeResp.content = b"<html>login</html>"  # auth redirect page, not a PDF
    with pytest.raises(gsheets.SheetsError, match="non-PDF"):
        gsheets.export_pdf("sheet1", "kodev-007")


def test_insert_dimension_builds_request(monkeypatch):
    sent = {}

    def fake_batch_update(sid, requests):
        sent["requests"] = requests
        return {"replies": [{}]}

    monkeypatch.setattr(gsheets, "batch_update", fake_batch_update)
    monkeypatch.setattr(gsheets, "tab_id", lambda sid, title: 22 if title == "kodev-007" else None)

    # mid-table: inherit from the row above by default
    gsheets.insert_dimension("sheet1", "kodev-007", start_index=4, n=3)
    req = sent["requests"][0]["insertDimension"]
    assert req["range"] == {"sheetId": 22, "dimension": "ROWS", "startIndex": 4, "endIndex": 7}
    assert req["inheritFromBefore"] is True

    # index 0: nothing before to inherit from (the API rejects it) -> auto False
    gsheets.insert_dimension("sheet1", "kodev-007", dimension="COLUMNS", start_index=0)
    req = sent["requests"][0]["insertDimension"]
    assert req["range"]["dimension"] == "COLUMNS" and req["range"]["endIndex"] == 1
    assert req["inheritFromBefore"] is False

    with pytest.raises(gsheets.SheetsNotFound):
        gsheets.insert_dimension("sheet1", "nope")


def test_find_replace_builds_request(monkeypatch):
    sent = {}

    def fake_batch_update(sid, requests):
        sent["requests"] = requests
        return {"replies": [{"findReplace": {"occurrencesChanged": 4}}]}

    monkeypatch.setattr(gsheets, "batch_update", fake_batch_update)
    monkeypatch.setattr(gsheets, "tab_id", lambda sid, title: 22 if title == "kodev-008" else None)

    n = gsheets.find_replace("sheet1", "007", "008", tab="kodev-008")
    assert n == 4
    req = sent["requests"][0]["findReplace"]
    assert req["sheetId"] == 22 and "allSheets" not in req
    assert req["matchCase"] is False and req["includeFormulas"] is False

    gsheets.find_replace("sheet1", "007", "008")  # no tab -> whole spreadsheet
    assert sent["requests"][0]["findReplace"]["allSheets"] is True

    with pytest.raises(gsheets.SheetsNotFound):
        gsheets.find_replace("sheet1", "007", "008", tab="nope")


# --- pure helpers (no network) ------------------------------------------


def test_col_letter_num_roundtrip():
    assert gsheets.col_letter(1) == "A"
    assert gsheets.col_letter(26) == "Z"
    assert gsheets.col_letter(27) == "AA"
    assert gsheets.col_letter(703) == "AAA"
    for n in (1, 26, 27, 52, 703, 1000):
        assert gsheets.col_num(gsheets.col_letter(n)) == n


def test_sheet_id_accepts_url_or_bare():
    url = "https://docs.google.com/spreadsheets/d/1AbC_def-123/edit#gid=0"
    assert gsheets.sheet_id(url) == "1AbC_def-123"
    assert gsheets.sheet_id("  1AbC_def-123  ") == "1AbC_def-123"


def test_a1_to_grid():
    assert gsheets.a1_to_grid("Tab!A1:B3", 5) == {
        "sheetId": 5,
        "startColumnIndex": 0,
        "startRowIndex": 0,
        "endColumnIndex": 2,
        "endRowIndex": 3,
    }
    g = gsheets.a1_to_grid("Tab!A3:T", 0)  # unbounded end row
    assert g["startRowIndex"] == 2 and "endRowIndex" not in g
    assert gsheets.a1_to_grid("B:D", 1) == {  # whole columns
        "sheetId": 1,
        "startColumnIndex": 1,
        "endColumnIndex": 4,
    }


def test_a1_to_grid_rejects_garbage():
    with pytest.raises(ValueError):
        gsheets.a1_to_grid("not a range", 0)


def test_range_from_anchor():
    assert gsheets.range_from_anchor("Costs!A1", 3, 2) == "Costs!A1:B3"
    assert gsheets.range_from_anchor("B2", 1, 1) == "B2:B2"
    with pytest.raises(ValueError):
        gsheets.range_from_anchor("A1:B2", 1, 1)  # not a single cell


def test_occupied_cells():
    rows = [["x", ""], ["", "y"]]
    assert gsheets.occupied_cells("Sheet1!B5", rows) == ["Sheet1!B5: 'x'", "Sheet1!C6: 'y'"]


def test_scan_rows():
    rows = [["Hello", "World"], ["foo", "WORLDLY"]]
    assert gsheets.scan_rows(rows, "world") == [("B1", "World"), ("B2", "WORLDLY")]


def test_shape_range_and_cell():
    assert gsheets._shape_range("A1", [[1, 2], [3, 4]]) == "A1:B2"
    with pytest.raises(ValueError):
        gsheets._shape_range("A1", [])
    assert gsheets._cell(None) == ""
    assert gsheets._cell(float("nan")) == ""
    assert gsheets._cell(3) == 3


def test_df_to_values_duck_types_polars_and_pandas():
    class FakePolars:
        columns = ["a", "b"]

        def iter_rows(self):
            return iter([(1, 2), (3, 4)])

    class FakePandas:
        columns = ["a", "b"]

        def itertuples(self, index=False, name=None):
            return iter([(1, 2), (3, 4)])

    expected = [["a", "b"], [1, 2], [3, 4]]
    assert gsheets.df_to_values(FakePolars()) == expected
    assert gsheets.df_to_values(FakePandas()) == expected
    assert gsheets.df_to_values(FakePolars(), header=False) == [[1, 2], [3, 4]]


def test_df_to_values_rejects_unknown():
    class NoRows:
        columns = ["a"]

    with pytest.raises(TypeError):
        gsheets.df_to_values(NoRows())


def test_cli_parse_cells_and_norm_block():
    from ko.cli import _norm_block, _parse_cells

    assert _parse_cells("hello") == [["hello"]]
    assert _parse_cells("=SUM(A1:A2)") == [["=SUM(A1:A2)"]]  # formula stays a scalar cell
    assert _parse_cells("a\tb\nc\td") == [["a", "b"], ["c", "d"]]
    assert _parse_cells("a\tb\n") == [["a", "b"]]  # trailing newline dropped
    assert _parse_cells("[[1, 2], [3, 4]]") == [[1, 2], [3, 4]]
    assert _parse_cells('["x", "y"]') == [["x", "y"]]  # 1D -> a single row
    assert _parse_cells("[BLOCKED] waiting on client") == [["[BLOCKED] waiting on client"]]
    assert _parse_cells("\tsecond\n") == [["", "second"]]  # leading blank col must not shift left
    assert _parse_cells("") == [[""]]  # empty input must not crash
    assert _norm_block("n") == [["n"]]
    assert _norm_block([1, 2]) == [[1, 2]]  # row
    assert _norm_block([[1], [2]]) == [[1], [2]]  # 2D as-is


def test_cli_gsheets_trailing_account_and_stdin_dash(monkeypatch):
    import os

    from typer.testing import CliRunner

    from ko import cli_google, google_auth
    from ko.cli import app

    assert google_auth.id_from_url("https://drive.google.com/file/d/ABC_123/view", "document") == "ABC_123"
    seen: list[tuple] = []

    def fake_write(sid, anchor, values, **kw):
        seen.append((os.environ.get("KO_GOOGLE_ACCOUNT"), sid, anchor, values))
        return 1

    monkeypatch.setattr(cli_google.gsheets_mod, "resolve_sheet", lambda s: s)
    monkeypatch.setattr(cli_google.gsheets_mod, "write_values", fake_write)
    monkeypatch.delenv("KO_GOOGLE_ACCOUNT", raising=False)
    r = CliRunner().invoke(app, ["gsheets", "set", "s1", "Tab!A2", "-", "-a", "sfl"], input="[BLOCKED] client\n")
    assert r.exit_code == 0, r.output
    assert seen == [("sfl", "s1", "Tab!A2", [["[BLOCKED] client"]])]


def test_quote_tab():
    assert gsheets.quote_tab("Cars") == "Cars"  # safe bareword, untouched
    assert gsheets.quote_tab("Sheet_1") == "Sheet_1"
    assert gsheets.quote_tab("New biz props") == "'New biz props'"  # space -> quoted
    assert gsheets.quote_tab("A!B") == "'A!B'"  # A1-special char -> quoted
    assert gsheets.quote_tab("Bob's tab") == "'Bob''s tab'"  # embedded ' doubled


def test_pad_rectangular():
    # ragged rows (API truncates at last non-empty cell) -> a true rectangle
    ragged = [["a", "b", "c"], ["d"], ["e", "f"]]
    assert gsheets.pad_rectangular(ragged) == [["a", "b", "c"], ["d", "", ""], ["e", "f", ""]]
    assert gsheets.pad_rectangular([]) == []  # empty is fine
    assert gsheets.pad_rectangular([[1, 2], [3, 4]]) == [[1, 2], [3, 4]]  # already square


def test_first_tab(monkeypatch):
    monkeypatch.setattr(gsheets, "get_info", lambda sid: gsheets.SheetInfo(sid, "T", ["Cars", "Vans"]))
    assert gsheets.first_tab("sheet1") == "Cars"
    monkeypatch.setattr(gsheets, "get_info", lambda sid: gsheets.SheetInfo(sid, "T", []))
    with pytest.raises(gsheets.SheetsNotFound):
        gsheets.first_tab("sheet1")


# --- learned aliases ----------------------------------------------------


def test_alias_key_matches_tt_normalisation():
    assert gsheets.alias_key("Cars ") == "cars"
    assert gsheets.alias_key("  🚗 Cars") == "cars"  # leading non-word chars stripped
    assert gsheets.alias_key("New Biz") == "new biz"


def test_looks_like_id():
    assert gsheets.looks_like_id("1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs74OgvE2upms")  # real-length id
    assert not gsheets.looks_like_id("Cars")  # a name
    assert not gsheets.looks_like_id("1AbC_def-123")  # too short to be a real sheet id
    assert not gsheets.looks_like_id("https://docs.google.com/spreadsheets/d/x/edit")


def test_alias_cache_roundtrip_and_remember(monkeypatch, tmp_path):
    monkeypatch.setenv("KO_STATE_DIR", str(tmp_path))
    assert gsheets.load_aliases() == {}  # nothing yet
    gsheets.remember_sheet("ID_CARS", "Cars")
    gsheets.remember_sheet("ID_VANS", "Vans")
    cache = gsheets.load_aliases()
    assert cache["Cars"]["id"] == "ID_CARS" and "last_used" in cache["Cars"]
    assert cache["Vans"]["id"] == "ID_VANS"
    gsheets.remember_sheet("ID_CARS", "")  # empty title is a no-op
    assert set(gsheets.load_aliases()) == {"Cars", "Vans"}


def test_set_alias(monkeypatch, tmp_path):
    monkeypatch.setenv("KO_STATE_DIR", str(tmp_path))
    sid = gsheets.set_alias("budget", "https://docs.google.com/spreadsheets/d/BUDGET_ID/edit#gid=0")
    assert sid == "BUDGET_ID"
    assert gsheets.load_aliases()["budget"]["id"] == "BUDGET_ID"


def test_resolve_sheet_url_and_id_passthrough(monkeypatch, tmp_path):
    monkeypatch.setenv("KO_STATE_DIR", str(tmp_path))
    url = "https://docs.google.com/spreadsheets/d/1AbC_def-123/edit"
    assert gsheets.resolve_sheet(url) == "1AbC_def-123"  # URL -> id, no cache needed
    long_id = "1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs74OgvE2upms"
    assert gsheets.resolve_sheet(long_id) == long_id  # bare long id passes through


def test_resolve_sheet_by_name(monkeypatch, tmp_path):
    monkeypatch.setenv("KO_STATE_DIR", str(tmp_path))
    gsheets.remember_sheet("ID_CARS", "Cars")
    gsheets.remember_sheet("ID_NEWBIZ", "New biz props")
    assert gsheets.resolve_sheet("cars") == "ID_CARS"  # exact match-key (casefold)
    assert gsheets.resolve_sheet("new biz") == "ID_NEWBIZ"  # unique substring


def test_pin_outranks_learned_title(monkeypatch, tmp_path):
    """A hand-pinned alias must not be shadowed by a learned title with the same match key
    (sort_keys puts 'Cars' before 'cars' — the pin lost the exact-match loop before the fix),
    and learning must never overwrite an existing pin."""
    monkeypatch.setenv("KO_STATE_DIR", str(tmp_path))
    long_id = "1PinnedPinnedPinnedPinnedPinnedPinnedPinne"  # 40+ chars, passes looks_like_id
    gsheets.set_alias("cars", long_id)
    gsheets.remember_sheet("ID_LEARNED", "Cars")  # different sheet, colliding key
    assert gsheets.resolve_sheet("cars") == long_id  # the pin wins
    assert gsheets.resolve_sheet("CARS") == long_id
    gsheets.remember_sheet("ID_OTHER", "cars")  # same dict key as the pin: must not clobber it
    assert gsheets.load_aliases()["cars"]["id"] == long_id


def test_learned_exact_collision_is_ambiguous(monkeypatch, tmp_path):
    monkeypatch.setenv("KO_STATE_DIR", str(tmp_path))
    gsheets.remember_sheet("ID_A", "Cars")
    gsheets.remember_sheet("ID_B", "cars ")  # same match key, different sheet, no pin to break it
    with pytest.raises(gsheets.SheetsAliasError, match="different"):
        gsheets.resolve_sheet("cars")


def test_set_alias_rejects_garbage(monkeypatch, tmp_path):
    monkeypatch.setenv("KO_STATE_DIR", str(tmp_path))
    with pytest.raises(gsheets.SheetsAliasError, match="doesn't look like"):
        gsheets.set_alias("budget", "Buget-typo")  # target must be an id or URL
    long_id = "1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs74OgvE2upms"
    with pytest.raises(gsheets.SheetsAliasError, match="looks like a sheet id"):
        gsheets.set_alias(long_id, long_id)  # an id-shaped NAME would be unreachable


def test_resolve_sheet_ambiguous_and_unknown(monkeypatch, tmp_path):
    monkeypatch.setenv("KO_STATE_DIR", str(tmp_path))
    gsheets.remember_sheet("ID1", "Budget 2025")
    gsheets.remember_sheet("ID2", "Budget 2026")
    with pytest.raises(gsheets.SheetsAliasError, match="2 known sheets match"):
        gsheets.resolve_sheet("budget")  # >1 substring match -> never guess
    with pytest.raises(gsheets.SheetsAliasError, match="only knows sheets"):
        gsheets.resolve_sheet("nonesuch")


def test_get_info_remembers_title(monkeypatch, tmp_path):
    monkeypatch.setenv("KO_STATE_DIR", str(tmp_path))
    meta = {"properties": {"title": "Fleet"}, "sheets": [{"properties": {"title": "Cars"}}]}
    monkeypatch.setattr(gsheets, "_svc", lambda write=False: _FakeService(meta))
    info = gsheets.get_info("FLEET_ID")
    assert info.title == "Fleet"
    assert gsheets.load_aliases()["Fleet"]["id"] == "FLEET_ID"  # learned on read


def test_info_shows_each_tabs_shape(monkeypatch, tmp_path):
    from typer.testing import CliRunner

    from ko.cli import app

    monkeypatch.setenv("KO_STATE_DIR", str(tmp_path))
    meta = {"properties": {"title": "Fleet"}, "sheets": [
        {"properties": {"sheetId": 7, "title": "Cars", "gridProperties": {"rowCount": 90, "columnCount": 8, "frozenRowCount": 1, "frozenColumnCount": 2}},
         "tables": [{"tableId": "t"}], "bandedRanges": [{"bandedRangeId": 4}],
         "merges": [{}, {}], "charts": [{"chartId": 1}], "basicFilter": {"range": {"sheetId": 7}},
         "protectedRanges": [{"protectedRangeId": 3}], "conditionalFormats": [{"ranges": [{}]}, {"ranges": [{}]}]},
        {"properties": {"title": "Old", "hidden": True, "gridProperties": {"rowCount": 5, "columnCount": 2}}},
        {"properties": {"sheetId": 9, "title": "Trend"}, "charts": [{"chartId": 2}]},  # a chart on its own tab has no grid
    ]}
    monkeypatch.setattr(gsheets, "_svc", lambda write=False: _FakeService(meta))
    out = CliRunner().invoke(app, ["gsheets", "info", "1aBcDeFgHiJkLmNoPqRsTuVwXyZ0123456789abcdefg"])
    assert out.exit_code == 0, out.output
    assert [line.split(maxsplit=1) for line in out.stdout.splitlines()] == [
        ["Fleet"],
        ["Cars", "90×8        1 frozen row, 2 frozen columns, 2 merges, 1 chart, 1 table, 1 filter, 1 protected range, 1 banded range, 2 colour rules"],
        ["Old", "5×2         hidden"],
        ["Trend", "chart only  1 chart"],
    ]
    details = gsheets.get_info("FLEET_ID", details=True).details
    assert (details[0].gid, details[1].gid, details[1].rows, details[2].rows) == (7, 0, 5, None)


def test_multi_account_paths(monkeypatch, tmp_path):
    monkeypatch.setattr(google_auth.config, "get", lambda *a, **k: None)
    monkeypatch.setattr(google_auth, "config_dir", lambda: tmp_path)
    monkeypatch.delenv("KO_GOOGLE_CLIENT_FILE", raising=False)
    monkeypatch.delenv("KO_GOOGLE_ACCOUNT", raising=False)

    # default account → legacy filenames (back-compat)
    assert google_auth.active_account() == "default"
    assert google_auth.token_file().name == "google_token.json"
    assert google_auth.client_file().name == "google_client.json"

    # a named account → suffixed token; client falls back to the shared one until a
    # per-account client file exists
    monkeypatch.setenv("KO_GOOGLE_ACCOUNT", "work")
    assert google_auth.active_account() == "work"
    assert google_auth.token_file().name == "google_token_work.json"
    assert google_auth.client_file().name == "google_client.json"
    (tmp_path / "google_client_work.json").write_text("{}")
    assert google_auth.client_file().name == "google_client_work.json"

    # env beats config; KO_GOOGLE_CLIENT_FILE beats everything
    monkeypatch.setenv("KO_GOOGLE_CLIENT_FILE", str(tmp_path / "custom.json"))
    assert google_auth.client_file().name == "custom.json"


# --- CLI: get (bare tab / no range / padding) + alias ------------------


def test_cli_get_no_range_reads_first_tab_and_pads(monkeypatch):
    from typer.testing import CliRunner

    from ko import cli_google
    from ko.cli import app

    seen = {}

    def fake_batch_get(sid, ranges, value_render):
        seen["sid"], seen["ranges"] = sid, ranges
        return [[["a", "b", "c"], ["d"]]]  # ragged — get should rectangularise it

    monkeypatch.setattr(cli_google.gsheets_mod, "resolve_sheet", lambda ref: "SID")
    monkeypatch.setattr(cli_google.gsheets_mod, "first_tab", lambda sid: "New biz props")
    monkeypatch.setattr(cli_google.gsheets_mod, "batch_get", fake_batch_get)

    r = CliRunner().invoke(app, ["gsheets", "get", "fleet"])
    assert r.exit_code == 0
    assert seen["ranges"] == ["'New biz props'"]  # first tab, quoted (has spaces)
    # ragged row padded to the widest -> a full TSV rectangle, cut -f safe
    assert r.stdout.splitlines() == ["a\tb\tc", "d\t\t"]


def test_cli_get_bare_tab_vs_full_range(monkeypatch):
    from typer.testing import CliRunner

    from ko import cli_google
    from ko.cli import app

    seen = {}
    monkeypatch.setattr(cli_google.gsheets_mod, "resolve_sheet", lambda ref: "SID")
    monkeypatch.setattr(
        cli_google.gsheets_mod,
        "batch_get",
        lambda sid, ranges, value_render: seen.update(ranges=ranges) or [[["x"]]],
    )
    CliRunner().invoke(app, ["gsheets", "get", "fleet", "Cars"])
    assert seen["ranges"] == ["Cars"]  # bare tab name -> that tab
    CliRunner().invoke(app, ["gsheets", "get", "fleet", "Jobs!A1:B2"])
    assert seen["ranges"] == ["Jobs!A1:B2"]  # full range passes through untouched


def test_cli_get_several_ranges_in_one_call(monkeypatch):
    import json

    from typer.testing import CliRunner

    from ko import cli_google
    from ko.cli import app

    calls = []

    def fake_batch_get(sid, ranges, value_render):
        calls.append((ranges, value_render))
        return [[["a", "b"], ["c"]], [], [[1]]]

    monkeypatch.setattr(cli_google.gsheets_mod, "resolve_sheet", lambda ref: "SID")
    monkeypatch.setattr(cli_google.gsheets_mod, "batch_get", fake_batch_get)
    argv = ["gsheets", "get", "fleet", "New biz", "Jobs!A9:B9", "Cars!C1", "--raw"]

    r = CliRunner().invoke(app, argv)
    assert r.exit_code == 0, r.output
    # each block padded on its own, an empty range still shown, names as the caller typed them
    assert r.stdout == "==> New biz <==\na\tb\nc\t\n\n==> Jobs!A9:B9 <==\n\n==> Cars!C1 <==\n1\n"
    assert calls == [(["'New biz'", "Jobs!A9:B9", "Cars!C1"], "UNFORMATTED_VALUE")]

    r = CliRunner().invoke(app, [*argv, "--json"])
    assert json.loads(r.stdout) == [
        {"range": "New biz", "rows": [["a", "b"], ["c", ""]]},
        {"range": "Jobs!A9:B9", "rows": []},
        {"range": "Cars!C1", "rows": [[1]]},
    ]


def test_cli_alias_list_and_set(monkeypatch, tmp_path):
    from typer.testing import CliRunner

    from ko.cli import app

    monkeypatch.setenv("KO_STATE_DIR", str(tmp_path))
    runner = CliRunner()

    # empty -> a note on stderr, exit 0
    r = runner.invoke(app, ["gsheets", "alias"])
    assert r.exit_code == 0 and "no aliases yet" in r.stderr

    # set a custom alias, then it lists (target must look like a real id — 40+ chars)
    r = runner.invoke(app, ["gsheets", "alias", "budget", "BUDGET_ID_" + "x" * 34])
    assert r.exit_code == 0
    r = runner.invoke(app, ["gsheets", "alias"])
    assert ("budget\tBUDGET_ID_" + "x" * 34 + "\t") in r.stdout

    # one arg only is a usage error
    r = runner.invoke(app, ["gsheets", "alias", "budget"])
    assert r.exit_code == 2


def test_cli_get_unknown_name_dies_cleanly(monkeypatch, tmp_path):
    from typer.testing import CliRunner

    from ko.cli import app

    monkeypatch.setenv("KO_STATE_DIR", str(tmp_path))  # empty cache -> unknown name
    r = CliRunner().invoke(app, ["gsheets", "get", "nonesuch"])
    assert r.exit_code == 1 and "only knows sheets" in r.stderr


@pytest.mark.skipif(
    not google_auth.token_file().exists(),
    reason="no cached google token; run `ko google auth` first for live tests",
)
def test_get_info_on_public_sheet():
    # Google's public sample sheet — the SDK uses this in its tutorials
    SAMPLE_ID = "1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs74OgvE2upms"
    info = gsheets.get_info(SAMPLE_ID, details=True)
    assert info.id == SAMPLE_ID
    assert info.title
    assert [t.name for t in info.details] == info.tabs
    assert info.details[0].rows


def test_style_requests_house_style():
    rows = [["Title"], [], ["Item", "Notes"], ["Pump", "x" * 100]]
    reqs, px = gsheets.style_requests(7, rows, header=3, widths=[90])
    head = reqs[0]["repeatCell"]
    assert head["range"] == {"sheetId": 7, "startRowIndex": 2, "endRowIndex": 3}
    assert head["cell"]["userEnteredFormat"]["textFormat"]["bold"]
    assert reqs[2]["updateSheetProperties"]["properties"]["gridProperties"]["frozenRowCount"] == 3
    assert px == [90, gsheets.STYLE_MAX_PX]  # given width first, a long column capped for display
    with pytest.raises(ValueError):
        gsheets.style_requests(7, rows, header=0)


def test_resolve_tabs_and_delete_gate(monkeypatch):
    out = gsheets.resolve_tabs([{"repeatCell": {"range": {"sheetId": "Data"}}}, {"x": {"sheetId": 5}}], {"Data": 42})
    assert out[0]["repeatCell"]["range"]["sheetId"] == 42 and out[1]["x"]["sheetId"] == 5
    with pytest.raises(ValueError, match="no tab named 'Nope'"):
        gsheets.resolve_tabs([{"a": {"sheetId": "Nope"}}], {"Data": 42})
    sent = []
    monkeypatch.setattr(gsheets, "batch_update", lambda sid, reqs: sent.append(reqs) or {"replies": []})
    with pytest.raises(PermissionError, match="deleteSheet"):
        gsheets.raw_batch("s", [{"deleteSheet": {"sheetId": 1}}])
    with pytest.raises(ValueError, match="one-key objects"):
        gsheets.raw_batch("s", {"requests": []})
    gsheets.raw_batch("s", [{"deleteSheet": {"sheetId": 1}}], yes=True)
    assert sent == [[{"deleteSheet": {"sheetId": 1}}]]


def test_diff_rows_names_cells():
    old = [["Item", "Status"], ["Pump", "Open"]]
    new = [["Item", "Status"], ["Pump", "Done"], ["Valve", ""]]
    got = [(c.cell, c.old, c.new) for c in gsheets.diff_rows("T", old, new)]
    assert got == [("B2", "Open", "Done"), ("row 3", "(added)", "Valve")]


def test_style_dropdown_covers_the_column_below_the_header():
    reqs, _ = gsheets.style_requests(7, [["a", "b", "c"]], header=2, dropdowns={"C": ["Open", "Done"]})
    v = reqs[-1]["setDataValidation"]
    assert v["range"] == {"sheetId": 7, "startRowIndex": 2, "startColumnIndex": 2, "endColumnIndex": 3}
    assert [x["userEnteredValue"] for x in v["rule"]["condition"]["values"]] == ["Open", "Done"]


def test_diff_rows_an_inserted_row_is_one_change():
    old = [["Item", "Status"], ["Pump", "Open"], ["Valve", "Done"]]
    new = [["Item", "Status"], ["Motor", "Open"], ["Pump", "Open"], ["Valve", "Done"]]
    got = [(c.cell, c.old, c.new) for c in gsheets.diff_rows("T", old, new)]
    assert got == [("row 2", "(added)", "Motor | Open")]  # not every cell below it
    removed = gsheets.diff_rows("T", old, [old[0], old[2]])
    assert [(c.cell, c.new) for c in removed] == [("row 2", "(removed)")]


def test_comments_map_anchors_to_cells(monkeypatch):
    meta = {
        "sheets": [{"properties": {"sheetId": 0, "title": "Lab"}, "commentAnchors": [
            {"anchorId": "a1", "range": {"sheetId": 0, "startRowIndex": 3, "endRowIndex": 4, "startColumnIndex": 1, "endColumnIndex": 2}}]}],
        "comments": [
            {"commentId": "c1", "anchorId": "a1", "status": "OPEN", "headPost": {"author": {"displayName": "Ana"}, "createTime": "2026-12-13T01:00:00Z", "content": "check", "assigneeEmail": "ko@x.dev"},
             "replies": [{"author": {"displayName": "KO"}, "createTime": "2026-12-13T02:00:00Z", "content": "done"}]},
            {"commentId": "c2", "anchorId": "gone", "status": "RESOLVED", "headPost": {"content": "old"}},
        ],
    }

    class Svc:
        def spreadsheets(self):
            return self

        def get(self, **kw):
            assert kw["commentsViewMode"] == "COMMENTS_VIEW_MODE_INCLUDED"
            return type("R", (), {"execute": lambda self, num_retries=0: meta})()

    monkeypatch.setattr(gsheets, "_svc", lambda write=False: Svc())
    [c] = gsheets.comments("s")
    assert (c.tab, c.cell, c.author, c.assignee, c.replies[0]["text"]) == ("Lab", "B4", "Ana", "ko@x.dev", "done")
    assert len(gsheets.comments("s", resolved=True)) == 2


class _Resp:
    def __init__(self, status, body=b""):
        self.status_code, self.content = status, body

    def raise_for_status(self):
        import requests

        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} error")


class _Session:
    """Revision exports by revision id; a missing id answers 404."""

    def __init__(self, by_rev):
        self.by_rev = by_rev

    def get(self, url, timeout):
        rev = url.split("revision=")[1].split("&")[0]
        return _Resp(200, self.by_rev[rev]) if rev in self.by_rev else _Resp(404)


def _changes(monkeypatch, by_rev):
    from datetime import datetime

    import google.auth.transport.requests as gtr

    from ko import google_auth

    revs = [{"id": r, "modifiedTime": f"2026-12-1{i}T00:00:00Z", "lastModifyingUser": {"displayName": who}}
            for i, (r, who) in enumerate([("1", "Ana"), ("2", "Ben"), ("3", "Cy")])]

    class Drive:
        def revisions(self):
            return self

        def list(self, **kw):
            class R:
                def execute(self, num_retries=0):
                    return {"revisions": revs}
            return R()

    monkeypatch.setattr(google_auth, "service", lambda *a, **k: Drive())
    monkeypatch.setattr(google_auth, "get_credentials", lambda *a, **k: None)
    monkeypatch.setattr(gtr, "AuthorizedSession", lambda creds: _Session(by_rev))
    monkeypatch.setattr(gsheets, "_tab_ids", lambda sid: {"Lab": 0})
    return gsheets.changes("sid", since=datetime(2026, 12, 11, tzinfo=UTC))


def test_changes_pairs_each_save_with_the_one_before(monkeypatch):
    edits, notes = _changes(monkeypatch, {"1": b"a\n", "2": b"b\n", "3": b"b\nc\n"})
    assert [(e.who, [(c.cell, c.old, c.new) for c in e.changes]) for e in edits] == [
        ("Cy", [("row 2", "(added)", "c")]),
        ("Ben", [("A1", "a", "b")]),
    ]
    assert notes == []


def test_changes_never_diffs_against_a_copy_google_wouldnt_export(monkeypatch):
    edits, notes = _changes(monkeypatch, {"2": b"b\n", "3": b"b\nc\n"})  # rev 1 answers 404
    ben = edits[1]
    assert ben.changes == [] and not ben.compared  # not "Ben added every row"
    assert notes and "no earlier copy" in notes[0]


def test_export_errors_are_sheets_errors_not_tracebacks():
    import requests

    class Down:
        def get(self, url, timeout):
            raise requests.ConnectionError("wifi")

    with pytest.raises(gsheets.SheetsError, match="couldn't export"):
        gsheets._export_csv(Down(), "sid", "7", 0)
    with pytest.raises(gsheets.SheetsError, match="403"):
        gsheets._export_csv(type("S", (), {"get": lambda self, url, timeout: _Resp(403)})(), "sid", "7", 0)
