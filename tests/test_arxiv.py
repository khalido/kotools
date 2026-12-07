"""Smoke tests for ko.arxiv. Live-API tests are opt-in via KO_LIVE_TESTS=1."""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import arxiv
import pytest

from ko import arxiv as arxiv_mod
from ko.arxiv import SearchResult, search


def _fake(entry_id: str, days_old: int):
    return SimpleNamespace(
        entry_id=f"http://arxiv.org/abs/{entry_id}",
        title="Title",
        authors=[SimpleNamespace(name="A. Author")],
        published=datetime.now(UTC) - timedelta(days=days_old),
        summary="Abstract",
        pdf_url=f"http://arxiv.org/pdf/{entry_id}",
    )


def test_search_defaults_to_relevance_no_date_filter(monkeypatch):
    captured = {}

    def fake_results(sq):
        captured["sort"] = sq.sort_by
        return iter([_fake("2501.00001", 900), _fake("2501.00002", 30)])  # one old, one new

    monkeypatch.setattr(arxiv_mod, "client_results", fake_results)
    results = search("language model agents", max_results=5)
    assert captured["sort"] == arxiv.SortCriterion.Relevance  # not date-sorted
    assert len(results) == 2  # no since_months → the 900-day-old paper is kept


def test_search_recent_uses_date_sort_and_stops_at_cutoff(monkeypatch):
    captured = {}

    def fake_results(sq):
        captured["sort"] = sq.sort_by
        return iter([_fake("2501.00002", 30), _fake("2501.00001", 900)])  # newest first

    monkeypatch.setattr(arxiv_mod, "client_results", fake_results)
    results = search("cat:cs.LG", recent=True, max_results=5)  # default 18-month window
    assert captured["sort"] == arxiv.SortCriterion.SubmittedDate
    assert len(results) == 1  # breaks at the 900-day-old one


def test_search_relevance_filters_but_does_not_stop(monkeypatch):
    # relevance-sorted results aren't date-ordered, so an old hit is skipped, not a stop signal
    def fake_results(sq):
        return iter([_fake("a", 900), _fake("b", 10), _fake("c", 900), _fake("d", 20)])

    monkeypatch.setattr(arxiv_mod, "client_results", fake_results)
    results = search("topic", since_months=6, max_results=5)
    assert [r.short_id for r in results] == ["b", "d"]  # both in-window ones, old ones skipped


def test_short_id_extracts_from_entry_url():
    r = SearchResult(
        id="http://arxiv.org/abs/2604.02460v1",
        title="x",
        authors=[],
        published=datetime.now(UTC),
        summary="",
        pdf_url="",
    )
    assert r.short_id == "2604.02460v1"


@pytest.mark.skipif(
    not os.environ.get("KO_LIVE_TESTS"),
    reason="hits the live (slow, rate-limited) arxiv API; set KO_LIVE_TESTS=1",
)
def test_search_returns_recent_results():
    results = search("large language model", since_months=6, max_results=3)
    assert len(results) > 0
    assert all(r.title for r in results)
    assert all(r.short_id for r in results)


def test_fetch_takes_authors_from_the_api(monkeypatch):
    md = '---\ntitle: "T"\nauthors: ["Ashish Vaswani", "Affiliation:", "Google Brain"]\n---\nbody'
    monkeypatch.setattr(arxiv_mod, "client_results", lambda sq: iter([_fake("1706.03762", 1)]))
    assert 'authors: ["A. Author"]' in arxiv_mod._fix_authors(md, "1706.03762")

    def down(sq):
        raise ConnectionError("arxiv down")

    monkeypatch.setattr(arxiv_mod, "client_results", down)
    assert arxiv_mod._fix_authors(md, "1706.03762") == md  # arxiv2md's line stays


@pytest.mark.parametrize(
    "ref,expected",
    [
        ("2501.11120", "2501.11120"),
        ("2501.11120v2", "2501.11120v2"),
        ("arxiv:2501.11120v1", "2501.11120v1"),
        ("hep-th/9901001", "hep-th/9901001"),
        ("https://arxiv.org/abs/2501.11120v2", "2501.11120v2"),
        ("https://arxiv.org/pdf/2501.11120.pdf", "2501.11120"),
        ("https://arxiv.org/html/2501.11120v1", "2501.11120v1"),
        ("https://hf.co/papers/2501.11120", "2501.11120"),
    ],
)
def test_paper_id_and_is_paper_ref(ref, expected):
    assert arxiv_mod.paper_id(ref) == expected
    assert arxiv_mod.is_paper_ref(ref) is True


def test_paper_id_rejects_garbage():
    with pytest.raises(ValueError):
        arxiv_mod.paper_id("not-an-arxiv-id")
    assert arxiv_mod.is_paper_ref("search") is False


def test_search_builds_category_and_server_date_query(monkeypatch):
    captured = {}

    def fake_results(sq):
        captured["query"] = sq.query
        captured["max_results"] = sq.max_results
        return iter([])

    monkeypatch.setattr(arxiv_mod, "client_results", fake_results)
    search("air quality", max_results=7, since_months=6, categories=["cs.LG", "physics.ao-ph"])
    assert "(air quality)" in captured["query"]
    assert "(cat:cs.LG OR cat:physics.ao-ph)" in captured["query"]
    assert "submittedDate:[" in captured["query"]
    assert captured["max_results"] == 7


def test_search_allows_cat_without_query(monkeypatch):
    captured = {}
    monkeypatch.setattr(arxiv_mod, "client_results", lambda sq: (captured.setdefault("q", sq.query), iter([]))[1])
    search("", recent=True, categories=["cs.LG"], max_results=5)
    assert captured["q"].startswith("cat:cs.LG AND submittedDate:[")


def test_client_results_sizes_page_to_request(monkeypatch):
    seen = []

    class FakeClient:
        def __init__(self, page_size=100, **kw):
            seen.append(page_size)

        def results(self, sq):
            return iter([])

    monkeypatch.setattr(arxiv, "Client", FakeClient)
    list(arxiv_mod.client_results(arxiv.Search(query="x", max_results=5)))
    list(arxiv_mod.client_results(arxiv.Search(id_list=["2501.11120"], max_results=1)))
    assert seen == [5, 1]


def test_info_and_cli_json_not_found(monkeypatch):
    import json

    from typer.testing import CliRunner

    from ko.cli import app

    rich_hit = SimpleNamespace(
        entry_id="http://arxiv.org/abs/2501.11120v1",
        title="Local PM2.5 Forecasting",
        authors=[SimpleNamespace(name="A. Khan")],
        published=datetime(2025, 1, 15, tzinfo=UTC),
        summary="Forecasts PM2.5 in Lahore.",
        pdf_url="http://arxiv.org/pdf/2501.11120v1",
        primary_category="cs.LG",
        categories=["cs.LG", "physics.ao-ph"],
        comment="14 pages, accepted at AAAI",
        journal_ref="AAAI 2025",
        doi="10.1234/pm25",
    )
    monkeypatch.setattr(arxiv_mod, "client_results", lambda sq: iter([rich_hit]))
    r = CliRunner().invoke(app, ["arxiv", "info", "2501.11120v1", "--json"])
    assert r.exit_code == 0, r.output
    data = json.loads(r.stdout)
    assert data["short_id"] == "2501.11120v1"
    assert data["abs_url"] == "https://arxiv.org/abs/2501.11120v1"
    assert data["primary_category"] == "cs.LG"
    assert data["comment"] == "14 pages, accepted at AAAI"

    monkeypatch.setattr(arxiv_mod, "client_results", lambda sq: iter([]))
    miss = CliRunner().invoke(app, ["arxiv", "info", "2501.99999", "--json"])
    assert miss.exit_code == 1
    assert json.loads(miss.stderr)["code"] == "not_found"


def test_fetch_fallback_ladder_html_hf_pdf(monkeypatch):
    big_html = "---\nauthors: [\"Noise\"]\n---\n" + ("x" * 2500)
    monkeypatch.setattr(arxiv_mod, "_ingest_html", lambda *a, **k: big_html)
    monkeypatch.setattr(arxiv_mod, "_api_authors", lambda pid: ["Clean Author"])
    out = arxiv_mod.fetch("https://arxiv.org/abs/2501.11120v1")
    assert arxiv_mod.last_source == "arxiv-html"
    assert 'authors: ["Clean Author"]' in out

    # HTML fails → HF fallback
    monkeypatch.setattr(arxiv_mod, "_ingest_html", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no html")))
    monkeypatch.setattr(arxiv_mod, "_fetch_hf_fallback", lambda pid: "# HF Markdown")
    assert arxiv_mod.fetch("2501.11120") == "# HF Markdown"
    assert arxiv_mod.last_source == "hf"

    # HTML + HF both miss → PDF fallback
    monkeypatch.setattr(arxiv_mod, "_fetch_hf_fallback", lambda pid: None)
    monkeypatch.setattr(arxiv_mod, "_fetch_pdf_fallback", lambda pid: "<!-- page 1 -->\nPDF text")
    assert "PDF text" in arxiv_mod.fetch("2501.11120")
    assert arxiv_mod.last_source == "arxiv-pdf"

    # --sections with no HTML fails loudly instead of silently dumping full PDF
    with pytest.raises(RuntimeError, match="require HTML"):
        arxiv_mod.fetch("2501.11120", sections=["Abstract"])
