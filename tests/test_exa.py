"""Smoke + unit tests for ko.exa. Live tests skip if EXA_API_KEY is unset."""

from __future__ import annotations

import os
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from ko import exa
from ko.cli import app
from ko.config import MissingKeyError
from ko.exa import Contents, _client, get_contents, search

runner = CliRunner()


# --- fakes -------------------------------------------------------------------


class FakeClient:
    """Records the kwargs ko passes and returns canned responses."""

    def __init__(self):
        self.search_kwargs = None
        self.contents_kwargs = None

    def search(self, query, **kwargs):
        self.search_kwargs = {"query": query, **kwargs}
        item = SimpleNamespace(
            url="https://example.com/a",
            title="A title",
            score=0.42,
            published_date="2026-01-01",
            text="full text",
            summary="a blurb",
            highlights=["sentence one.", "sentence two."],
        )
        return SimpleNamespace(results=[item], cost_dollars=SimpleNamespace(total=0.007))

    def get_contents(self, urls, **kwargs):
        self.contents_kwargs = {"urls": urls, **kwargs}
        results = [
            SimpleNamespace(url="https://ok.com", text="hello"),
            SimpleNamespace(url="https://dead.com", text=""),  # present-but-empty = failed
        ]
        statuses = [
            SimpleNamespace(id="https://ok.com", status="success", source="cache"),
            SimpleNamespace(id="https://dead.com", status="error", source="live"),
        ]
        return SimpleNamespace(results=results, statuses=statuses)


@pytest.fixture
def fake_client(monkeypatch):
    fc = FakeClient()
    monkeypatch.setattr(exa, "_client", lambda: fc)
    return fc


# --- unit: client / library --------------------------------------------------


def test_missing_api_key_raises(monkeypatch):
    monkeypatch.delenv("EXA_API_KEY", raising=False)
    # MissingKeyError so agent tooling can tell "unset key" (Ko's to fix) from a flaky
    # source; still a RuntimeError, so every existing except/CLI path is unchanged.
    with pytest.raises(MissingKeyError, match="EXA_API_KEY"):
        _client()
    with pytest.raises(RuntimeError):
        _client()


def test_search_passes_type_category_maxage(fake_client):
    results = search(
        "q",
        type="lite",
        category="research paper",
        max_age_hours=0,
        objective="prefer official pages",
    )
    kw = fake_client.search_kwargs
    assert kw["type"] == "lite" and "lite" in exa.SEARCH_TYPES
    assert kw["category"] == "research paper"
    assert kw["objective"] == "prefer official pages"
    assert kw["num_results"] == exa.DEFAULT_MAX_RESULTS
    # highlights + max_age_hours ride inside the contents dict, not top-level
    assert kw["contents"]["highlights"] is True  # Exa sizes them by relevance: no cap (2026-11-15)
    assert kw["contents"]["max_age_hours"] == 0
    assert "summary" not in kw["contents"]
    assert results[0].highlights == ["sentence one.", "sentence two."]


def test_search_omits_unset_options(fake_client):
    search("q")  # defaults: highlights only, no type/category/objective/max_age
    kw = fake_client.search_kwargs
    assert "type" not in kw and "objective" not in kw
    assert "category" not in kw
    assert kw["contents"] == {"highlights": True}
    assert "max_age_hours" not in kw["contents"]


def test_search_marks_truncated_text(monkeypatch):
    """A clipped excerpt says so — otherwise the reader can't tell a page ended from a
    page that was cut, and never escalates to a full fetch."""
    long_page = "x" * 5000

    class Clipping:
        """Stands in for Exa: truncates server-side at the requested max_characters."""

        def search(self, query, **kwargs):
            self.kwargs = {"query": query, **kwargs}
            cap = kwargs["contents"]["text"]["max_characters"]
            item = SimpleNamespace(
                url="https://example.com/a",
                title="t",
                score=0.1,
                published_date=None,
                text=long_page[:cap],
                summary=None,
                highlights=None,
            )
            return SimpleNamespace(results=[item])

    fc = Clipping()
    monkeypatch.setattr(exa, "_client", lambda: fc)
    r = search("q", with_text=True, max_chars=100)[0]
    # one char of headroom is what makes truncation detectable at all
    assert fc.kwargs["contents"]["text"]["max_characters"] == 101
    assert r.text.startswith("x" * 100)
    assert "[... truncated at 100 characters]" in r.text


def test_search_does_not_mark_short_text(monkeypatch):
    """No marker when nothing was cut — a false marker is worse than none."""

    class Short:
        def search(self, query, **kwargs):
            item = SimpleNamespace(
                url="https://example.com/a",
                title="t",
                score=0.1,
                published_date=None,
                text="brief page",
                summary=None,
                highlights=None,
            )
            return SimpleNamespace(results=[item])

    monkeypatch.setattr(exa, "_client", lambda: Short())
    assert search("q", with_text=True, max_chars=100)[0].text == "brief page"


def test_search_rejects_both_domain_filters(fake_client):
    with pytest.raises(ValueError, match="mutually exclusive"):
        search("q", include_domains=[".edu"], exclude_domains=["reddit.com"])
    assert fake_client.search_kwargs is None  # rejected before spending a request


def test_cli_both_domain_filters_exits_2():
    r = runner.invoke(app, ["exa", "search", "q", "--domains", ".edu", "--exclude", "reddit.com"])
    assert r.exit_code == 2
    assert "mutually exclusive" in r.output


def test_get_contents_returns_statuses(fake_client):
    c = get_contents(["https://ok.com", "https://dead.com"])
    assert isinstance(c, Contents)
    assert c.texts["https://ok.com"] == "hello"
    assert c.texts["https://dead.com"] == ""  # failed URL comes back empty
    dead = next(s for s in c.statuses if s.url == "https://dead.com")
    assert dead.status == "error"


# --- CLI: flag validation (exit 2 usage) -------------------------------------


def test_cli_bad_type_exits_2():
    r = runner.invoke(app, ["exa", "search", "q", "--type", "bogus"])
    assert r.exit_code == 2
    assert "invalid --type" in r.output


def test_cli_bad_category_exits_2():
    r = runner.invoke(app, ["exa", "search", "q", "--category", "bogus"])
    assert r.exit_code == 2
    assert "invalid --category" in r.output


def test_cli_get_surfaces_failed_urls(fake_client):
    r = runner.invoke(app, ["exa", "get", "https://ok.com", "https://dead.com"])
    assert r.exit_code == 0
    assert "hello" in r.output  # the good URL's content
    # the dead URL is reported (with its status) on stderr, mixed into output here
    assert "no content for" in r.output
    assert "dead.com" in r.output


# --- live (skipped without a key) --------------------------------------------


@pytest.mark.skipif(
    not os.environ.get("EXA_API_KEY"),
    reason="EXA_API_KEY not set; skipping live Exa test",
)
def test_search_returns_results():
    results = search("claude code anthropic", n=3, with_text=False)
    assert len(results) > 0
    assert all(r.url for r in results)
    assert any(r.title for r in results)  # a title-less result is legal; all-empty means parsing broke


def test_search_records_its_cost_for_the_stderr_note(fake_client):
    search("q")
    assert exa.last_cost == 0.007 and exa.cost_note() == "[exa · $0.007]"


_RELAXED = "No results matched the site restriction site:nope.example in the query; these results come from a search with that restriction removed."


def _with_notice(fake_client, monkeypatch):
    plain = fake_client.search

    def search(query, **kwargs):
        r = plain(query, **kwargs)
        r.notices = [SimpleNamespace(code="RESTRICTIONS_RELAXED", path="/query", message=_RELAXED)]
        return r

    monkeypatch.setattr(fake_client, "search", search)


def test_a_relaxed_restriction_is_never_silent(fake_client, monkeypatch):
    """Exa drops a `site:`/quoted phrase that matched nothing and says so in `notices`: the CLI
    prints it on stderr, the agent tool hands it to the model with the results."""
    from typer.testing import CliRunner

    from ko.agents import _toolsets
    from ko.cli import app

    search("q")
    assert exa.last_notices == []  # none on a plain search, and none carried over
    _with_notice(fake_client, monkeypatch)
    r = CliRunner().invoke(app, ["exa", "search", "site:nope.example widgets"])
    assert r.exit_code == 0 and f"[exa notice] {_RELAXED}" in r.stderr and _RELAXED not in r.stdout
    out = _toolsets.exa_search("site:nope.example widgets", objective="find widgets")
    assert out["notices"] == [_RELAXED] and out["results"][0].url == "https://example.com/a"


def test_cli_default_is_highlights_and_long_shows_text(monkeypatch):
    from typer.testing import CliRunner

    from ko.cli import app

    seen = {}

    def fake_search(query, **kw):
        seen.clear()
        seen.update(kw)
        return [exa.ExaResult(url="https://a.com", title="A", published_date=None,
                              text="the full page" if kw["with_text"] else None,
                              highlights=["a passage"] if kw["with_highlights"] else None)]

    monkeypatch.setattr(exa, "search", fake_search)
    r = CliRunner().invoke(app, ["exa", "search", "q"])
    assert r.exit_code == 0 and "• a passage" in r.stdout
    assert seen["with_highlights"] and not seen["with_summary"]
    r = CliRunner().invoke(app, ["exa", "search", "q", "--long"])
    assert "the full page" in r.stdout and not seen["with_highlights"]
    r = CliRunner().invoke(app, ["exa", "search", "q", "--highlights"])  # old flag, now a no-op
    assert r.exit_code == 0



def test_cli_refuses_conflicting_content_flags_before_spending(monkeypatch):
    from typer.testing import CliRunner

    from ko.cli import app

    called = []
    monkeypatch.setattr(exa, "search", lambda q, **kw: called.append(q) or [])
    r = CliRunner().invoke(app, ["exa", "search", "x", "--no-text", "--long", "--json"])
    assert r.exit_code == 2 and '"code": "usage"' in r.stderr and not called


def test_cli_exa_multiword_days_objective_unclipped_long_and_get_json(monkeypatch, fake_client):
    import json

    long_text = "word " * 300  # 1,500 chars — must not clip at 500 under --long
    seen: dict = {}

    def fake_search(q, **kw):
        seen["q"] = q
        seen.update(kw)
        return [exa.ExaResult(url="https://a.com", title="A", published_date="2026-12-01", text=long_text)]

    monkeypatch.setattr(exa, "search", fake_search)
    r = runner.invoke(app, ["exa", "search", "svelte", "5", "runes", "--days", "7", "--objective", "official docs", "--long"])
    assert r.exit_code == 0, r.output
    assert seen["q"] == "svelte 5 runes" and seen["since_days"] == 7 and seen["objective"] == "official docs"
    assert len(r.stdout) > 1400

    rg = runner.invoke(app, ["exa", "get", "https://ok.com", "https://dead.com", "--json"])
    assert rg.exit_code == 0, rg.output
    rows = json.loads(rg.stdout)
    assert rows[0]["status"] == "success" and rows[0]["text"] == "hello"
    assert rows[1]["status"] == "error" and rows[1]["text"] == ""


# --- news ---------------------------------------------------------------------


def test_news_words_the_query_and_floors_the_date(fake_client):
    exa.news("Exa funding", days=2)
    kw = fake_client.search_kwargs
    assert kw["query"] == "news coverage of Exa funding from the last 2 days"
    assert "start_published_date" in kw and "category" not in kw
    exa.news("Exa funding", days=1)
    assert fake_client.search_kwargs["query"].endswith("from the last day")


def test_news_sorts_newest_first(monkeypatch):
    def hit(day):
        return exa.ExaResult(url=f"https://x.com/{day}", title=day, published_date=day, text=None)

    monkeypatch.setattr(exa, "search", lambda *a, **k: [hit("2026-12-08"), hit(None), hit("2026-12-09")])
    assert [r.published_date for r in exa.news("x")] == ["2026-12-09", "2026-12-08", None]


def test_cli_news_line_and_window_note(fake_client):
    r = runner.invoke(app, ["news", "Exa", "funding", "--days", "2"])
    assert r.exit_code == 0, r.output
    assert "example.com  A title" in r.stdout and "sentence one." in r.stdout
    assert "[news: 1 from the last 2 days, newest first]" in r.stderr
    assert runner.invoke(app, ["news", "x", "--days", "0"]).exit_code == 2


def test_news_snippet_keeps_inline_hashes():
    import re
    assert re.sub(r"(?m)^#+\s", "", "## Headline\nC# developer") == "Headline\nC# developer"
