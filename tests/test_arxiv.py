"""Smoke tests for ko.arxiv. Live-API tests are opt-in via KO_LIVE_TESTS=1."""

from __future__ import annotations

import itertools
import os
import time
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import arxiv
import pytest
import requests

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


@pytest.fixture(autouse=True)
def _fast_queue(monkeypatch):
    monkeypatch.setattr(arxiv_mod, "_API_GAP", 0.0)
    monkeypatch.setattr(arxiv_mod, "_API_BACKOFF", (0.0, 0.0))


def _info(pid="2501.00001"):
    return arxiv_mod.info(pid).short_id


def test_results_are_cached_but_an_empty_answer_is_not(monkeypatch):
    calls = []
    answers = [[], [_fake("2501.00001", 1)]]
    monkeypatch.setattr(arxiv_mod, "client_results", lambda sq: calls.append(sq) or answers.pop(0))
    with pytest.raises(LookupError):
        _info()
    first = arxiv_mod.info("2501.00001")
    assert arxiv_mod.info("2501.00001") == first  # dates survive the cache
    assert len(calls) == 2


def test_an_old_entry_is_fetched_again(monkeypatch):
    calls = []
    monkeypatch.setattr(arxiv_mod, "client_results", lambda sq: calls.append(sq) or [_fake("2501.00001", 1)])
    _info()
    entry = next((arxiv_mod.cache_dir() / "arxiv").glob("*.json"))
    old = entry.stat().st_mtime - 7 * 3600
    os.utime(entry, (old, old))
    _info()
    assert len(calls) == 2


def _failing(monkeypatch, *errors):
    """client_results raises each error in turn, then answers; returns the start time of each try."""
    tries, left = [], list(errors)

    def call(sq):
        tries.append(time.time())
        if left:
            raise left.pop(0)
        return [_fake("2501.00001", 1)]

    monkeypatch.setattr(arxiv_mod, "client_results", call)
    return tries


def _http(status):
    return arxiv.HTTPError("https://export.arxiv.org/api/query", 0, status)


@pytest.mark.parametrize("error", [_http(429), _http(503), requests.ConnectionError("x"), requests.Timeout("x")])
def test_a_passing_failure_is_retried_after_the_backoff(monkeypatch, error):
    monkeypatch.setattr(arxiv_mod, "_API_BACKOFF", (0.3, 0.3))
    tries = _failing(monkeypatch, error)
    assert _info() == "2501.00001"
    assert len(tries) == 2 and tries[1] - tries[0] >= 0.29


def test_a_lasting_429_is_explained_and_slows_the_next_process(monkeypatch):
    monkeypatch.setattr(arxiv_mod, "_API_BACKOFF", (0.1, 0.4))
    tries = _failing(monkeypatch, _http(429), _http(429), _http(429))
    with pytest.raises(arxiv_mod.ArxivError, match="limiting requests"):
        _info()
    assert len(tries) == 3
    _info()
    assert tries[3] - tries[2] >= 0.39


def test_a_bad_query_is_not_retried_and_slows_nobody(monkeypatch):
    monkeypatch.setattr(arxiv_mod, "_API_BACKOFF", (5.0, 5.0))
    tries = _failing(monkeypatch, _http(400))
    with pytest.raises(arxiv_mod.ArxivError, match="HTTP 400"):
        _info()
    _info()
    assert len(tries) == 2 and tries[1] - tries[0] < 1


def test_the_backoff_survives_a_killed_process(monkeypatch):
    class Killed(BaseException):
        pass

    monkeypatch.setattr(arxiv_mod, "_API_GAP", 0.4)
    tries = _failing(monkeypatch, Killed())
    with pytest.raises(Killed):
        _info()
    _info()
    assert tries[1] - tries[0] >= 0.39


def test_parallel_requests_keep_the_gap_and_share_an_answer(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    monkeypatch.setattr(arxiv_mod, "_API_GAP", 0.3)
    tries = _failing(monkeypatch)
    ids = ["2501.00001", "2501.00001", "2501.00002", "2501.00003"]
    with ThreadPoolExecutor(4) as pool:  # each call opens its own lock file handle, as a process would
        list(pool.map(_info, ids))
    assert len(tries) == 3  # the same question is asked once
    assert all(b - a >= 0.29 for a, b in itertools.pairwise(sorted(tries)))


def test_a_queue_behind_a_failing_arxiv_blames_arxiv(monkeypatch):
    import fcntl

    monkeypatch.setattr(arxiv_mod, "_API_BACKOFF", (0.01, 5.0))
    tries = _failing(monkeypatch, _http(503), _http(503), _http(503))
    monkeypatch.setattr(arxiv_mod, "_DEADLINE", 0.3)
    for _ in range(2):  # the second never sends: the wait left by the first is past its deadline
        with pytest.raises(arxiv_mod.ArxivError, match="HTTP 503"):
            _info()
    assert len(tries) == 2
    with open(arxiv_mod.cache_dir() / "arxiv-api.lock", "a+") as other:
        fcntl.flock(other, fcntl.LOCK_EX)
        with pytest.raises(arxiv_mod.ArxivError, match="HTTP 503"):
            _info()


@pytest.mark.parametrize("n", [0, 1001])  # the arxiv library reads 0 as no limit
def test_search_refuses_what_one_request_cannot_return(n):
    with pytest.raises(ValueError, match="1 to 1000"):
        arxiv_mod.search("x", max_results=n)


def test_cli_search_over_the_limit_is_a_usage_error():
    import json

    from typer.testing import CliRunner

    from ko.cli import app

    r = CliRunner().invoke(app, ["arxiv", "search", "x", "-n", "1001", "--json"])
    assert r.exit_code == 2 and json.loads(r.stderr)["code"] == "usage"


def test_a_long_queue_gives_up_with_a_reason(monkeypatch, capsys):
    import fcntl

    monkeypatch.setattr(arxiv_mod, "_DEADLINE", 0.3)
    with open(arxiv_mod.cache_dir() / "arxiv-api.lock", "a+") as other:
        fcntl.flock(other, fcntl.LOCK_EX)
        with pytest.raises(arxiv_mod.ArxivError, match="too many ko searches"):
            _info()
    assert capsys.readouterr().err == ""  # not a terminal: stderr holds only the error


def test_authors_come_from_the_abstract_page(monkeypatch):
    import httpx2 as httpx

    page = (
        '<meta name="citation_author" content="Vaswani, Ashish" />'
        '<meta name="citation_author" content="O&#39;Neil, Pat" />'
        '<meta name="citation_author" content="" /><meta name="citation_author" content="ATLAS Collaboration" />'
    )
    monkeypatch.setattr(httpx, "get", lambda url, **kw: httpx.Response(200, html=page, request=httpx.Request("GET", url)))
    assert arxiv_mod._page_authors("1706.03762") == ["Ashish Vaswani", "Pat O'Neil", "ATLAS Collaboration"]

    def down(url, **kw):
        raise httpx.ConnectError("down")

    monkeypatch.setattr(httpx, "get", down)
    assert arxiv_mod._page_authors("1706.03762") is None
    md = 'authors: ["Ashish Vaswani", "Affiliation:"]'
    assert arxiv_mod._patch_authors(md, None) == md  # arxiv2md's line stays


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


def _feed(total, *ids):
    entries = "".join(
        f"<entry><id>http://arxiv.org/abs/{i}v1</id><title>t</title><summary>s</summary>"
        "<updated>2025-01-01T00:00:00Z</updated><published>2025-01-01T00:00:00Z</published></entry>"
        for i in ids
    )
    return (
        '<feed xmlns="http://www.w3.org/2005/Atom" xmlns:opensearch="http://a9.com/-/spec/opensearch/1.1/">'
        f"<opensearch:totalResults>{total}</opensearch:totalResults>{entries}</feed>"
    ).encode()


def test_a_query_is_one_request_even_when_arxiv_counts_more_than_it_sends(monkeypatch, capsys):
    urls = []

    def send(self, method, url, **kw):
        urls.append(url)
        resp = requests.Response()
        resp.status_code, resp._content = 200, _feed(15, "2501.00001", "2501.00002")
        return resp

    monkeypatch.setattr(requests.Session, "request", send)
    assert [r.short_id for r in search("x", max_results=300)] == ["2501.00001v1", "2501.00002v1"]
    assert len(urls) == 1 and "max_results=300" in urls[0]
    assert "there may be more" in capsys.readouterr().err
    search("x", max_results=300)
    assert len(urls) == 2  # a cut-short answer isn't cached
    search("x", max_results=2)
    search("x", max_results=2)
    assert len(urls) == 3  # a full one is


def test_requests_have_a_timeout(monkeypatch):
    seen = {}

    def slow(self, method, url, **kw):
        seen.update(kw)
        raise requests.Timeout("slow")

    monkeypatch.setattr(requests.Session, "request", slow)
    with pytest.raises(requests.Timeout):
        list(arxiv_mod.client_results(arxiv.Search(query="x", max_results=5)))
    assert seen["timeout"] == arxiv_mod._API_TIMEOUT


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
    monkeypatch.setattr(arxiv_mod, "_page_authors", lambda pid: ["Clean Author"])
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
