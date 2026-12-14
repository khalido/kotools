"""Tests for ko.flight on recorded Exa pages (2026-12-10) and OAG responses (2026-11-13). OAG
is the fallback, so its tests make Exa fail first. Live tests are opt-in (KO_LIVE_TESTS=1)."""

import json
import os
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from typer.testing import CliRunner

from ko import config, flight

FIX = Path(__file__).parent / "fixtures" / "flight"


def _load(name: str) -> dict:
    return json.loads((FIX / name).read_text())


@pytest.fixture(autouse=True)
def _tmp_cache(tmp_path, monkeypatch):
    monkeypatch.setenv("KO_CACHE_DIR", str(tmp_path))
    monkeypatch.delenv("OAG_MASTER_DATA_KEY", raising=False)


@pytest.fixture
def oag(monkeypatch):
    """Fake OAG: answers from a fixture, records every call."""
    calls = []

    def fake(response):
        def _get(path, params, key, timeout=20):
            calls.append((path, params))
            return response

        def exa_down(*a, **k):
            raise flight.FlightError("Exa failed: 503")

        monkeypatch.setenv("OAG_FLIGHT_INFO_KEY", "test-key")
        monkeypatch.setattr(flight, "_get", _get)
        monkeypatch.setattr(flight, "_exa_lookup", exa_down)
        return calls

    return fake


@pytest.mark.parametrize(
    ("code", "want"),
    [("EK604", ("EK", 604, "")), ("ek 604", ("EK", 604, "")), ("UAE604", ("UAE", 604, "")),
     ("U2123", ("U2", 123, "")), ("BA1A", ("BA", 1, "A"))],
)
def test_parse_code(code, want):
    assert flight.parse_code(code) == want


@pytest.mark.parametrize("bad", ["EK", "604", "EK12345", "E-604"])
def test_parse_code_rejects(bad):
    with pytest.raises(ValueError):
        flight.parse_code(bad)


def test_parse_date():
    today = date(2026, 11, 13)
    assert flight.parse_date("tomorrow", today) == date(2026, 11, 14)
    assert flight.parse_date("2026-11-20", today) == date(2026, 11, 20)
    with pytest.raises(ValueError):
        flight.parse_date("next friday", today)


def test_live_status_mapping():
    """EK2330 (a flydubai codeshare), arrived 55 min late: every card field from a real response."""
    row = _load("oag_dxb_status.json")["data"][0]
    f = flight._flight([row], "2026-11-13T02:30:31Z", "Emirates")
    assert (f.flight, f.status, f.operated_by, f.duration_min) == ("EK2330", "arrived", "FZ501", 265)
    d, a = f.legs[0].departure, f.legs[-1].arrival
    assert (d.airport.iata, d.airport.city, d.airport.tz) == ("DXB", "Dubai", "Asia/Dubai")
    assert a.airport.name and a.airport.tz == "Asia/Dhaka"
    assert d.scheduled == "2026-11-13T00:30:00+04:00"  # offset derived from OAG's local/utc pair
    assert a.scheduled == "2026-11-13T06:55:00+06:00"
    assert (d.terminal, d.gate, d.actual, d.delay_min) == ("2", "F10", "2026-11-13T01:16:00+04:00", 46)
    assert (a.estimated, a.actual, a.delay_min) == ("2026-11-13T08:00:00+06:00", "2026-11-13T07:50:00+06:00", 55)
    assert a.gate is None  # optional everywhere
    assert len(f.legs) == 1


def test_schedule_only_instance():
    """Days ahead OAG has no statusDetails: scheduled times only, status 'scheduled'."""
    rows = _load("oag_ek604_schedule.json")["data"]
    f = flight._flight([rows[1]], "x", None)
    assert (f.date, f.status, f.legs[0].departure.terminal, f.legs[-1].arrival.terminal) == ("2026-11-17", "scheduled", "3", "M")
    assert f.legs[0].departure.estimated is None and f.delay_min is None
    assert f.legs[-1].arrival.airport.city == "Karachi"
    assert f.airline.name is None


def test_pick_by_date_and_next():
    journeys = flight._journeys(_load("oag_ek604_schedule.json")["data"])
    assert len(journeys) == 4
    assert flight.pick(journeys, date(2026, 11, 17), datetime.now(UTC))[0]["departure"]["date"]["local"] == "2026-11-17"
    assert flight.pick(journeys, date(2026, 11, 15), datetime.now(UTC)) is None
    # no date: the next not yet arrived; 14th arrives 00:45Z, so at 00:50Z it's still the 14th (grace)
    at = datetime(2026, 11, 14, 0, 50, tzinfo=UTC)
    assert flight.pick(journeys, None, at)[0]["departure"]["date"]["local"] == "2026-11-14"
    at = datetime(2026, 11, 14, 2, 0, tzinfo=UTC)
    assert flight.pick(journeys, None, at)[0]["departure"]["date"]["local"] == "2026-11-17"
    at = datetime(2026, 11, 25, tzinfo=UTC)  # all past: the latest
    assert flight.pick(journeys, None, at)[0]["departure"]["date"]["local"] == "2026-11-19"


def test_multi_leg_grouping():
    """sequenceNumber 1, 2 on consecutive rows = one journey; the card spans first to last."""
    base = _load("oag_ek604_schedule.json")["data"][0]
    leg2 = json.loads(json.dumps(base))
    leg2["sequenceNumber"] = 2
    leg2["departure"] = base["arrival"] | {"date": {"local": "2026-11-14", "utc": "2026-11-14"},
                                           "time": {"local": "07:00", "utc": "02:00"}}
    leg2["arrival"] = base["departure"] | {"date": {"local": "2026-11-14", "utc": "2026-11-14"},
                                           "time": {"local": "09:00", "utc": "05:00"}}
    journeys = flight._journeys([leg2, base])
    assert [len(j) for j in journeys] == [2]
    f = flight._flight(journeys[0], "x", None)
    assert (f.legs[0].departure.airport.iata, f.legs[-1].arrival.airport.iata, len(f.legs)) == ("DXB", "DXB", 2)
    assert f.duration_min == 375  # 22:45Z -> 05:00Z


def test_lookup_caches_and_queries_once(oag):
    calls = oag(_load("oag_ek604_schedule.json"))
    now = datetime(2026, 11, 13, 3, 0, tzinfo=UTC)
    f = flight.lookup("EK604", date(2026, 11, 17), now)
    assert f.flight == "EK604" and f.date == "2026-11-17" and f.fetched_at == "2026-11-13T03:00:00Z"
    _, params = calls[0]
    assert params["DepartureDateTime"] == "2026-11-16/2026-11-18" and params["Content"] == "Status"
    flight.lookup("EK604", date(2026, 11, 17), now)
    assert len(calls) == 1  # second call served from the disk cache


def test_lookup_not_found(oag):
    oag({"data": [], "paging": {}})
    assert flight.lookup("EK604", date(2026, 11, 15)) is None


def test_airline_name_cached(monkeypatch):
    calls = []

    def _get(path, params, key, timeout=20):
        calls.append(params)
        return _load("oag_carrier_ek.json")

    monkeypatch.setattr(flight, "_get", _get)
    assert flight.airline_name("EK") is None  # no key: null, no call
    monkeypatch.setenv("OAG_MASTER_DATA_KEY", "test-key")
    assert flight.airline_name("EK") == "Emirates"
    assert flight.airline_name("EK") == "Emirates"
    assert len(calls) == 1 and calls[0]["Limit"] == 1  # free tier allows 1


def test_name_case():
    assert flight._name_case("KLM ROYAL DUTCH AIRLINES") == "KLM Royal Dutch Airlines"
    assert flight._name_case("JET2.COM") == "Jet2.com"


def test_card_time_keeps_offset_with_fractions():
    from ko.cli_web import _flight_time

    assert _flight_time("2026-11-14T05:45:00.500+05:00", "2026-11-13") == "05:45 +05:00 +1d"


def _cli(*args):
    from ko.cli import _route, app

    return CliRunner().invoke(app, _route(["flight", *args]))


def test_cli_json_and_card(oag):
    oag(_load("oag_ek604_schedule.json"))
    r = _cli("EK", "604", "2026-11-17", "--json")
    assert r.exit_code == 0, r.output
    data = json.loads(r.stdout)
    assert data["flight"] == "EK604" and data["legs"][0]["departure"]["scheduled"] == "2026-11-17T02:45:00+04:00"
    assert "departure" not in data and "updated_at" not in data  # legs are the one place
    assert data["source"] == "oag" and len(data["legs"]) == 1
    r = _cli("EK604", "2026-11-17")
    assert r.exit_code == 0, r.output
    assert "EK604" in r.stdout and "DXB Dubai → KHI Karachi" in r.stdout and "02:45 +04:00" in r.stdout


def test_cli_not_found_vs_error(oag, monkeypatch):
    oag({"data": []})
    r = _cli("EK604", "2026-11-15", "--json")
    assert (r.exit_code, r.stdout.strip()) == (0, "[]")

    def boom(*a, **k):
        raise flight.FlightError("OAG quota or rate limit hit (429): over")

    monkeypatch.setattr(flight, "_get", boom)
    r = _cli("EK604", "2026-11-16", "--json")
    assert r.exit_code == 1
    assert json.loads(r.stderr.splitlines()[-1])["code"] == "upstream"
    assert "Exa failed: 503; asking OAG" in r.stderr  # the fallback says so
    assert _cli("EK", "--json").exit_code == 2
    assert _cli("EK604", "someday").exit_code == 2


@pytest.mark.skipif(
    not (os.environ.get("KO_LIVE_TESTS") and os.environ.get("OAG_FLIGHT_INFO_KEY")),
    reason="spends OAG free-tier quota; set KO_LIVE_TESTS=1 and OAG_FLIGHT_INFO_KEY",
)
def test_live_oag_lookup():
    f = flight._oag_lookup("EK1")  # Dubai-London, daily
    assert f is not None and f.legs[0].departure.airport.iata == "DXB" and f.legs[0].departure.scheduled


# --- Exa: recorded pages ---


def _exa_text(name: str) -> str:
    return (FIX / name).read_text()


@pytest.fixture
def exa(monkeypatch):
    """Fake Exa: URL substring → fixture page (None = Exa's ENTITY_NOT_FOUND); records URLs."""
    urls = []

    def fake(pages: dict[str, str | None]):
        def _page(url):
            urls.append(url)
            for key, name in pages.items():
                if key in url:
                    return _exa_text(name) if name else None
            raise AssertionError(f"unexpected Exa URL {url}")

        monkeypatch.setattr(flight, "_page", _page)
        monkeypatch.delenv("OAG_FLIGHT_INFO_KEY", raising=False)
        return urls

    return fake


NOW = datetime(2026, 12, 10, 3, 0, tzinfo=UTC)  # 14:00 in Sydney


def test_exa_single_leg_maps_to_the_flight_shape():
    f = flight._exa_flight(_exa_text("exa_ek414.md"), "EK414", NOW)
    assert (f.flight, f.operated_by, f.source, f.status, f.date) == ("EK414", None, "exa", "departed", "2026-12-10")
    assert f.airline.name == "Emirates" and f.aircraft == "388" and f.duration_min == 810
    d, a = f.legs[0].departure, f.legs[-1].arrival
    assert (d.airport.iata, d.scheduled, d.actual, d.delay_min, d.terminal, d.gate) == (
        "DXB", "2026-12-10T02:00:00+04:00", "2026-12-10T02:04:00+04:00", 4, "3", "A4")
    assert (a.airport.city, a.estimated, a.baggage) == ("Sydney", "2026-12-10T22:31:00+11:00", "5")
    assert f.codeshares == ["QF8414"]


def test_exa_codeshare_names_the_operating_flight():
    f = flight._exa_flight(_exa_text("exa_ek414.md"), "QF8414", NOW)
    assert (f.flight, f.operated_by, f.airline.iata) == ("QF8414", "EK414", "EK")


def test_exa_two_legs_status_is_the_leg_under_way():
    f = flight._exa_flight(_exa_text("exa_qf1_2legs.md"), "QF1", NOW)
    assert [(leg.departure.airport.iata, leg.arrival.airport.iata, leg.status) for leg in f.legs] == [
        ("SYD", "SIN", "landed"), ("SIN", "LHR", "delayed")]
    assert f.status == "delayed" and f.duration_min == 24 * 60 + 45  # SYD 16:30 +11 → LHR 06:15 +1d
    assert f.delay_min == 55  # LHR estimated 07:10 against 06:15: the lateness that matters now


def test_exa_unparseable_time_fails_loud():
    page = _exa_text("exa_ek414.md").replace("at 02:00 UTC+4", "at 2am Dubai time")
    with pytest.raises(flight.FlightError, match="has changed"):
        flight._exa_flight(page, "EK414", NOW)


def test_exa_no_date_reads_the_whole_day(exa):
    urls = exa({"QF1?next=true": "exa_ek414.md", "QF1?date=2026-12-10": "exa_qf1_2legs.md"})
    f = flight.lookup("QF1", now=NOW)
    assert urls == [f"{flight.EXA}/flight/QF1?next=true", f"{flight.EXA}/flight/QF1?date=2026-12-10"]
    assert len(f.legs) == 2


def test_exa_not_found_is_an_answer_not_a_fallback(exa, monkeypatch):
    exa({"QF9999": None})
    monkeypatch.setenv("OAG_FLIGHT_INFO_KEY", "test-key")
    monkeypatch.setattr(flight, "_oag_lookup", lambda *a, **k: pytest.fail("OAG asked after Exa said no such flight"))
    assert flight.lookup("QF9999", now=NOW) is None


def test_exa_failure_without_oag_key_raises(monkeypatch):
    def down(*a, **k):
        raise flight.FlightError("Exa failed: 503")

    monkeypatch.setattr(flight, "_exa_lookup", down)
    monkeypatch.delenv("OAG_FLIGHT_INFO_KEY", raising=False)
    with pytest.raises(flight.FlightError, match="503"):
        flight.lookup("EK414", now=NOW)


def test_board_rows_and_default_window(exa):
    urls = exa({"board/SYD": "exa_board_syd.md"})
    b = flight.board("SYD", now=NOW)
    assert urls == [f"{flight.EXA}/board/SYD?direction=departures&date=2026-12-10&window=810-990"]  # 13:30 to 16:30
    assert b.total == 104 and len(b.rows) == 100 and b.notes == ["100 of 104 listed; narrow it with --from"]
    assert b.rows[0] == {"time": "07:00", "flight": "JQ 505", "airline": "Jetstar Airways", "to": "Melbourne (MEL)",
                         "terminal_gate": "2 / 52", "status": "Scheduled", "codeshares": ""}


def test_board_window_stops_at_midnight_and_says_so(exa):
    urls = exa({"board/SYD": "exa_board_syd.md"})
    late = datetime(2026, 12, 10, 11, 0, tzinfo=UTC)  # 22:00 in Sydney: 21:30 to 00:30
    b = flight.board("SYD", now=late)
    assert urls[0].endswith("window=1290-1440")
    assert any("stops at midnight" in n and "2026-12-11 --from 0-1" in n for n in b.notes)


def test_trip_nonstop_and_connecting(exa):
    exa({"SYD-MEL": "exa_trip_syd_mel.md", "SYD-GOP": "exa_trip_syd_gop.md"})
    t = flight.trip("SYD", "MEL", now=NOW, nonstop=True)
    assert t.options[0]["title"] == "Nonstop flights (47)" and len(t.options[0]["rows"]) == 47
    assert t.options[0]["rows"][0] == {"flight": "VA 800", "airline": "Virgin Australia", "departs": "06:00 UTC+11",
                                       "arrives": "07:35 UTC+11", "duration": "1h 35m", "fare": "~$127"}
    t = flight.trip("SYD", "GOP", now=NOW)
    (opt,) = t.options
    assert [r["flight"] for r in opt["rows"]] == ["AI 301", "6E 5036"]
    assert opt["notes"] == {"Layover at New Delhi (DEL)": "4h 5m"}


@pytest.mark.parametrize(("text", "want"), [("7-10", (420, 600)), ("7", (420, 600)), ("18:30-21", (1110, 1260))])
def test_parse_hours(text, want):
    assert flight.parse_hours(text) == want


@pytest.mark.parametrize("bad", ["10-7", "25", "7pm", "7-"])
def test_parse_hours_rejects(bad):
    with pytest.raises(ValueError):
        flight.parse_hours(bad)


def test_routing():
    from ko.cli import _route

    assert _route(["flight", "EK414"]) == ["flight", "status", "EK414"]
    assert _route(["flight", "EK", "414"]) == ["flight", "status", "EK", "414"]
    assert _route(["flight", "UAE", "414"]) == ["flight", "status", "UAE", "414"]
    assert _route(["flight", "syd"]) == ["flight", "board", "syd"]
    assert _route(["flight", "SYD,WSI", "tomorrow"]) == ["flight", "board", "SYD,WSI", "tomorrow"]
    assert _route(["flight", "trip", "SYD", "MEL"]) == ["flight", "trip", "SYD", "MEL"]
    assert _route(["flight", "-a", "SYD"]) == ["flight", "board", "-a", "SYD"]
    assert _route(["flight", "--from", "6-9", "SYD"]) == ["flight", "board", "--from", "6-9", "SYD"]
    assert _route(["flight", "--json", "EK414"]) == ["flight", "status", "--json", "EK414"]
    assert _route(["flight", "board", "-a", "SYD"]) == ["flight", "board", "-a", "SYD"]


def test_cli_board_json_drops_the_page(exa):
    exa({"board/SYD": "exa_board_syd.md"})
    r = _cli("SYD", "2026-12-11", "--from", "7-10", "--json")
    assert r.exit_code == 0, r.output
    data = json.loads(r.stdout)
    assert "text" not in data and data["total"] == 104 and data["rows"][0]["flight"] == "JQ 505"


def test_cli_status_not_found_hints_iata(exa):
    exa({"UAE414": None})
    r = _cli("UAE414", "--json")
    assert (r.exit_code, r.stdout.strip()) == (0, "[]")
    assert "IATA code" in r.stderr


@pytest.mark.skipif(not (os.environ.get("KO_LIVE_TESTS") and os.environ.get("EXA_API_KEY")),
                    reason="spends Exa credit; set KO_LIVE_TESTS=1 and EXA_API_KEY")
def test_live_exa():
    f = flight.lookup("EK1")
    assert f is not None and f.source == "exa" and f.legs[0].departure.airport.iata == "DXB"
    b = flight.board("SYD")
    assert b is not None and b.rows


def test_parse_hours_rejects_a_start_at_midnight_or_later():
    with pytest.raises(ValueError, match="before 24:00"):
        flight.parse_hours("24")
    with pytest.raises(ValueError):
        flight.parse_hours("24:30-25")
    assert flight.parse_hours("21-24") == (1260, 1440)


def test_gemini_pass_fixes():
    assert issubclass(flight.FlightError, config.KoError) and flight.FlightError("x").code == "upstream"
    with pytest.raises(ValueError):
        flight.parse_hours("21-24:30")


def test_arrivals_midnight_hint_keeps_arrivals(monkeypatch):
    page = _exa_text("exa_board_syd.md").replace("Departures", "Arrivals")
    monkeypatch.setattr(flight, "_page", lambda url: page)
    now = datetime(2026, 12, 10, 11, 0, tzinfo=UTC)  # 22:00 in Sydney
    b = flight.board("SYD", arrivals=True, now=now)
    assert any(n.endswith(" -a") for n in b.notes), b.notes
