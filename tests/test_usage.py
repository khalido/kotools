"""ko usage: shaping tokscale's quota + daily-cost JSON, pace maths, the CLI. No tokscale run."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta

import pytest
from typer.testing import CliRunner

from ko import usage as um
from ko.cli import app

NOW = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)
TODAY = datetime.now().date()


def _quota(now: datetime) -> list[dict]:
    return [
        {"provider": "Claude", "plan": "Max 20x", "metrics": [
            # a day into the week at 30%: 210% by the reset, so it runs out on day 3.33
            {"label": "Weekly", "used_percent": 30.0, "resets_at": (now + timedelta(days=6)).isoformat()},
            # tokscale's name for the 5-hour window: 80% with 2 h left is 133% at reset
            {"label": "Session", "used_percent": 80.0, "resets_at": (now + timedelta(hours=2)).isoformat()},
        ]},
        {"provider": "Antigravity", "account": {"label": "Gemini Models"}, "metrics": [
            {"label": "5h", "used_percent": 10.0, "resets_at": (now + timedelta(hours=4)).isoformat()},
        ]},
        {"provider": "Antigravity", "account": {"label": "Claude and GPT models"}, "metrics": [
            {"label": "weekly", "used_percent": 0.0, "resets_at": "1970-01-01T00:00:00Z"},
        ]},
        {"provider": "Copilot", "plan": "Individual", "metrics": [
            {"label": "Premium reqs", "used_percent": 100.0, "remaining_label": None, "resets_at": "2027-01-01"},
            {"label": "Chat", "used_percent": 100.0, "remaining_label": "0/200 left", "resets_at": "2027-01-01"},
        ]},
    ]


def _day(d: date, *clients):
    return {"date": d.isoformat(), "clients": [
        {"client": c, "cost": v, "messages": 10, "tokens": {"input": 1, "cacheRead": 999, "reasoning": 0}} for c, v in clients
    ]}


def _graph(first: date, today: date):
    return {"contributions": [
        _day(first, ("claude", 100.0), ("antigravity-extension", 20.0)),
        _day(today, ("claude", 50.0), ("antigravity-cli", 5.0), ("opencode", 0.0)),
    ]}


def test_pace_carries_the_rate_so_far_to_the_reset():
    weekly, session, five_h, unused, copilot, chat = um._limits(_quota(NOW), NOW)
    assert copilot.no_allowance and not chat.no_allowance  # no allowance vs genuinely used up
    assert session.days_early is None  # 5 h: no days
    assert round(session.at_reset) == 133 and session.runs_out == NOW - timedelta(hours=3) + timedelta(hours=3.75)
    assert round(weekly.elapsed, 3) == round(1 / 7, 3)
    assert round(weekly.at_reset) == 210
    assert weekly.runs_out == NOW - timedelta(days=1) + timedelta(days=10 / 3)
    assert round(weekly.days_early, 2) == round(7 - 10 / 3, 2) and not weekly.ran_out  # out on day 3.33 of 7
    assert (five_h.name, round(five_h.at_reset)) == ("Gemini Models · 5h", 50) and five_h.runs_out is None
    assert unused.resets_at is None and unused.at_reset is None  # epoch = never started
    assert copilot.window is None and copilot.at_reset is None  # unknown window: no guess


def test_month_by_agent_with_todays_share_and_a_week_by_day():
    graph = _graph(date(2026, 12, 1), date(2026, 12, 3))
    graph["contributions"].insert(0, _day(date(2026, 11, 30), ("claude", 7.0)))  # last month: trend only
    agents, days = um._tally(graph, date(2026, 12, 3))
    assert [(a.name, a.today.cost, a.month.cost) for a in agents] == [
        ("Claude Code", 50.0, 150.0), ("Antigravity app", 0.0, 20.0), ("Antigravity CLI", 5.0, 5.0), ("OpenCode", 0.0, 0.0),
    ]  # opencode cost nothing but made calls: it stays
    assert agents[0].month.calls == 20 and agents[0].month.tokens == 2000
    assert [d.date.day for d in days] == [27, 28, 29, 30, 1, 2, 3]  # seven days, empty ones too
    assert [d.total.cost for d in days][-4:] == [7.0, 120.0, 0.0, 55.0]
    assert {n: t.cost for n, t in days[-1].agents.items()} == {"Claude Code": 50.0, "Antigravity CLI": 5.0, "OpenCode": 0.0}
    assert days[0].agents == {}
    assert um._since(date(2026, 12, 3)) == date(2026, 11, 27) and um._since(date(2026, 12, 20)) == date(2026, 12, 1)


def test_budget_what_a_day_can_spend_to_the_reset():
    weekly, session, _, unused, copilot, _ = um._limits(_quota(NOW), NOW)
    # a day in at 30%: 70 left over 6 days is 11.7%/day, against 30%/day so far; even would be 14%
    assert weekly.left == 70 and weekly.days_left == 6 and round(weekly.even) == 14
    assert round(weekly.per_day_left, 1) == 11.7 and round(weekly.per_day_now) == 30
    assert session.per_day_left is None and session.per_day_now is None and round(session.even) == 60  # 5 h: no per-day
    assert (unused.left, unused.days_left, unused.even, round(unused.per_day_left, 1)) == (100, 7, 0, 14.3)
    assert copilot.left is None and copilot.per_day_left is None
    over = um._limits([{"provider": "Claude", "metrics": [{"label": "Weekly", "used_percent": 104.0}]}], NOW)[0]
    assert over.left == -4  # over the limit shows as such, never clamped
    assert over.ran_out


def test_no_projection_a_minute_into_a_window():
    rows = [{"provider": "Antigravity", "account": {"label": "Gemini Models"}, "metrics": [
        {"label": "5h", "used_percent": 0.3, "resets_at": (NOW + timedelta(hours=5) - timedelta(seconds=53)).isoformat()}]}]
    (lim,) = um._limits(rows, NOW)
    assert lim.too_early and lim.at_reset is None and lim.runs_out is None  # was "runs out" 6 min before reset


def test_limits_are_asked_at_most_every_15_minutes_and_a_dropped_vendor_keeps_its_reading(monkeypatch):
    calls = []
    quota = _quota(NOW)

    def run(*args):
        calls.append(args)
        return json.dumps(quota)

    monkeypatch.setattr(um, "_tokscale", run)
    monkeypatch.setattr(um, "_why", lambda ps: dict.fromkeys(ps, "rate-limited; retry in 3594s"))
    rows, why = um._quota(NOW)
    assert rows[0]["freshness"] == {"fetched_at": int(NOW.timestamp()), "stale": False} and why == {}
    um._quota(NOW + timedelta(minutes=14))
    assert len(calls) == 1  # cached
    um._quota(NOW + timedelta(minutes=14), refresh=True)
    assert len(calls) == 2  # --refresh asks anyway
    quota = [q for q in _quota(NOW) if q["provider"] != "Claude"]  # Anthropic says 429
    rows, why = um._quota(NOW + timedelta(minutes=30))
    retry = (NOW + timedelta(minutes=30, seconds=3594)).astimezone()
    assert len(calls) == 3 and why == {"Claude": f"rate-limited; retry after {retry:%H:%M}"}  # a time: no going stale
    claude = [r for r in rows if r["provider"] == "Claude"]
    kept_at = int((NOW + timedelta(minutes=14)).timestamp())  # the --refresh reading, the last that had Claude
    assert claude and claude[0]["freshness"] == {"fetched_at": kept_at, "stale": True}
    assert all(lim.cached for lim in um._limits(claude, NOW + timedelta(minutes=30)))
    rows, _ = um._quota(NOW + timedelta(hours=25))
    assert not any(r["provider"] == "Claude" for r in rows)  # past QUOTA_KEEP: gone


def test_a_cached_reading_whose_reset_has_passed_is_flagged():
    rows = [{"provider": "Claude", "freshness": {"fetched_at": int((NOW - timedelta(minutes=12)).timestamp()), "stale": False},
             "metrics": [{"label": "Session", "used_percent": 100.0, "resets_at": (NOW - timedelta(minutes=10)).isoformat()}]}]
    (lim,) = um._limits(rows, NOW)
    assert lim.reset_since and not lim.ran_out  # ko's 15-minute cache outlived the 5-hour window

def test_why_reads_tokscales_reasons(monkeypatch):
    err = "Claude: rate-limited; retry in 3594s — skipped\nOpenCode Go: key expired — skipped\n"
    monkeypatch.setattr(um.subprocess, "run", lambda *a, **k: um.subprocess.CompletedProcess(a, 0, "", err))
    assert um._why(["Claude", "Antigravity"]) == {"Claude": "rate-limited; retry in 3594s", "Antigravity": "unknown: tokscale gave no reason"}
    assert um._why([]) == {}
    monkeypatch.setattr(um.subprocess, "run", lambda *a, **k: um.subprocess.CompletedProcess(a, 1, "", ""))
    assert um._why(["Claude"]) == {"Claude": "unknown: `tokscale usage --light` exited 1"}


def test_a_reading_from_before_a_reset_that_has_passed_is_flagged():
    old = NOW - timedelta(days=2)
    rows = [{"provider": "Claude", "freshness": {"fetched_at": int(old.timestamp()), "stale": True},
             "metrics": [{"label": "Weekly", "used_percent": 100.0, "resets_at": (NOW - timedelta(days=1)).isoformat()}]}]
    (lim,) = um._limits(rows, NOW)
    assert lim.reset_since and lim.runs_out is None and lim.days_early is None and not lim.ran_out
    rows[0]["freshness"] = {"stale": True}  # cached, but no time: tokscale changed shape
    with pytest.raises(RuntimeError, match="cached"):
        um._limits(rows, NOW)


def test_a_cached_reading_paces_from_when_it_was_taken():
    rows = [{"provider": "Claude", "freshness": {"fetched_at": int((NOW - timedelta(days=1)).timestamp()), "stale": True},
             "metrics": [{"label": "Weekly", "used_percent": 10.0, "resets_at": (NOW + timedelta(days=5)).isoformat()}]}]
    (lim,) = um._limits(rows, NOW)
    assert lim.cached and round(lim.elapsed, 3) == round(1 / 7, 3)  # a day in, as of the reading


@pytest.fixture(autouse=True)
def _no_billing_calls(monkeypatch):
    """Offline: `usage()` asks every billing provider, so no test reaches Vercel or OpenRouter."""
    monkeypatch.setattr(um.billing, "PROVIDERS", [])


def _fake(monkeypatch, quota=None):
    def run(*args):
        if args[0] == "usage":
            return json.dumps(_quota(datetime.now(UTC)) if quota is None else quota)
        return json.dumps(_graph(TODAY, TODAY))  # the real clock: keep every day in this month
    monkeypatch.setattr(um, "_tokscale", run)
    monkeypatch.setattr(um, "_why", lambda ps: dict.fromkeys(ps, "rate-limited; retry in 3594s"))
    monkeypatch.setattr(um.billing, "PROVIDERS", [
        lambda: um.billing.Balance("ai-gateway", remaining=35.3, total=145.0, used=109.7),
        lambda: um.billing.Balance("openrouter", error="OPENROUTER_API_KEY not set"),
    ])


def test_cli_text(monkeypatch):
    _fake(monkeypatch)
    r = CliRunner().invoke(app, ["usage"])
    assert r.exit_code == 0, r.output
    assert "Claude · Max 20x · Weekly" in r.stdout and "days early" in r.stdout
    assert "unused: Antigravity Claude and GPT models" in r.stdout
    assert "Claude Code" in r.stdout and "$175" in r.stdout  # month total
    assert "Last 7 days" in r.stdout and "50 calls" in r.stdout  # today: five agents x 10
    assert r.stderr == ""
    assert "not in plan: Copilot Premium reqs" in r.stdout
    assert "Copilot · Individual · Chat" in r.stdout and "Premium reqs  " not in r.stdout
    assert "ai-gateway: $35.30 left" in r.stdout and "openrouter: OPENROUTER_API_KEY not set" in r.stdout


def test_a_vendor_tokscale_could_not_read_is_named(monkeypatch):
    _fake(monkeypatch, quota=[q for q in _quota(datetime.now(UTC)) if q["provider"] != "Claude"])
    r = CliRunner().invoke(app, ["usage"])
    assert r.exit_code == 0 and "no Claude limits: rate-limited; retry after " in r.stderr and "Antigravity" not in r.stderr


def test_cli_json(monkeypatch):
    _fake(monkeypatch)
    r = CliRunner().invoke(app, ["usage", "--json"])
    d = json.loads(r.stdout)
    assert d["local"]["total"] == 175.0 and d["local"]["agents"][0]["name"] == "Claude Code"
    assert d["local"]["agents"][0]["month"] == {"calls": 20, "tokens": 2000, "cost": 150.0}
    assert len(d["local"]["days"]) == 7 and d["local"]["days"][-1]["cost"] == 175.0
    assert d["local"]["days"][-1]["agents"]["Claude Code"] == {"calls": 20, "tokens": 2000, "cost": 150.0}
    weekly = d["limits"][0]
    assert weekly["ran_out"] is False and round(weekly["days_early"], 1) == 3.7
    assert weekly["left"] == 70 and round(weekly["per_day_left"], 1) == 11.7 and round(weekly["per_day_now"]) == 30
    assert d["limits"][0]["window_hours"] == 168 and d["limits"][3]["resets_at"] is None
    gw, orr = d["balances"]
    assert gw["provider"] == "ai-gateway" and gw["remaining"] == 35.3 and gw["key_capped"] is False
    assert orr["error"] == "OPENROUTER_API_KEY not set"


def test_no_bun_is_a_config_error_naming_the_fix(monkeypatch):
    monkeypatch.setattr(um.shutil, "which", lambda _: None)
    r = CliRunner().invoke(app, ["usage", "--json"])
    assert r.exit_code == 1
    err = json.loads(r.stderr)
    assert err["code"] == "config" and "brew install bun" in err["error"]


def test_a_provider_that_throws_is_its_balance_error_not_a_failure(monkeypatch):
    _fake(monkeypatch)

    def odd():
        raise TypeError("float() argument must be a string or a real number, not 'NoneType'")

    monkeypatch.setattr(um.billing, "PROVIDERS", [odd])
    d = json.loads(CliRunner().invoke(app, ["usage", "--json"]).stdout)
    assert d["limits"] and d["balances"][0]["provider"] == "odd" and d["balances"][0]["error"].startswith("TypeError")


def test_graph_is_cached_for_15_minutes_and_invalidates_on_refresh_or_new_day(monkeypatch):
    calls = []

    def run(*args):
        calls.append(args)
        return json.dumps(_graph(date(2026, 12, 1), date(2026, 12, 3)))

    monkeypatch.setattr(um, "_tokscale", run)
    today = date(2026, 12, 3)
    um._graph(NOW, today)
    um._graph(NOW + timedelta(minutes=14), today)
    assert len(calls) == 1  # cached inside 15m
    um._graph(NOW + timedelta(minutes=14), today, refresh=True)
    assert len(calls) == 2  # --refresh bypasses cache
    um._graph(NOW + timedelta(minutes=15), date(2026, 12, 4))
    assert len(calls) == 3  # new day invalidates cache
    um._graph(NOW + timedelta(minutes=31), date(2026, 12, 4))
    assert len(calls) == 4  # expired after 15m
