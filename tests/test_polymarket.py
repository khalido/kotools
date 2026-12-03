"""ko polymarket: parsing Gamma's shapes, ordering, topic filters, tag lookup, routing. No network."""

from __future__ import annotations

import json

import pytest
from typer.testing import CliRunner

from ko import polymarket as pm
from ko.cli import _route, app


def _m(label, yes, volume=0.0, closed=False, outcomes=("Yes", "No")):
    prices = [yes, 1 - yes] if outcomes == ("Yes", "No") else yes
    return {
        "groupItemTitle": label,
        "question": f"Will {label} win?",
        "outcomes": json.dumps(list(outcomes)),  # Gamma sends these as JSON strings
        "outcomePrices": json.dumps([str(p) for p in prices]),
        "volume": str(volume),
        "active": not closed,
        "closed": closed,
    }


def _ev(slug, tags=(), markets=(), volume=0.0, neg_risk=False):
    return {
        "slug": slug,
        "title": slug.replace("-", " ").title(),
        "endDate": "2028-09-24T03:59:00Z",
        "volume": volume,
        "volume24hr": 1.0,
        "tags": [{"slug": t} for t in tags],
        "markets": list(markets),
        "negRisk": neg_risk,
    }


def test_a_race_lists_candidates_most_likely_first_and_drops_closed_ones():
    e = pm._event(_ev("pm", markets=[_m("Taylor", 0.31), _m("Albanese", 0.32), _m("Dutton", 0.0, closed=True)], neg_risk=True))
    assert [(m.label, m.yes) for m in e.open_markets] == [("Albanese", 0.32), ("Taylor", 0.31)]
    assert e.url == "https://polymarket.com/event/pm"


def test_a_game_lists_its_busiest_markets_first_not_settled_props():
    game = [_m("Garland O/U 1.5", 0.9995, volume=10), _m("Moneyline", (0.36, 0.64), volume=600_000, outcomes=("Wolves", "Clippers"))]
    e = pm._event(_ev("nba", markets=game))
    assert e.open_markets[0].label == "Moneyline" and e.open_markets[0].yes is None
    assert e.open_markets[0].outcomes == [("Wolves", 0.36), ("Clippers", 0.64)]


def test_a_missing_price_stays_unknown_never_zero():
    m = pm._market({"question": "q", "outcomes": '["Yes", "No"]', "outcomePrices": None})
    assert m.outcomes == [("Yes", None), ("No", None)] and m.yes is None


def test_topic_keeps_events_with_every_tag(monkeypatch):
    rows = [
        _ev("pm-after-election", tags=("australia", "elections"), volume=40_000),
        _ev("melbourne-rain", tags=("australia", "weather"), volume=90_000),
        _ev("victoria-3rd", tags=("australia", "elections"), volume=180_000),
    ]
    seen = []
    monkeypatch.setattr(pm, "_get", lambda path, params=None: seen.append(params["tag_slug"]) or rows)
    got = pm.topic(["Australia", "elections"])
    assert [e.slug for e in got] == ["victoria-3rd", "pm-after-election"]  # biggest first
    assert seen == ["australia"]  # one tag fetched, the rest filter


def test_topic_says_so_rather_than_return_a_partial_list(monkeypatch):
    monkeypatch.setattr(pm, "_get", lambda path, params=None: [_ev(f"e{i}") for i in range(pm.PAGE)])
    with pytest.raises(pm.TopicCapped, match="narrower tag first"):
        pm.topic(["elections", "australia"])


def test_tags_match_slug_or_label_exact_first(monkeypatch, tmp_path):
    monkeypatch.setenv("KO_CACHE_DIR", str(tmp_path))
    pages = [[{"slug": "south-australia", "label": "South Australia"}, {"slug": "australia", "label": "Australia"}, {"slug": "nfl", "label": "NFL"}]]
    monkeypatch.setattr(pm, "_tag_page", lambda i: pages[i] if i < len(pages) else [])
    assert [t.slug for t in pm.tags("australia")] == ["australia", "south-australia"]
    monkeypatch.setattr(pm, "_tag_page", lambda i: pytest.fail("the day's cache should answer"))
    assert [t.slug for t in pm.tags("nfl")] == ["nfl"]


def test_a_tag_page_that_is_not_a_list_fails_loud(monkeypatch):
    monkeypatch.setattr(pm, "_get", lambda path, params=None: {"error": "busy"})
    with pytest.raises(RuntimeError, match="tags came back as dict"):
        pm._tag_page(3)


@pytest.mark.parametrize("ref", [
    "pm-after-election",
    "https://polymarket.com/event/pm-after-election",
    "https://polymarket.com/event/pm-after-election/will-albanese-win?tid=1",
])
def test_event_takes_a_slug_or_a_url(monkeypatch, ref):
    asked = []
    monkeypatch.setattr(pm, "_get", lambda path, params=None: asked.append(path) or _ev("pm-after-election"))
    pm.event(ref)
    assert asked == ["events/slug/pm-after-election"]


@pytest.mark.parametrize("argv, routed", [
    (["polymarket"], ["polymarket", "top"]),
    (["odds", "--json"], ["odds", "top", "--json"]),
    (["polymarket", "australia", "election"], ["polymarket", "search", "australia", "election"]),
    (["polymarket", "topic", "australia", "elections"], ["polymarket", "topic", "australia", "elections"]),
    (["polymarket", "--help"], ["polymarket", "--help"]),
    (["odds", "--json", "australia"], ["odds", "search", "--json", "australia"]),  # flags first, as agents write
    (["polymarket", "-n", "5", "australia"], ["polymarket", "search", "-n", "5", "australia"]),
    (["polymarket", "-n", "5"], ["polymarket", "top", "-n", "5"]),
])
def test_bare_polymarket_trades_now_and_words_search(argv, routed):
    assert _route(argv) == routed


def test_cli_shows_probabilities_and_json(monkeypatch):
    race = _ev("pm", markets=[_m("Albanese", 0.32), _m("Hanson", 0.004)], volume=41_886, neg_risk=True)
    monkeypatch.setattr(pm, "_get", lambda path, params=None: {"events": [race]})
    r = CliRunner().invoke(app, ["polymarket", "search", "australia", "election"])
    assert r.exit_code == 0
    assert "32%  Albanese" in r.stdout and "0.4%  Hanson" in r.stdout and "$41.9k vol" in r.stdout
    r = CliRunner().invoke(app, ["polymarket", "search", "australia", "--json"])
    out = json.loads(r.stdout)
    assert out[0]["url"] == "https://polymarket.com/event/pm" and out[0]["markets"][0]["yes"] == 0.32


def test_cli_no_match_is_empty_success_with_a_hint(monkeypatch):
    monkeypatch.setattr(pm, "_get", lambda path, params=None: {"events": []})
    r = CliRunner().invoke(app, ["polymarket", "search", "when are aus elections", "--json"])
    assert r.exit_code == 0 and r.stdout.strip() == "[]" and "plainer keywords" in r.stderr


def test_odds_never_read_as_impossible_or_certain():
    from ko.cli_web import _pct, _usd

    assert [_pct(p) for p in (None, 0.0, 0.0004, 0.004, 0.32, 0.995, 0.9995, 1.0)] == [
        "–", "0%", "<0.1%", "0.4%", "32%", "99.5%", ">99.9%", "100%",
    ]
    assert [_usd(v) for v in (950, 41_886, 999_950, 89_900_000)] == ["$950", "$41.9k", "$1.0M", "$89.9M"]


def test_a_garbled_answer_is_a_clean_error_not_a_crash(monkeypatch):
    monkeypatch.setattr(pm, "_get", lambda path, params=None: {"error": "busy"})
    r = CliRunner().invoke(app, ["polymarket", "top", "--json"])
    assert r.exit_code == 1 and json.loads(r.stderr)["code"] == "error" and "came back as dict" in r.stderr


def test_a_url_that_is_not_an_event_says_so():
    with pytest.raises(LookupError, match="not a Polymarket event"):
        pm._slug("https://polymarket.com/")
