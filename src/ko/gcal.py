"""Google Calendar reader/writer — a small agenda + quick-add over the Calendar v3 API.

Read your agenda across calendars — and across every signed-in Google account, merged (`merged`);
add an event, list calendars. Reads use the read-only scope, writes the read+write one (one
`ko google auth` covers both). Times render in your local zone (config `[cal] timezone`, default
Australia/Sydney). New events go to the `ko cal use` target (`add_target`), which is set apart
from the default Google account: switching mail accounts doesn't move where events land.

Deliberately minimal: editing/deleting events, RSVPs, Meet links, recurrence rules — the web UI
wins at those. This is "what's on" and "put this on my calendar".
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import NoReturn
from zoneinfo import ZoneInfo

from googleapiclient.errors import HttpError

from ko import config
from ko.google_auth import (
    NETWORK_ERRORS,
    AuthError,
    GoogleError,
    active_account,
    list_accounts,
    raise_for_status,
    sa_file,
    service,
)

DEFAULT_TZ = config.DEFAULT_TZ


@dataclass
class Calendar:
    id: str
    name: str
    primary: bool
    role: str


@dataclass
class CalEvent:
    id: str
    summary: str
    start: str  # "YYYY-MM-DD" (all-day) or RFC3339 (timed)
    end: str
    all_day: bool
    calendar_id: str
    calendar_name: str
    location: str | None = None
    html_link: str | None = None
    account: str = ""  # the ko account tag(s) it came from — "kd, sfl" when an invite is on both
    ical_uid: str = ""  # same across attendees' copies of one event — the cross-account dedupe key


class CalError(GoogleError):
    pass


def _handle(e: HttpError, context: str) -> NoReturn:
    raise_for_status(
        e, context, not_found=CalError, permission=CalError, hint="Did you `ko google auth` (read+write)?"
    )


def tz_name() -> str:
    return config.cal_tz()


def tz() -> ZoneInfo:
    return ZoneInfo(tz_name())


def _now() -> datetime:
    """Now, in the configured zone. A seam so tests can freeze the clock."""
    return datetime.now(tz())


def _to_local(dt_str: str) -> str:
    """A Google RFC3339 dateTime (UTC 'Z' or any offset) → ISO8601 in the configured zone,
    always with a numeric offset. '' passes through; an unparseable value is returned as-is.
    Normalizes the three shapes Google mixes into one so --json datetimes are uniform."""
    if not dt_str:
        return ""
    try:
        return datetime.fromisoformat(dt_str).astimezone(tz()).isoformat()
    except ValueError:
        return dt_str


def _inclusive_end_date(exclusive: str) -> str:
    """Google's all-day `end.date` is EXCLUSIVE (a 1-day event ends the next day). Return the
    inclusive last day (end − 1 day) so a single-day event reads start == end, not a 2-day span.
    '' / unparseable pass through. Inverse of create_event's +1-day write."""
    if not exclusive:
        return ""
    try:
        return (date.fromisoformat(exclusive) - timedelta(days=1)).isoformat()
    except ValueError:
        return exclusive


def list_calendars(account: str | None = None) -> list[Calendar]:
    """Every calendar on the account (primary, shared, subscribed)."""
    svc = service("calendar", account=account)
    out: list[Calendar] = []
    token = None
    while True:
        try:
            resp = svc.calendarList().list(pageToken=token).execute(num_retries=3)
        except HttpError as e:
            _handle(e, "calendarList")
        for c in resp.get("items", []):
            out.append(
                Calendar(
                    id=c["id"],
                    name=c.get("summary", c["id"]),
                    primary=c.get("primary", False),
                    role=c.get("accessRole", ""),
                )
            )
        token = resp.get("nextPageToken")
        if not token:
            break
    return out


def resolve_calendar_ids(names: list[str], calendars: list[Calendar] | None = None) -> list[str]:
    """Map calendar names (case-insensitive) or raw ids to ids — for "only these calendars"
    allowlists (config or `--calendar`). `calendars` defaults to list_calendars() (pass it to
    avoid the call / for tests). Raises CalError naming what's available if one can't be matched."""
    cals = calendars if calendars is not None else list_calendars()
    by_name = {c.name.lower(): c.id for c in cals}
    ids = {c.id for c in cals}
    out: list[str] = []
    missing: list[str] = []
    for name in names:
        key = name.strip()
        if key in ids:
            out.append(key)
        elif key.lower() in by_name:
            out.append(by_name[key.lower()])
        else:
            missing.append(name)
    if missing:
        avail = ", ".join(sorted(c.name for c in cals)) or "(none)"
        raise CalError(f"no calendar named {missing}. Available: {avail}")
    return out


def _start_key(ev: CalEvent) -> datetime:
    """A comparable aware datetime for sorting mixed all-day + timed events. String-sorting
    ev.start is wrong: '...+10:00' vs '...Z' offsets (and date vs datetime) don't order
    lexicographically. All-day events anchor to midnight in the local zone."""
    s = ev.start
    try:
        if len(s) == 10:  # all-day "YYYY-MM-DD"
            return datetime.fromisoformat(s).replace(tzinfo=tz())
        return datetime.fromisoformat(s)
    except ValueError:
        return datetime.max.replace(tzinfo=UTC)


def _event(raw: dict, cal_id: str, cal_name: str, account: str = "") -> CalEvent:
    s, e = raw.get("start", {}), raw.get("end", {})
    all_day = "date" in s
    if all_day:
        start = s.get("date", "")
        end = _inclusive_end_date(e.get("date", ""))  # Google's end.date is exclusive → last day
    else:
        start = _to_local(s.get("dateTime", ""))  # normalize UTC 'Z'/offset to the configured tz
        end = _to_local(e.get("dateTime", ""))
    return CalEvent(
        id=raw.get("id", ""),
        summary=raw.get("summary", "(no title)"),
        start=start,
        end=end,
        all_day=all_day,
        calendar_id=cal_id,
        calendar_name=cal_name,
        location=raw.get("location"),
        html_link=raw.get("htmlLink"),
        account=account,
        ical_uid=raw.get("iCalUID", ""),
    )


def _window(days: int, time_min: datetime | None, time_max: datetime | None) -> tuple[str, str]:
    """(timeMin, timeMax) RFC3339 strings for an events.list call. The default anchors to the
    START OF TODAY in the configured zone (not 'now') — so a query at 6pm still returns the
    morning's events — and spans `days` calendar days, which is `days` day-headers, not days+1
    (timeMax is exclusive). Explicit time_min/time_max override each end."""
    start_of_day = _now().replace(hour=0, minute=0, second=0, microsecond=0)
    tmin = time_min or start_of_day
    tmax = time_max or (start_of_day + timedelta(days=days))
    return tmin.isoformat(), tmax.isoformat()


def list_events(
    days: int = 7,
    calendar_ids: list[str] | None = None,
    time_min: datetime | None = None,
    time_max: datetime | None = None,
    account: str | None = None,
) -> list[CalEvent]:
    """One account's events over the next `days` (default: from the start of today in the
    configured zone), across all its calendars (or calendar_ids), sorted by start.
    `time_min`/`time_max` override the window ends. Recurring events are expanded."""
    account = account or active_account()
    svc = service("calendar", account=account)
    tmin, tmax = _window(days, time_min, time_max)
    cals = {c.id: c.name for c in list_calendars(account)}
    ids = calendar_ids or list(cals)
    events: list[CalEvent] = []
    for cid in ids:
        token = None
        while True:
            try:
                resp = (
                    svc.events()
                    .list(
                        calendarId=cid,
                        timeMin=tmin,
                        timeMax=tmax,
                        singleEvents=True,
                        orderBy="startTime",
                        pageToken=token,
                        maxResults=250,
                    )
                    .execute(num_retries=3)
                )
            except HttpError as e:
                _handle(e, cid)
            for raw in resp.get("items", []):
                events.append(_event(raw, cid, cals.get(cid, cid), account))
            token = resp.get("nextPageToken")
            if not token:
                break
    events.sort(key=_start_key)
    return events


def search_events(
    query: str,
    days: int = 60,
    past: bool = False,
    calendar_ids: list[str] | None = None,
    account: str | None = None,
) -> list[CalEvent]:
    """Events whose summary contains `query` (case-insensitive substring), within `days` of now.
    Forward by default ("when's the next X"); past=True searches backward and returns most-recent
    first ("when was my last X"). Substring keeps it simple — expand abbreviations upstream."""
    q = query.strip().lower()
    if not q:
        return []
    if past:
        now = _now()
        events = list_events(
            time_min=now - timedelta(days=days), time_max=now, calendar_ids=calendar_ids, account=account
        )
        matches = [e for e in events if q in e.summary.lower()]
        matches.reverse()  # list_events sorts ascending; most recent first for "last X"
        return matches
    return [
        e for e in list_events(days=days, calendar_ids=calendar_ids, account=account) if q in e.summary.lower()
    ]


# --- across accounts: the merged view, and where new events go ---


def calendar_accounts() -> list[str]:
    """Signed-in OAuth accounts — service-account profiles have no calendars of their own."""
    return [a for a in list_accounts() if not sa_file(a).exists()]


def _match_ids(names: list[str], cals: list[Calendar]) -> tuple[list[str], set[str]]:
    """(ids of `names` found in `cals`, the names that matched) — lenient per account."""
    ids, hit = [], set()
    for name in names:
        for c in cals:
            if name.strip() == c.id or name.strip().lower() == c.name.lower():
                ids.append(c.id)
                hit.add(name)
                break
    return ids, hit


def _dedupe(events: list[CalEvent]) -> list[CalEvent]:
    """One row per (iCalUID, start): a meeting invited to two of your accounts shows once,
    tagged with both."""
    seen: dict[tuple[str, str], CalEvent] = {}
    out = []
    for ev in events:
        key = (ev.ical_uid, ev.start)
        if ev.ical_uid and key in seen:
            first = seen[key]
            if ev.account not in first.account.split(", "):
                first.account += f", {ev.account}"
            continue
        seen[key] = ev
        out.append(ev)
    return out


def merged(fetch, accounts: list[str], calendars: list[str] | None = None) -> tuple[list[CalEvent], list[str]]:
    """Run `fetch(account, calendar_ids)` for each account → (events sorted + deduped, warnings).
    One account failing (dead token, admin revoked) is a warning, not the end of the agenda —
    unless it's the only one asked for, or they all failed. `calendars` (names or ids) must
    each match in at least one account."""
    events: list[CalEvent] = []
    warnings: list[str] = []
    matched: set[str] = set()
    for acct in accounts:
        try:
            ids = None
            if calendars:
                ids, hit = _match_ids(calendars, list_calendars(acct))
                matched |= hit
                if not ids:
                    continue
            events += fetch(acct, ids)
        except (GoogleError, AuthError, HttpError, *NETWORK_ERRORS) as e:
            if len(accounts) == 1:
                raise
            warnings.append(f"{acct}: {e}")
    if calendars and (missing := [c for c in calendars if c not in matched]):
        if not warnings:
            raise CalError(f"no calendar named {missing} in {', '.join(accounts)} — `ko cal cals` lists them")
        warnings.append(f"no calendar named {missing} in the accounts that answered")
    if accounts and len(warnings) == len(accounts):
        raise CalError("every account failed — " + "; ".join(warnings))
    return _dedupe(sorted(events, key=_start_key)), warnings


def add_target(account: str | None = None) -> tuple[str, str]:
    """(account, calendar id) for a new event: `-a` → the `ko cal use` account → the default
    Google account; the `ko cal use` calendar applies only to its own account, else primary."""
    saved = config.local_get("cal", "account")
    acct = account or saved or active_account()
    cal = config.local_get("cal", "calendar") if acct == saved else None
    return acct, cal or "primary"


def set_add_target(account: str, calendar: str | None = None) -> Calendar | None:
    """Point `cal add` at an account (+ optionally one of its calendars, by name or id)."""
    if account not in calendar_accounts():
        raise CalError(f"no signed-in Google account {account!r} — `ko google accounts` lists them")
    cal = None
    if calendar:
        cals = list_calendars(account)
        ids, _ = _match_ids([calendar], cals)
        if not ids:
            avail = ", ".join(sorted(c.name for c in cals))
            raise CalError(f"no calendar {calendar!r} in {account}. Available: {avail}")
        cal = next(c for c in cals if c.id == ids[0])
    config.local_set("cal", "account", account)
    config.local_set("cal", "calendar", cal.id if cal else None)
    return cal


def parse_when(s: str) -> tuple[bool, date | datetime]:
    """A CLI date/time string -> (all_day, value). Accepts 'today' / 'tomorrow' / 'YYYY-MM-DD'
    (all-day) or 'YYYY-MM-DDTHH:MM' / 'YYYY-MM-DD HH:MM' (timed, in the local zone).
    Raises ValueError otherwise."""
    s = s.strip()
    today = _now().date()  # the configured zone, not the host's
    if s == "today":
        return True, today
    if s == "tomorrow":
        return True, today + timedelta(days=1)
    if "T" in s or " " in s:
        dt = datetime.fromisoformat(s.replace(" ", "T", 1))
        return False, (dt.replace(tzinfo=tz()) if dt.tzinfo is None else dt)
    return True, date.fromisoformat(s)


def _event_body(summary: str, when: str, end: str | None = None, minutes: int = 60) -> dict:
    """Build the events.insert body. Pure (no API). All-day when -> all-day event; a timed event
    with no end defaults to +`minutes`. Coerces a mismatched date/datetime end to the start's kind
    so end.date is always a date and end.dateTime always a datetime."""
    all_day, start_val = parse_when(when)
    if all_day:
        end_val = parse_when(end)[1] if end else start_val
        end_date = end_val.date() if isinstance(end_val, datetime) else end_val
        end_day = end_date + timedelta(days=1)  # end.date is exclusive
        return {
            "summary": summary,
            "start": {"date": start_val.isoformat()},
            "end": {"date": end_day.isoformat()},
        }
    end_dt = parse_when(end)[1] if end else (start_val + timedelta(minutes=minutes))
    if not isinstance(end_dt, datetime):  # an all-day end given for a timed start -> midnight, local
        end_dt = datetime(end_dt.year, end_dt.month, end_dt.day, tzinfo=tz())
    return {
        "summary": summary,
        "start": {"dateTime": start_val.isoformat(), "timeZone": tz_name()},
        "end": {"dateTime": end_dt.isoformat(), "timeZone": tz_name()},
    }


def create_event(
    summary: str,
    when: str,
    end: str | None = None,
    calendar_id: str = "primary",
    minutes: int = 60,
    account: str | None = None,
) -> CalEvent:
    """Create an event. `when`/`end` per parse_when; a timed event with no end defaults to
    +`minutes`. All-day when -> all-day event. Returns the created CalEvent."""
    body = _event_body(summary, when, end, minutes)
    try:
        raw = (
            service("calendar", readonly=False, account=account)
            .events()
            .insert(calendarId=calendar_id, body=body)
            .execute(num_retries=3)
        )
    except HttpError as e:
        _handle(e, f"insert event on {calendar_id}")
    return _event(raw, calendar_id, calendar_id, account or active_account())
