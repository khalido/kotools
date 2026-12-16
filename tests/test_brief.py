"""Offline tests for ko.brief — gather() pipeline, best-effort error handling.

All external calls are monkeypatched. No network, no Google auth, no LLM calls.
"""

from __future__ import annotations

from ko import brief


def test_gather_returns_four_sections(monkeypatch) -> None:
    """gather() always returns exactly four (title, text) pairs."""
    monkeypatch.setattr(brief, "_today_events", lambda: "9:00  Stand-up\n10:00  Code review")
    monkeypatch.setattr(brief, "_unread_email", lambda: "  2026-07-09  Alice  Subject here\n    Snippet")
    monkeypatch.setattr(brief, "_hn_top", lambda: "  500pts  Story title  https://news.ycombinator.com/item?id=1")
    monkeypatch.setattr(brief, "_hf_top", lambda: "  42▲  Attention Is All You Need")

    sections = brief.gather()
    assert len(sections) == 4
    titles = [t for t, _ in sections]
    assert "Today" in titles
    assert "Unread email, last 2 days" in titles
    assert "Hacker News" in titles
    assert "AI papers (HF)" in titles


def test_gather_one_failure_becomes_note(monkeypatch) -> None:
    """A failing source produces a one-liner note, not an exception.
    Other sections still return their real content."""
    monkeypatch.setattr(brief, "_today_events", lambda: "9:00  Stand-up")
    monkeypatch.setattr(brief, "_unread_email", lambda: (_ for _ in ()).throw(RuntimeError("not authed")))
    monkeypatch.setattr(brief, "_hn_top", lambda: "  500pts  Story")
    monkeypatch.setattr(brief, "_hf_top", lambda: "  10▲  Some Paper")

    # Generator trick for raising inside a lambda — use a real function instead
    def _fail():
        raise RuntimeError("not authed")

    monkeypatch.setattr(brief, "_unread_email", _fail)

    sections = brief.gather()
    assert len(sections) == 4

    section_map = dict(sections)
    # Today succeeded — real content
    assert "Stand-up" in section_map["Today"]
    # Unread email failed — should be a note line
    email_text = section_map["Unread email, last 2 days"]
    assert "not authed" in email_text
    # Single line (the error note)
    assert "\n" not in email_text
    # HN and HF still returned real content
    assert "Story" in section_map["Hacker News"]
    assert "Paper" in section_map["AI papers (HF)"]


def test_gather_all_failures_returns_notes(monkeypatch) -> None:
    """When every source raises, gather() returns four note lines (one per section)."""
    def _fail():
        raise RuntimeError("all down")

    monkeypatch.setattr(brief, "_today_events", _fail)
    monkeypatch.setattr(brief, "_unread_email", _fail)
    monkeypatch.setattr(brief, "_hn_top", _fail)
    monkeypatch.setattr(brief, "_hf_top", _fail)

    sections = brief.gather()
    assert len(sections) == 4
    for title, text in sections:
        # Every section is a note line
        assert text.startswith(f"({title}:")


def test_render_raw_formats_sections() -> None:
    """render_raw() joins sections as ## Title + body text blocks."""
    sections = [
        ("Today", "9:00  Stand-up"),
        ("Hacker News", "  500pts  Story"),
    ]
    out = brief.render_raw(sections)
    assert "## Today" in out
    assert "Stand-up" in out
    assert "## Hacker News" in out
    assert "Story" in out


def test_try_catches_exceptions() -> None:
    """_try() wraps a callable and on exception returns a note line, not an exception."""
    def _boom():
        raise ValueError("test error")

    title, text = brief._try("MySection", _boom)
    assert title == "MySection"
    assert "MySection" in text
    assert "test error" in text


def test_try_returns_fn_result_on_success() -> None:
    """_try() passes through the return value on success."""
    title, text = brief._try("HN", lambda: "great content")
    assert title == "HN"
    assert text == "great content"


def _thread(subject, **kw):
    from ko.gmail import GmailThread

    base = {"id": "t", "date": "2026-12-16", "people": ["Alice <a@x.com>"], "count": 1, "unread": True, "snippet": "Can you", "last_id": "m"}
    return GmailThread(subject=subject, **{**base, **kw})


def test_unread_email_is_recent_per_account_and_says_when_cut(monkeypatch) -> None:
    from ko import gmail

    asked = []

    def search(query, n, account):
        asked.append((account, query))
        if account == "dead":
            raise RuntimeError("not signed in")
        if account == "busy":
            return [_thread(f"S{i}") for i in range(n)]
        return [_thread("Plan", count=3), _thread("Digest", list_unsubscribe="<x>")]

    monkeypatch.setattr(gmail, "search_threads", search)
    monkeypatch.setattr(brief, "_accounts_or_active", lambda: ["home", "busy", "dead"])
    out = brief._unread_email()
    assert all("newer_than:2d" in q for _, q in asked) and len(asked) == 3
    assert "Alice  Plan  (3 messages)" in out and "Digest  (mailing list)" in out
    assert "(newest 75 only; there may be more)" in out
    assert "(dead: not signed in)" in out
    assert out.index("[home]") < out.index("[busy]") < out.index("[dead]")


def test_brief_input_has_the_date_and_paper_links(monkeypatch) -> None:
    from datetime import datetime

    from ko import hf

    monkeypatch.setattr(hf, "top", lambda n: [hf.Paper("2612.1", "T", 5, datetime(2026, 12, 16), "")])
    assert "https://huggingface.co/papers/2612.1" in brief._hf_top()
    assert brief.render_raw([("Today", "x")]).startswith("Now: ")
