"""Morning brief: deterministic pipeline, NOT an agent loop.

Gather → gather → ONE cheap-model synthesis. Each source is best-effort: a
misconfigured or unauthenticated source becomes a one-liner note rather than
crashing the whole brief. The _try() pattern mirrors agents/_toolsets.py.

    `ko brief`       → gather all sections → one LLM call → scannable markdown
    `ko brief --raw` → print gathered sections verbatim, skip LLM entirely

Sends calendar and email content to the configured LLM (see --raw to skip).
"""

from __future__ import annotations

MAIL_DAYS = 2
MAIL_MAX = 75  # threads per account: a personal inbox got over 25 unread in half a day


def _try(label: str, fn, *args, **kwargs) -> tuple[str, str]:
    """Call fn(); on an error, return a one-liner fallback note instead of raising. Our bugs and
    a missing key still raise, as in agents/_toolsets.py.

    Returns (section_title, text) — on failure the text is a single note line so
    the caller always gets something printable, never an exception.
    """
    from ko._cli_shared import _BUGS
    from ko.config import MissingKeyError

    try:
        return (label, fn(*args, **kwargs))
    except (*_BUGS, MissingKeyError):
        raise  # our bug, or an unset key to fix: never a section quietly left out
    except Exception as e:
        return (label, f"({label}: {e})")


def _accounts_or_active() -> list[str]:
    from ko import gcal
    from ko.google_auth import active_account

    return gcal.calendar_accounts() or [active_account()]


def _today_events() -> str:
    """Today's events across every signed-in account, merged; `[tag]` when there's more than one."""
    from datetime import datetime, timedelta

    from ko import gcal

    tz = gcal.tz()
    start = datetime.now(tz).replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + timedelta(days=1)
    accounts = _accounts_or_active()
    events, warnings = gcal.merged(
        lambda a, ids: gcal.list_events(time_min=start, time_max=end, calendar_ids=ids, account=a),
        accounts,
    )
    lines = [f"  (skipped {w})" for w in warnings]
    for e in events:
        tag = f"  [{e.account}]" if len(accounts) > 1 else ""
        if "T" in e.start:
            try:
                time_str = datetime.fromisoformat(e.start).astimezone(tz).strftime("%H:%M")
            except (ValueError, OSError):
                time_str = e.start[11:16]
            lines.append(f"  {time_str}  {e.summary}{tag}")
        else:
            lines.append(f"  (all day)  {e.summary}{tag}")
    return "\n".join(lines) or "(no events today)"


def _unread_email() -> str:
    """Unread inbox threads from the last `MAIL_DAYS` days, per signed-in account; Gmail's
    Promotions and Social tabs left out, mailing lists marked (newsletters, but GitHub notices too)."""
    from concurrent.futures import ThreadPoolExecutor

    from ko import gmail

    accounts = _accounts_or_active()
    query = f"in:inbox is:unread newer_than:{MAIL_DAYS}d -category:promotions -category:social"

    def block(acct: str) -> str:
        head = f"  [{acct}]" if len(accounts) > 1 else None
        try:
            threads = gmail.search_threads(query, MAIL_MAX, account=acct)
        except Exception as e:  # one dead account is a note, like any other brief source
            return f"{head or ''}  ({acct}: {e})"
        lines = [head] if head else []
        if not threads:
            lines.append("    (no unread)" if head else "(no unread messages)")
        for t in threads:
            who = ", ".join(p.split("<")[0].strip().strip('"') or p for p in t.people[-3:])
            tags = f"  ({t.count} messages)" if t.count > 1 else ""
            tags += "  (mailing list)" if t.list_unsubscribe else ""
            lines.append(f"  {t.date[:10]}  {who}  {t.subject}{tags}")
            if snip := " ".join(t.snippet.split()):
                lines.append(f"    {snip}")
        if len(threads) == MAIL_MAX:
            lines.append(f"  (newest {MAIL_MAX} only; there may be more)")
        return "\n".join(lines)

    with ThreadPoolExecutor(len(accounts)) as pool:  # each account has its own client
        return "\n".join(pool.map(block, accounts))


def _hn_top() -> str:
    """Top 10 HN stories, one line each: points, title, url."""
    from ko import hn

    stories = hn.top(n=10)
    if not stories:
        return "(no stories)"
    return "\n".join(
        f"  {s.points:>4}pts  {s.title}  {s.hn_url}" for s in stories
    )


def _hf_top() -> str:
    """Top 5 daily AI papers, one line each: upvotes, title, url."""
    from ko import hf

    papers = hf.top(n=5)
    if not papers:
        return "(no papers)"
    # hf.top returns HF's "trending" order; re-sort by upvotes so the column
    # reads like the HN section above it
    papers = sorted(papers, key=lambda p: p.upvotes, reverse=True)
    return "\n".join(
        f"  {p.upvotes:>3}▲  {p.title}  {p.hf_url}" for p in papers
    )


def gather() -> list[tuple[str, str]]:
    """Collect all brief sections. Each source is best-effort — failures become notes.

    Returns a list of (section_title, text) pairs in display order.
    """
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(2) as pool:
        news = pool.submit(_try, "Hacker News", _hn_top)
        papers = pool.submit(_try, "AI papers (HF)", _hf_top)
        # these two in turn: they share each account's Google token, and the first may refresh it
        google = [_try("Today", _today_events), _try(f"Unread email, last {MAIL_DAYS} days", _unread_email)]
        return [*google, news.result(), papers.result()]


def render_raw(sections: list[tuple[str, str]]) -> str:
    """Format gathered sections as plain text for --raw output or LLM input."""
    from datetime import datetime

    from ko import gcal

    parts = [f"Now: {datetime.now(gcal.tz()):%A %-d %B %Y, %H:%M}"]
    for title, text in sections:
        parts.append(f"## {title}\n{text}")
    return "\n\n".join(parts)


BRIEF_SYSTEM = """Write a short morning brief from these sections, as scannable markdown.

1. Today: what's still to come, in order. Leave out what has finished.
2. Email: first what needs a reply, a decision or an action, with who and what they want; a sign-in, new-device or security alert on an account counts. Then one line naming anything else worth knowing. Leave out marketing and newsletters; "(mailing list)" marks those, but also GitHub notices, which can matter.
3. Worth a click: 2-3 of the Hacker News and paper items, each with its link copied exactly, and why in a few words.

Use only what the sections say. You see the start of each email, not all of it: when that doesn't show what is wanted, say "check" instead of guessing. Add no advice or plans of your own. If a section failed or says there may be more, end with a line saying so. One line per item, no preamble."""
