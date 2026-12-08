"""Coding-agent usage: subscription limits (all devices) and this Mac's token cost, via tokscale.

tokscale (github.com/junhoyeo/tokscale, run through `bunx`) does the hard parts: it reads each
agent's local logs, including Antigravity's undocumented SQLite/protobuf stores, prices them from
LiteLLM, and asks each vendor for its real quota. ko only shapes two of its JSON reports:

- `tokscale usage --json`: each vendor's own limit meters (Claude, Antigravity, Copilot…). These
  count every device and surface. It reads the vendors' saved logins (Keychain, `agy`'s token).
  Asked at most every QUOTA_TTL; the last reading is kept in ko's cache dir.
- `tokscale graph --since`: this Mac's local logs, per day and agent: calls, tokens, cost at API
  list prices. One call covers this month and the last week's trend.
  Sessions on other machines, claude.ai and cloud sessions aren't in it.
- `billing.PROVIDERS`: the pay-as-you-go balances (AI Gateway, OpenRouter), so one call answers
  "what's left" for plans and credits alike. A missing key is that balance's `error`, never a failure.

Pace is linear: used so far over the time elapsed in the window, carried to the reset.
"""

from __future__ import annotations

import calendar
import json
import re
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta

from ko import billing, dirs
from ko.config import ConfigError

# Exact pin, bumped on purpose: bunx has no lockfile, and tokscale reads the vendors' logins.
TOKSCALE = "tokscale@4.24.0"

# Both vendors meter a 5-hour window (Claude calls it "Session") and a weekly one; Claude's
# per-model meters ("Fable", "Opus") are weekly too. Other providers' windows aren't known, so
# they get no pace.
_WINDOWS = {"5h": timedelta(hours=5), "session": timedelta(hours=5)}
_WEEKLY = {"Claude", "Antigravity"}
# tokscale's --json drops a provider it can't read (expired login) without a word; these must show.
EXPECTED = ("Claude", "Antigravity")
# Vendor limits are a week's picture: ask at most every 15 minutes. tokscale's own cache is 60 s,
# and Anthropic's usage endpoint rate-limits a login that asks often (every Claude session asks too).
QUOTA_TTL = timedelta(minutes=15)
# A vendor tokscale drops (rate-limited, login expired) keeps its last reading this long, marked cached.
QUOTA_KEEP = timedelta(hours=24)

# No projection before this share of the window: 0.3% a minute into a 5-hour window "runs out"
# before the reset. 5% is 15 minutes of a 5-hour window, 8.4 hours of a week.
MIN_ELAPSED = 0.05

CLIENT_NAMES = {
    "claude": "Claude Code",
    "antigravity-extension": "Antigravity app",  # tokscale's name; the desktop app's store
    "antigravity-cli": "Antigravity CLI",
    "antigravity": "Antigravity IDE",
    "gemini": "Gemini CLI",
    "codex": "Codex",
    "opencode": "OpenCode",
}


@dataclass
class Limit:
    provider: str
    name: str  # the meter: "weekly", "5h", "Fable", "Gemini Models · weekly"
    plan: str | None
    used: float  # percent, 0-100
    resets_at: datetime | None  # None = the meter hasn't started (unused)
    window: timedelta | None
    # when the vendor reported `used`: now, or an older cached reading (tokscale's `freshness`)
    now: datetime = field(repr=False, default_factory=lambda: datetime.now(UTC))
    cached: bool = False
    # Copilot sends a plan without an allowance (Premium reqs on Individual) as 100% used, and
    # tokscale leaves its "x/y left" label empty: that reads as "not in your plan", not used up.
    no_allowance: bool = False
    # a cached reading taken before a reset that has since passed: its numbers are last window's.
    # A field, not a property: only _limits knows the real time (`now` is the reading's).
    reset_since: bool = False

    @property
    def elapsed(self) -> float | None:
        """Fraction of the window gone, 0-1; None when the window isn't known."""
        if not (self.window and self.resets_at):
            return None
        f = 1 - (self.resets_at - self.now) / self.window
        return f if 0 < f <= 1 else None

    @property
    def at_reset(self) -> float | None:
        """Percent used by the reset at the pace so far; None before MIN_ELAPSED of the window."""
        f = self.elapsed
        return self.used / f if f and f >= MIN_ELAPSED and self.used else None

    @property
    def too_early(self) -> bool:
        """In use, but too little of the window gone to project from."""
        f = self.elapsed
        return bool(self.used and not self.no_allowance and f is not None and f < MIN_ELAPSED)

    @property
    def runs_out(self) -> datetime | None:
        """When the meter hits 100% at the pace so far, if that's before the reset."""
        proj = self.at_reset
        if self.reset_since or not proj or proj < 100 or not self.resets_at or not self.window:
            return None
        start = self.resets_at - self.window
        return start + (self.now - start) * (100 / self.used)

    @property
    def days_early(self) -> float | None:
        """Days between running out and the reset: how long you'd be without it (daily windows only)."""
        out = self.runs_out
        return (self.resets_at - out) / timedelta(days=1) if out and self.resets_at and self._daily() else None

    @property
    def ran_out(self) -> bool:
        """Already at or over the limit, as of the reading (runs_out is then in the past)."""
        return not (self.no_allowance or self.reset_since) and self.used >= 100

    # Budget numbers, owned here so the table and --json consumers (jaldi's HUD) read the same values. Percent and %/day; per-day
    # only for windows of a day or more (a 5-hour meter's "per day" means nothing).
    @property
    def left(self) -> float | None:
        """Percent left; over 100% used stays negative, never clamped."""
        return None if self.no_allowance else 100 - self.used

    @property
    def days_left(self) -> float | None:
        """Days to the reset, as of the reading; an unused meter has its whole window ahead (it
        starts on first use). None once the reset has passed: the reading is stale."""
        if not self.window:
            return None
        if not self.resets_at:
            return self.window / timedelta(days=1)
        d = (self.resets_at - self.now) / timedelta(days=1)
        return d if d > 0 else None

    @property
    def even(self) -> float | None:
        """Percent used by now if spent evenly across the window."""
        f = self.elapsed
        return 100 * f if f is not None else (0.0 if self.window and not self.resets_at else None)

    def _daily(self) -> bool:
        return bool(self.window and self.window >= timedelta(days=1))

    @property
    def per_day_left(self) -> float | None:
        """Percent a day that lasts until the reset."""
        d = self.days_left
        return self.left / d if self._daily() and d and self.left is not None else None

    @property
    def per_day_now(self) -> float | None:
        """Percent a day spent so far this window."""
        f = self.elapsed
        return self.used / (f * self.window / timedelta(days=1)) if self._daily() and f and f >= MIN_ELAPSED else None


_TOKEN_KINDS = ("input", "output", "cacheRead", "cacheWrite", "reasoning")  # sums to tokscale's day total
TREND_DAYS = 7


@dataclass
class Tally:
    """Model calls, tokens (mostly cache reads: each call re-reads its context) and API-price cost."""

    calls: int = 0
    tokens: int = 0
    cost: float = 0.0

    def add(self, c: dict) -> None:
        self.calls += int(c.get("messages") or 0)
        self.tokens += sum(int((c.get("tokens") or {}).get(k) or 0) for k in _TOKEN_KINDS)
        self.cost += float(c.get("cost") or 0)


@dataclass
class Day:
    date: date
    total: Tally = field(default_factory=Tally)
    agents: dict[str, Tally] = field(default_factory=dict)  # display name -> that agent's share


@dataclass
class AgentCost:
    client: str  # tokscale's id
    name: str
    today: Tally = field(default_factory=Tally)
    month: Tally = field(default_factory=Tally)


@dataclass
class Usage:
    limits: list[Limit]
    agents: list[AgentCost]
    days_back: list[Day]  # the last TREND_DAYS days, oldest first
    month_start: date
    today: date
    missing: list[str]  # EXPECTED providers with no meters (tokscale's --json drops them silently)
    missing_why: dict[str, str] = field(default_factory=dict)  # each missing provider -> tokscale's reason
    kept_why: dict[str, str] = field(default_factory=dict)  # showing its last reading -> why no fresh one
    balances: list[billing.Balance] = field(default_factory=list)  # credits left, beside the plans

    @property
    def days(self) -> int:
        return (self.today - self.month_start).days + 1

    @property
    def days_in_month(self) -> int:
        return calendar.monthrange(self.today.year, self.today.month)[1]

    @property
    def month_total(self) -> float:
        return sum(a.month.cost for a in self.agents)

    @property
    def per_day(self) -> float:
        """Month cost over days so far, today counted whole: reads low early in the day."""
        return self.month_total / self.days

    @property
    def month_pace(self) -> float:
        return self.per_day * self.days_in_month


def _tokscale(*args: str) -> str:
    if not shutil.which("bunx"):
        raise ConfigError("ko usage runs tokscale through bunx, which isn't installed — brew install bun")
    p = subprocess.run(["bunx", TOKSCALE, *args], check=False, capture_output=True, text=True, timeout=300)
    if p.returncode:
        raise RuntimeError(f"tokscale {' '.join(args)} failed ({p.returncode}): {p.stderr.strip()[-300:]}")
    return p.stdout


def _json(out: str, what: str):
    try:
        return json.loads(out)
    except ValueError:
        raise RuntimeError(f"tokscale {what} didn't return JSON: {out[:200]}") from None


def _when(s: str | None) -> datetime | None:
    """A reset time; the Unix epoch (tokscale's 'never started') and blanks are None."""
    if not s:
        return None
    d = datetime.fromisoformat(s)
    if d.tzinfo is None:  # a bare date (Copilot's monthly reset): local midnight
        d = d.astimezone()
    return None if d.year < 2000 else d


def _limits(rows: list[dict], now: datetime) -> list[Limit]:
    out = []
    for p in rows:
        provider = p.get("provider") or "?"
        account = (p.get("account") or {}).get("label")
        fresh = p.get("freshness") or {}
        if fresh.get("stale") and not isinstance(fresh.get("fetched_at"), int | float):
            raise RuntimeError(f"tokscale's {provider} reading is cached but says nothing of when it was taken: {fresh}")
        at = fresh.get("fetched_at")
        seen = datetime.fromtimestamp(at, UTC) if isinstance(at, int | float) else now  # pace from the reading
        for m in p.get("metrics") or []:
            label = m.get("label") or "?"
            window = _WINDOWS.get(label.lower()) or (timedelta(days=7) if provider in _WEEKLY else None)
            resets_at = _when(m.get("resets_at"))
            out.append(Limit(
                provider=provider,
                name=f"{account} · {label}" if account else label,
                plan=p.get("plan"),
                used=float(m.get("used_percent") or 0),
                resets_at=resets_at,
                window=window,
                now=seen,
                cached=bool(fresh.get("stale")),
                reset_since=bool(resets_at and resets_at <= now),  # any older reading: tokscale's or ko's cache
                no_allowance=provider == "Copilot" and float(m.get("used_percent") or 0) >= 100
                and not m.get("remaining_label"),
            ))
    return out


def _why(providers: list[str]) -> dict[str, str]:
    """tokscale's reason a provider has no meters. Only its text view prints them (on stderr):
    "Claude: rate-limited; retry in 3594s — skipped". A second fetch, so it only runs when one is
    missing; Claude's 429 backoff stops it asking Anthropic again, other failures do re-ask."""
    if not providers:
        return {}
    try:
        p = subprocess.run(["bunx", TOKSCALE, "usage", "--light"], check=False, capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as e:
        return dict.fromkeys(providers, f"unknown: `tokscale usage --light` failed ({e})")
    out = {}
    for line in p.stderr.splitlines():
        name, _, msg = line.partition(": ")
        if name in providers and msg:
            out[name] = msg.removesuffix(" — skipped")
    none = f"unknown: `tokscale usage --light` exited {p.returncode}" if p.returncode else "unknown: tokscale gave no reason"
    return {pr: out.get(pr, none) for pr in providers}


def _retry_at(why: dict[str, str], now: datetime) -> dict[str, str]:
    """tokscale's "retry in 3594s" as a clock time, so a cached reason doesn't go stale."""
    def at(m: re.Match) -> str:
        return f"retry after {(now + timedelta(seconds=int(m[1]))).astimezone():%H:%M}"

    return {p: re.sub(r"retry in (\d+)s", at, w) for p, w in why.items()}


def _quota(now: datetime, refresh: bool = False) -> tuple[list[dict], dict[str, str]]:
    """tokscale's vendor limits, asked at most once per QUOTA_TTL (cached in ko's cache dir). Every
    row is stamped with when it was read; a vendor the new reading drops keeps its last rows, marked
    stale, for QUOTA_KEEP. Returns the rows and tokscale's reason for each vendor it dropped."""
    path = dirs.cache_dir() / "usage" / "quota.json"
    try:
        cached = json.loads(path.read_text())
    except (OSError, ValueError):
        cached = {}
    if not isinstance(cached, dict) or not isinstance(cached.get("rows"), list):
        cached = {}  # hand-edited or old shape: start over
    t = int(now.timestamp())
    if cached and not refresh and 0 <= t - cached.get("at", 0) < QUOTA_TTL.total_seconds():
        return cached["rows"], cached.get("why") or {}
    rows = _json(_tokscale("usage", "--json"), "usage")
    if not isinstance(rows, list):
        raise RuntimeError("tokscale's JSON changed shape: usage wants a list")  # noqa: TRY004 — upstream data, not our bug
    for r in rows:
        r["freshness"] = r.get("freshness") or {"fetched_at": t, "stale": False}
    dropped = [p for p in EXPECTED if not any(r.get("provider") == p for r in rows)]
    why = _retry_at(_why(dropped), now)
    for r in cached.get("rows") or []:
        at = (r.get("freshness") or {}).get("fetched_at") or 0
        if r.get("provider") in dropped and t - at < QUOTA_KEEP.total_seconds():
            rows.append({**r, "freshness": {"fetched_at": at, "stale": True}})
    dirs.write_atomic(path, json.dumps({"at": t, "rows": rows, "why": why}))
    return rows, why


def _since(today: date) -> date:
    """One graph call covers the month and the trend: whichever starts earlier."""
    return min(today.replace(day=1), today - timedelta(days=TREND_DAYS - 1))


def _graph(now: datetime, today: date, refresh: bool = False) -> dict:
    """tokscale's local-log daily breakdown, cached for QUOTA_TTL (keyed on `today` so crossing
    midnight never serves yesterday's bucket as today)."""
    path = dirs.cache_dir() / "usage" / "graph.json"
    day_key = today.isoformat()
    try:
        cached = json.loads(path.read_text())
    except (OSError, ValueError):
        cached = {}
    t = int(now.timestamp())
    if (
        isinstance(cached, dict)
        and isinstance(cached.get("graph"), dict)
        and not refresh
        and cached.get("today") == day_key
        and 0 <= t - cached.get("at", 0) < QUOTA_TTL.total_seconds()
    ):
        return cached["graph"]
    graph = _json(_tokscale("graph", "--since", _since(today).isoformat(), "--no-spinner"), "graph")
    if not isinstance(graph, dict):
        raise RuntimeError("tokscale's JSON changed shape: graph wants an object")  # noqa: TRY004 — upstream data, not our bug
    dirs.write_atomic(path, json.dumps({"at": t, "today": day_key, "graph": graph}))
    return graph


def _tally(graph: dict, today: date) -> tuple[list[AgentCost], list[Day]]:
    """Per agent, today and this month; per day, the last TREND_DAYS (a day with no use is zero)."""
    month_start = today.replace(day=1)
    trend = {today - timedelta(days=i): Day(today - timedelta(days=i)) for i in range(TREND_DAYS)}
    agents: dict[str, AgentCost] = {}
    for day in graph.get("contributions") or []:
        d = date.fromisoformat(day["date"])
        for c in day.get("clients") or []:
            cid = c.get("client") or "?"
            if d in trend:
                trend[d].total.add(c)
                trend[d].agents.setdefault(CLIENT_NAMES.get(cid, cid), Tally()).add(c)
            if d >= month_start:
                a = agents.setdefault(cid, AgentCost(cid, CLIENT_NAMES.get(cid, cid)))
                a.month.add(c)
                if d == today:
                    a.today.add(c)
    rows = sorted((a for a in agents.values() if a.month.cost or a.month.calls), key=lambda a: -a.month.cost)
    return rows, [trend[d] for d in sorted(trend)]


def _balance(fn, future) -> billing.Balance:
    """A provider's answer; one that throws past billing's own excepts (an odd response shape)
    is that balance's error, so a broken billing API never costs the limits."""
    try:
        return future.result()
    except Exception as e:  # any provider failure is shown, not raised
        return billing.Balance(fn.__name__, error=f"{type(e).__name__}: {e}")


def usage(refresh: bool = False) -> Usage:
    """Limits, this month's local cost and the credit balances; every call runs side by side.
    `refresh` skips the 15-minute cache on both limits and local usage."""
    today = datetime.now().date()  # once: a run that crosses midnight keeps one "today"; tokscale buckets days in local time
    started = datetime.now(UTC)
    with ThreadPoolExecutor(2 + len(billing.PROVIDERS)) as pool:
        q = pool.submit(_quota, started, refresh)
        g = pool.submit(_graph, started, today, refresh)
        b = [(fn, pool.submit(fn)) for fn in billing.PROVIDERS]
        (rows, why), graph = q.result(), g.result()
        balances = [_balance(fn, f) for fn, f in b]
    now = datetime.now(UTC)
    limits = _limits(rows, now)
    agents, days_back = _tally(graph, today)
    missing = [p for p in EXPECTED if not any(lim.provider == p for lim in limits)]
    return Usage(
        limits=limits,
        agents=agents,
        days_back=days_back,
        month_start=today.replace(day=1),
        today=today,
        missing=missing,
        missing_why={p: why.get(p, "unknown: tokscale gave no meters") for p in missing},
        kept_why={p: w for p, w in why.items() if p not in missing},
        balances=balances,
    )
