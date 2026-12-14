"""Flights: one flight's status card, an airport's board, the flights between two places.

Source: Exa's flight library (`EXA_API_KEY`, $0.001 a page, live within a minute). Each flight,
board and route has one page on exa.ai, rendered from Exa's flight data by a fixed template (no
LLM), fetched through Exa's contents API. The status card maps that page into `Flight`, the
same shape OAG fills, so `--json` doesn't change with the source; any line that doesn't parse
is an error, never a guess. Board and trip rows keep Exa's own column names and values.

Fallback for the status card only: OAG Flight Info (`OAG_FLIGHT_INFO_KEY`, free tier 1,000 calls
a month), used when Exa fails and the key is set, never when Exa says there's no such flight.
OAG returns codes only, so airport names, cities and IANA zones come from the `airportsdata`
package (offline), and the airline name from one OAG Master Data call per carrier
(`OAG_MASTER_DATA_KEY`, optional, cached for good). OAG responses are cached on disk briefly so
a poller can't burn the monthly quota. Design: docs/flight.md.
"""

from __future__ import annotations

import json
import re
import sys
import time
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta, timezone
from functools import lru_cache

from . import config, dirs

OAG = "https://api.oag.com"
_KEY_HINT = "Free tier at https://developers.oag.com (Flight Info API, 1,000 calls a month)."
_MASTER_HINT = "Optional, for airline names: OAG Master Data API at https://developers.oag.com."
LIVE_TTL = 5 * 60  # query window touches today: status moves
FAR_TTL = 6 * 3600  # schedule only
ARRIVED_GRACE = timedelta(minutes=30)  # a flight that just landed still answers "the next one"

# OAG statusDetails.state -> ko status (https://knowledge.oag.com/docs/status-direct-data-fields-explained)
STATES = {
    "Scheduled": "scheduled",
    "OutGate": "departed",
    "InAir": "in_air",
    "Landed": "landed",
    "InGate": "arrived",
    "Canceled": "cancelled",
    "Diverted": "diverted",
}

# ICAO = 3 letters; IATA = 2 characters with at least one letter (9W, U2)
_CODE = re.compile(r"^([A-Z]{3}|[A-Z][A-Z0-9]|[0-9][A-Z])(\d{1,4})([A-Z]?)$")


class FlightError(config.KoError):
    """Exa or OAG refused or failed: one clean line for the CLI, exit code `upstream`."""

    def __init__(self, msg: str):
        super().__init__(msg, code="upstream")


@dataclass
class Airport:
    iata: str
    name: str | None = None
    city: str | None = None
    tz: str | None = None


@dataclass
class Stop:
    """One end of a leg. Times are gate times, ISO 8601 with the airport's offset."""

    airport: Airport
    terminal: str | None = None
    gate: str | None = None
    scheduled: str | None = None
    estimated: str | None = None
    actual: str | None = None
    delay_min: int | None = None
    baggage: str | None = None


@dataclass
class Leg:
    departure: Stop
    arrival: Stop
    status: str
    duration_min: int | None = None
    aircraft: str | None = None
    diverted_to: str | None = None


@dataclass
class Airline:
    iata: str
    name: str | None = None


@dataclass
class Flight:
    """One flight, every leg. `legs` is the one place for times, gates and the baggage belt."""

    flight: str  # as asked; a codeshare (QF8414) names its operating flight in `operated_by`
    airline: Airline  # Exa: the airline that flies it (EK for QF8414); OAG: the carrier asked for
    operated_by: str | None
    date: str  # origin's local departure date
    status: str  # the leg under way or next; cancelled if any leg is
    delay_min: int | None  # the lateness that matters now: the last leg's arrival, else the first departure
    duration_min: int | None  # first departure to last arrival, scheduled
    aircraft: str | None
    diverted_to: str | None
    legs: list[Leg] = field(default_factory=list)
    codeshares: list[str] = field(default_factory=list)  # the numbers it's also sold as (Exa)
    source: str = "exa"
    fetched_at: str = ""


def _span(legs: list[Leg]) -> int | None:
    """Scheduled minutes from the first departure to the last arrival."""
    dep, arr = legs[0].departure.scheduled, legs[-1].arrival.scheduled
    if not (dep and arr):
        return None
    return round((datetime.fromisoformat(arr) - datetime.fromisoformat(dep)).total_seconds() / 60)


def _delay(legs: list[Leg]) -> int | None:
    return next((s.delay_min for s in (legs[-1].arrival, legs[0].departure) if s.delay_min is not None), None)


# --- input ---


def parse_code(code: str) -> tuple[str, int, str]:
    """'EK604' / 'ek 604' / 'UAE604' / 'BA1A' -> (carrier, number, suffix). ValueError if not a flight."""
    m = _CODE.match(re.sub(r"\s+", "", code).upper())
    if not m:
        raise ValueError(f"'{code}' isn't a flight number (expected e.g. EK604 or UAE604)")
    return m[1], int(m[2]), m[3]


def parse_date(text: str, today: date) -> date:
    """YYYY-MM-DD, today, tomorrow or yesterday. ValueError otherwise."""
    words = {"today": 0, "tomorrow": 1, "yesterday": -1}
    if text.lower() in words:
        return today + timedelta(days=words[text.lower()])
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise ValueError(f"'{text}' isn't a date (YYYY-MM-DD, today, tomorrow or yesterday)") from None


# --- OAG calls ---


def _get(path: str, params: dict, key: str, timeout: float = 20) -> dict:
    import httpx2 as httpx

    try:
        r = httpx.get(f"{OAG}{path}", params=params, headers={"Subscription-Key": key}, timeout=timeout)
    except httpx.HTTPError as e:
        raise FlightError(f"OAG unreachable: {e}") from None
    if r.status_code == 200:
        return r.json()
    try:
        msg = r.json().get("message") or r.text
    except ValueError:
        msg = r.text
    msg = " ".join(str(msg).split())[:200]
    if r.status_code == 401:
        raise FlightError(f"OAG rejected the key (401): {msg}")
    if r.status_code in (403, 429):
        raise FlightError(f"OAG quota or rate limit hit ({r.status_code}): {msg}")
    raise FlightError(f"OAG error {r.status_code}: {msg}")


def _instances(carrier: str, number: int, start: date, end: date, now: datetime) -> tuple[dict, str]:
    """Raw OAG response for departures start..end (local dates), via a short disk cache.
    Returns (response, fetched_at)."""
    path = dirs.cache_dir() / "flight" / f"{carrier}{number}_{start}_{end}.json"
    today = now.date()
    ttl = LIVE_TTL if start <= today + timedelta(days=1) and end >= today - timedelta(days=1) else FAR_TTL
    if path.exists() and time.time() - path.stat().st_mtime < ttl:
        try:
            cached = json.loads(path.read_text())
            return cached["response"], cached["fetched_at"]
        except (ValueError, KeyError):
            pass  # a bad cache file is just a miss
    key = config.require_key("OAG_FLIGHT_INFO_KEY", _KEY_HINT)
    params = {
        "version": "v2",
        "CarrierCode": carrier,
        "FlightNumber": number,
        "DepartureDateTime": f"{start}/{end}",
        "CodeType": "IATA,ICAO",
        "Content": "Status",
        "Limit": 10,  # free-tier maximum
    }
    response = _get("/flight-instances/", params, key)
    fetched_at = _iso_utc(now)
    dirs.write_atomic(path, json.dumps({"response": response, "fetched_at": fetched_at}))
    return response, fetched_at


def airline_name(code: str) -> str | None:
    """Carrier name from OAG Master Data, cached for good; None without the optional key."""
    path = dirs.cache_dir() / "flight" / "carriers.json"
    try:
        names = json.loads(path.read_text())
    except (OSError, ValueError):
        names = {}
    if code in names:
        return _name_case(names[code]) or None
    try:
        key = config.require_key("OAG_MASTER_DATA_KEY", _MASTER_HINT)
    except config.MissingKeyError:
        return None
    try:
        params = {"version": "v1", "CarrierCode": code, "CodeType": "IATA,ICAO", "Limit": 1}  # free tier: 1
        data = _get("/carriers", params, key, timeout=5)  # optional: don't hold the card up
    except FlightError as e:
        print(f"airline name unavailable: {e}", file=sys.stderr)
        return None
    rows = data.get("data") or []
    names[code] = (rows[0].get("name") or "") if rows else ""  # raw; "" = unknown, don't ask again
    dirs.write_atomic(path, json.dumps(names, indent=1, sort_keys=True))
    return _name_case(names[code]) or None


def _name_case(raw: str) -> str:
    """OAG names are upper case: 'EMIRATES' -> 'Emirates', 'JET2.COM' -> 'Jet2.com'; a word with
    no vowel is an acronym and stays ('KLM ROYAL DUTCH AIRLINES' -> 'KLM Royal Dutch Airlines')."""
    return " ".join(w if not set(w.lower()) & set("aeiou") else w.capitalize() for w in raw.split())


# --- mapping ---


@lru_cache
def _airports() -> dict:
    import airportsdata

    return airportsdata.load("IATA")


def airport(code: str | None) -> Airport:
    """Name, city and zone for an IATA code; unknown code -> nulls, not an error."""
    row = _airports().get(code or "") or {}
    return Airport(iata=code or "", name=row.get("name"), city=row.get("city"), tz=row.get("tz"))


def _iso_utc(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _scheduled(end: dict) -> datetime | None:
    """OAG gives schedule as separate local and UTC date + time; the offset is their difference."""
    try:
        local = datetime.fromisoformat(f"{end['date']['local']}T{end['time']['local']}")
        utc = datetime.fromisoformat(f"{end['date']['utc']}T{end['time']['utc']}")
    except (KeyError, TypeError, ValueError):
        return None
    return local.replace(tzinfo=timezone(local - utc))


def _stamp(t: dict | None) -> datetime | None:
    """An OAG `{local, utc}` stamp -> aware datetime in local time; None if absent or offset-less."""
    try:
        dt = datetime.fromisoformat(t["local"]) if t and t.get("local") else None
    except ValueError:
        return None
    return dt if dt and dt.tzinfo else None


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None


def _stop(sched_end: dict, status_end: dict, est_key: str) -> Stop:
    scheduled = _scheduled(sched_end)
    estimated = _stamp((status_end.get("estimatedTime") or {}).get(est_key))
    actual = _stamp((status_end.get("actualTime") or {}).get(est_key))
    best = actual or estimated
    delay = round((best - scheduled).total_seconds() / 60) if best and scheduled else None
    return Stop(
        airport=airport((sched_end.get("airport") or {}).get("iata")),
        terminal=status_end.get("actualTerminal") or sched_end.get("terminal") or None,
        gate=status_end.get("gate") or None,
        scheduled=_iso(scheduled),
        estimated=_iso(estimated),
        actual=_iso(actual),
        delay_min=delay,
        baggage=status_end.get("baggage") or None,
    )


def _leg(row: dict) -> Leg:
    details = row.get("statusDetails") or []
    status = max(details, key=lambda d: d.get("updatedAt") or "") if details else {}
    state = status.get("state")
    equipment = ((status.get("equipment") or {}).get("actualAircraftType") or {}).get("iata")
    return Leg(
        departure=_stop(row.get("departure") or {}, status.get("departure") or {}, "outGate"),
        arrival=_stop(row.get("arrival") or {}, status.get("arrival") or {}, "inGate"),
        # an unknown OAG state is passed through lowercased, not hidden
        status=STATES.get(state, state.lower()) if state else "scheduled",
        duration_min=row.get("elapsedTime"),
        aircraft=equipment or (row.get("aircraftType") or {}).get("iata"),
        diverted_to=(status.get("diversionAirport") or {}).get("iata") or None,
    )


def _journeys(rows: list[dict]) -> list[list[dict]]:
    """Group OAG rows into journeys: a multi-leg flight is consecutive rows, sequenceNumber 1, 2, ..."""
    def dep_utc(r):
        s = _scheduled(r.get("departure") or {})
        return s.astimezone(UTC) if s else datetime.max.replace(tzinfo=UTC)

    out: list[list[dict]] = []
    for r in sorted(rows, key=dep_utc):
        seq = r.get("sequenceNumber") or 1
        if out and seq > (out[-1][-1].get("sequenceNumber") or 1):
            out[-1].append(r)
        else:
            out.append([r])
    return out


def _flight(rows: list[dict], fetched_at: str, name: str | None) -> Flight:
    legs = [_leg(r) for r in rows]
    first, last = rows[0], rows[-1]
    carrier = first.get("carrier") or {}
    code = carrier.get("iata") or carrier.get("icao") or ""
    op = (first.get("codeshare") or {}).get("operatingFlight") or {}
    operated_by = f"{op['code']}{op.get('serviceNumber', '')}{op.get('suffix') or ''}" if op.get("code") else None
    statuses = [leg.status for leg in legs]
    if "cancelled" in statuses:
        status = "cancelled"
    else:  # the first leg still under way or to come; all done -> the last leg's
        status = next((s for s in statuses if s not in ("arrived",)), statuses[-1])
    span = _span(legs)
    return Flight(
        flight=f"{code}{first.get('flightNumber')}{first.get('serviceSuffix') or ''}",
        airline=Airline(iata=code, name=name),
        operated_by=operated_by,
        date=((first.get("departure") or {}).get("date") or {}).get("local", ""),
        status=status,
        delay_min=_delay(legs),
        duration_min=span if len(legs) > 1 else (last.get("elapsedTime") or span),
        aircraft=legs[0].aircraft,
        diverted_to=next((leg.diverted_to for leg in legs if leg.diverted_to), None),
        legs=legs,
        source="oag",
        fetched_at=fetched_at,
    )


def _arrives(journey: list[dict]) -> datetime | None:
    leg = _leg(journey[-1]).arrival
    best = leg.actual or leg.estimated or leg.scheduled
    return datetime.fromisoformat(best) if best else None


def pick(journeys: list[list[dict]], on: date | None, now: datetime) -> list[dict] | None:
    """The journey a flight card means: the one departing on `on` (origin-local), or with no
    date, the next one not yet arrived (30 min grace), else the latest."""
    if on is not None:
        day = on.isoformat()
        return next((j for j in journeys if ((j[0].get("departure") or {}).get("date") or {}).get("local") == day), None)
    for j in journeys:
        arrives = _arrives(j)
        if arrives is None or arrives + ARRIVED_GRACE > now:
            return j
    return journeys[-1] if journeys else None


def _oag_lookup(code: str, on: date | None = None, now: datetime | None = None) -> Flight | None:
    """OAG's answer: None if it has no such flight in the window. Raises FlightError / MissingKeyError."""
    carrier, number, suffix = parse_code(code)
    now = now or datetime.now(UTC)
    anchor = on or now.astimezone().date()
    # one call: the day before (late flights, zones ahead of ours) through the day after (next leg)
    response, fetched_at = _instances(carrier, number, anchor - timedelta(days=1), anchor + timedelta(days=1), now)
    rows = [r for r in response.get("data") or [] if (r.get("serviceSuffix") or "") == suffix]
    chosen = pick(_journeys(rows), on, now)
    if chosen is None:
        return None
    first = chosen[0].get("carrier") or {}
    return _flight(chosen, fetched_at, airline_name(first.get("iata") or first.get("icao") or carrier))


# --- Exa: the default source ---

EXA = "https://exa.ai/library/flights"
NOT_FOUND = "ENTITY_NOT_FOUND"  # Exa's tag for a flight, airport or date it has no page for
DEFAULT_HOURS = 3  # a board with no --from: from 30 min ago, this many hours ahead
spent = 0.0  # dollars Exa charged this process, for the CLI's cost note
_last_url = ""  # the page being read, for _layout's message


def _page(url: str) -> str | None:
    """One Exa library page as markdown; None when Exa has no such flight, airport or day."""
    global spent, _last_url
    from . import exa as exa_mod

    _last_url = url
    try:
        got = exa_mod.get_contents([url])
    except (config.MissingKeyError, TypeError, AttributeError, NameError, ImportError):
        raise  # an unset key or our own bug, never "Exa failed" (and never a quiet OAG fallback)
    except Exception as e:  # the SDK raises its own types and plain ValueErrors
        raise FlightError(f"Exa failed: {e}") from None
    spent += exa_mod.last_cost or 0
    bad = next((st for st in got.statuses if st.status != "success"), None)
    if bad and bad.error == NOT_FOUND:
        return None
    text = next(iter(got.texts.values()), "")
    if bad or not text.strip():
        raise FlightError(f"Exa couldn't get {url}: {(bad.error or bad.status) if bad else 'empty page'}")
    return text


def _layout(what: str) -> FlightError:
    return FlightError(f"Exa's flight page has changed ({what}); `ko exa get '{_last_url}'` shows it as is")


@dataclass
class _Section:
    title: str
    level: int
    lines: list[str] = field(default_factory=list)
    children: list[_Section] = field(default_factory=list)


def _sections(md: str) -> _Section:
    """Markdown → heading tree. Lines under a heading (before the next) are its `lines`."""
    root = _Section("", 0)
    stack = [root]
    for line in md.splitlines():
        if m := re.match(r"^(#{1,6})\s+(.*)$", line):
            sec = _Section(m[2].strip(), len(m[1]))
            while stack[-1].level >= sec.level:
                stack.pop()
            stack[-1].children.append(sec)
            stack.append(sec)
        else:
            stack[-1].lines.append(line)
    return root


def _top(md: str, expect: str) -> _Section:
    root = _sections(md)
    top = next((c for c in root.children if c.level == 1), None)
    if top is None or expect not in top.title:
        raise _layout(f"no '# … {expect}' title")
    return top


def _fields(lines: list[str]) -> dict[str, str]:
    """`- Key: Value` bullets → {Key: Value}, as Exa wrote them."""
    return {m[1].strip(): m[2].strip() for ln in lines if (m := re.match(r"^\s*-\s+([^:]+):\s*(.*)$", ln))}


def _snake(label: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", label.lower()).strip("_")


def _rows(lines: list[str]) -> list[dict[str, str]]:
    """A markdown table → rows keyed by its header, snake_cased ('Terminal / Gate' →
    'terminal_gate'); values as Exa wrote them, plus a header's '(UTC+11)'."""
    table = [ln.strip() for ln in lines if ln.strip().startswith("|")]
    if len(table) < 2:
        return []
    cells = [[c.strip() for c in ln.strip("|").split("|")] for ln in table]
    # 'Departs (UTC+11)': the zone moves into each value, so the key doesn't change with it
    zones = [m[1] if (m := re.search(r"\((UTC[^)]*)\)\s*$", h)) else None for h in cells[0]]
    head = [_snake(re.sub(r"\s*\(UTC[^)]*\)\s*$", "", h)) for h in cells[0]]
    return [
        {k: f"{v} {z}" if z and v else v for k, v, z in zip(head, row, zones, strict=True)}
        for row in cells[2:] if len(row) == len(head)
    ]


def _summary(top: _Section) -> str:
    return " ".join(ln.strip() for ln in top.lines if ln.strip() and not ln.strip().startswith(("|", "-")))


_EXA_TIME = re.compile(r"^\w{3}, (\w{3}) (\d{1,2}), (\d{4}) at (\d{1,2}):(\d{2}) UTC(?:([+-])(\d{1,2})(?::(\d{2}))?)?$")


def _time(text: str | None) -> datetime | None:
    """'Thu, Dec 10, 2026 at 02:04 UTC+4' → aware datetime (that airport's offset)."""
    if not text:
        return None
    m = _EXA_TIME.match(text)
    if not m:
        raise _layout(f"time '{text}'")
    mon, day, year, hh, mm, sign, oh, om = m.groups()
    offset = timedelta(hours=int(oh or 0), minutes=int(om or 0)) * (-1 if sign == "-" else 1)
    try:
        d = datetime.strptime(f"{mon} {day} {year}", "%b %d %Y")
    except ValueError:
        raise _layout(f"time '{text}'") from None
    return d.replace(hour=int(hh), minute=int(mm), tzinfo=timezone(offset))


def _minutes(text: str | None) -> int | None:
    """'14h 40m' / '45m' → 880 / 45."""
    m = re.match(r"^(?:(\d+)h)?\s*(?:(\d+)m)?$", (text or "").strip())
    return int(m[1] or 0) * 60 + int(m[2] or 0) if m and (m[1] or m[2]) else None


def _exa_stop(f: dict[str, str]) -> Stop:
    m = re.search(r"\(([A-Z0-9]{3})\)$", f.get("Airport", ""))
    if not m:
        raise _layout(f"airport '{f.get('Airport')}'")
    place = airport(m[1])
    place.name = place.name or f["Airport"][: m.start()].strip()
    scheduled, estimated, actual = (_time(f.get(k)) for k in ("Scheduled", "Estimated", "Actual"))
    best = actual or estimated
    return Stop(
        airport=place,
        terminal=f.get("Terminal"),
        gate=f.get("Gate"),
        scheduled=_iso(scheduled),
        estimated=_iso(estimated),
        actual=_iso(actual),
        delay_min=round((best - scheduled).total_seconds() / 60) if best and scheduled else None,
        baggage=f.get("Baggage claim"),
    )


def _exa_leg(sec: _Section) -> tuple[Leg, dict[str, str]]:
    kids = {c.title.lower(): _fields(c.lines) for c in sec.children}
    if not {"departure", "arrival", "details"} <= kids.keys():
        raise _layout(f"'{sec.title}' lacks Departure/Arrival/Details")
    d = kids["details"]
    status = (d.get("Status") or "scheduled").lower().replace(" ", "_").replace("canceled", "cancelled")
    diverted = next((v for k, v in d.items() if "divert" in k.lower()), None)
    if diverted and (m := re.search(r"\(([A-Z0-9]{3})\)", diverted)):
        diverted = m[1]
    leg = Leg(
        departure=_exa_stop(kids["departure"]),
        arrival=_exa_stop(kids["arrival"]),
        status=status,
        duration_min=_minutes(d.get("Scheduled duration")),
        aircraft=d.get("Aircraft type (IATA)"),
        diverted_to=diverted,
    )
    return leg, d


def _exa_flight(md: str, asked: str, now: datetime) -> Flight:
    """An Exa flight-status page → Flight. One leg: Departure/Arrival/Details under the title;
    several: one '## SYD to SIN, …' section per leg with those three under it."""
    top = _top(md, "Flight Status")
    titles = {c.title.lower() for c in top.children}
    leg_secs = [top] if "departure" in titles else [c for c in top.children if c.children]
    if not leg_secs:
        raise _layout("no legs")
    pairs = [_exa_leg(sec) for sec in leg_secs]
    legs = [leg for leg, _ in pairs]
    details = pairs[0][1]
    code = top.title.split()[0]  # the operating flight: QF8414 → 'EK414 Flight Status'
    done = ("landed", "arrived")
    statuses = [leg.status for leg in legs]
    status = "cancelled" if "cancelled" in statuses else next((s for s in statuses if s not in done), statuses[-1])
    carrier = re.match(r"^[A-Z0-9]{2,3}?(?=\d)", code)
    return Flight(
        flight=asked,
        airline=Airline(iata=carrier[0] if carrier else code, name=details.get("Airline")),
        operated_by=code if asked != code else None,
        date=(legs[0].departure.scheduled or "")[:10],
        status=status,
        delay_min=_delay(legs),
        duration_min=legs[0].duration_min if len(legs) == 1 else _span(legs),
        aircraft=legs[0].aircraft,
        diverted_to=next((leg.diverted_to for leg in legs if leg.diverted_to), None),
        legs=legs,
        source="exa",
        fetched_at=_iso_utc(now),
        codeshares=[c.replace(" ", "") for c in (details.get("Codeshares") or "").split(",") if c.strip()],
    )


def _exa_lookup(code: str, on: date | None, now: datetime) -> Flight | None:
    carrier, number, suffix = parse_code(code)
    ident = f"{carrier}{number}{suffix}"
    if on is None:
        # `next=true` is the leg in progress or next; its day's page has every leg of the trip
        md = _page(f"{EXA}/flight/{ident}?next=true")
        if md and (m := re.search(r"\| (\w{3}, \w{3} \d{1,2}, \d{4})\s*$", md.splitlines()[0])):
            try:
                day = datetime.strptime(m[1], "%a, %b %d, %Y").date()
            except ValueError:
                raise _layout(f"date '{m[1]}'") from None
            md = _page(f"{EXA}/flight/{ident}?date={day}") or md
    else:
        md = _page(f"{EXA}/flight/{ident}?date={on}")
    return _exa_flight(md, ident, now) if md else None


def lookup(code: str, on: date | None = None, now: datetime | None = None) -> Flight | None:
    """Status of one flight. `on` = origin-local departure date; None = the current or next one.
    None when there's no such flight. Exa first; OAG only when Exa fails and its key is set."""
    now = now or datetime.now(UTC)
    try:
        return _exa_lookup(code, on, now)
    except (FlightError, config.MissingKeyError) as e:
        if not config.key_source("OAG_FLIGHT_INFO_KEY"):
            raise
        print(f"[flight] {e}; asking OAG", file=sys.stderr)
        return _oag_lookup(code, on, now)


_AIRPORTS = re.compile(r"^[A-Z]{3}(,[A-Z]{3})*$")


def parse_airports(text: str) -> str:
    """'syd' / 'SYD,WSI' → 'SYD,WSI'. ValueError if not IATA airport codes."""
    codes = text.upper().replace(" ", "")
    if not _AIRPORTS.match(codes):
        raise ValueError(f"'{text}' isn't an airport code (IATA, e.g. SYD, or several: SYD,WSI)")
    return codes


def parse_hours(text: str) -> tuple[int, int]:
    """'7-10' / '7' (three hours) / '18:30-21' → minutes after local midnight. ValueError if not."""
    def minute(t: str) -> int:
        m = re.match(r"^(\d{1,2})(?::(\d{2}))?$", t.strip())
        if not m or int(m[1]) > 24 or int(m[2] or 0) > 59 or (int(m[1]) == 24 and int(m[2] or 0)):
            raise ValueError(f"'{text}' isn't hours (e.g. 7-10, 7, 18:30-21)")
        return int(m[1]) * 60 + int(m[2] or 0)

    start, dash, end = text.partition("-")
    if dash and not end:
        raise ValueError(f"'{text}' isn't hours (e.g. 7-10, 7, 18:30-21)")
    a = minute(start)
    if a >= 1440:
        raise ValueError(f"'{text}': the start must be before 24:00")
    b = minute(end) if end else a + DEFAULT_HOURS * 60
    if b <= a:
        raise ValueError(f"'{text}': the end must be after the start")
    return a, b


def _airport_today(codes: str, now: datetime) -> datetime:
    """Now at the (first) airport, for 'today' and the default board window."""
    from zoneinfo import ZoneInfo

    tz = airport(codes.split(",")[0]).tz
    return now.astimezone(ZoneInfo(tz)) if tz else now.astimezone()


@dataclass
class Board:
    title: str
    summary: str  # Exa's line: how many flights, how many listed, the time zone
    url: str
    total: int | None  # flights in the window; `rows` holds at most 100
    rows: list[dict[str, str]]
    notes: list[str] = field(default_factory=list)
    text: str = ""  # Exa's page, for plain output


def board(codes: str, on: date | None = None, *, arrivals: bool = False, hours: tuple[int, int] | None = None,
          now: datetime | None = None) -> Board | None:
    """An airport's departures (or arrivals). No `hours` on today = from 30 min ago, three hours
    ahead; another day = the whole day (Exa lists the first 100). Exa's window can't pass
    midnight, so it stops there with a note. None when Exa has no such airport or day."""
    local = _airport_today(codes, now or datetime.now(UTC))
    day = on or local.date()
    notes: list[str] = []
    if hours is None:
        if day == local.date():
            start = max(0, local.hour * 60 + local.minute - 30)
            hours = (start, start + DEFAULT_HOURS * 60)
        else:
            hours = (0, 1440)
    start, end = hours
    if end > 1440:
        notes.append(f"the board stops at midnight; later: ko flight board {codes} {day + timedelta(days=1)} --from 0-{-(-(end - 1440) // 60)}{' -a' if arrivals else ''}")
        end = 1440
    url = f"{EXA}/board/{codes}?direction={'arrivals' if arrivals else 'departures'}&date={day}&window={start}-{end}"
    md = _page(url)
    if md is None:
        return None
    top = _top(md, "Arrivals" if arrivals else "Departures")
    rows = _rows(top.lines)
    summary = _summary(top)
    m = re.match(r"^(\d+) ", summary)
    total = int(m[1]) if m else None
    if not rows and total != 0:
        raise _layout("no board table")
    if total and total > len(rows):
        notes.append(f"{len(rows)} of {total} listed" + ("; narrow it with --from" if len(rows) >= 100 else ""))
    return Board(title=top.title, summary=summary, url=url, total=total, rows=rows, notes=notes, text=md)


@dataclass
class Trip:
    title: str
    summary: str  # Exa's lines: how many itineraries; for nonstops, what the fare means
    url: str
    options: list[dict]  # {title, rows (one per flight), notes (e.g. Layover at …)}
    text: str = ""


def trip(origin: str, dest: str, on: date | None = None, *, nonstop: bool = False,
         now: datetime | None = None) -> Trip | None:
    """Flights from `origin` to `dest` (IATA codes, or several: SYD,WSI) on one day, nonstop or
    up to two stops; nonstops carry the lowest one-way economy fare seen, in USD. None when
    Exa has no such route or day."""
    day = on or _airport_today(origin, now or datetime.now(UTC)).date()
    url = f"{EXA}/trip/{origin}-{dest}?date={day}" + ("&stops=0" if nonstop else "")
    md = _page(url)
    if md is None:
        return None
    top = _top(md, "Flights from")
    options = [
        {"title": c.title, "rows": rows, "notes": _fields(c.lines)}
        for c in top.children if (rows := _rows(c.lines))
    ]
    if not options and not _summary(top).startswith("0 "):
        raise _layout("no itinerary table")
    return Trip(title=top.title, summary=_summary(top), url=url, options=options, text=md)
