"""Offline tests for ko.papers — pure logic only, no network."""

import pytest

from ko import fetch, papers

# --- id resolution ---


@pytest.mark.parametrize(
    "ref,expected",
    [
        ("10.1002/jemt.20118", "doi:10.1002/jemt.20118"),
        ("doi:10.1002/jemt.20118", "doi:10.1002/jemt.20118"),
        ("https://doi.org/10.1002/jemt.20118", "doi:10.1002/jemt.20118"),
        ("2401.12345", "arxiv:2401.12345"),
        ("2401.12345v2", "arxiv:2401.12345"),
        ("https://arxiv.org/abs/2401.12345", "arxiv:2401.12345"),
        ("https://arxiv.org/pdf/2401.12345v1", "arxiv:2401.12345"),
        ("W2036113194", "W2036113194"),
        ("https://openalex.org/W2036113194", "W2036113194"),
    ],
)
def test_resolve_id(ref, expected):
    assert papers._resolve_id(ref) == expected


def test_resolve_id_rejects_garbage():
    with pytest.raises(ValueError):
        papers._resolve_id("not a paper")


@pytest.mark.parametrize(
    "ref,expected",
    [
        ("2401.12345", "arXiv:2401.12345"),
        ("https://arxiv.org/abs/2401.12345", "arXiv:2401.12345"),
        ("10.1002/jemt.20118", "DOI:10.1002/jemt.20118"),
    ],
)
def test_s2_id(ref, expected):
    assert papers._s2_id(ref) == expected


# --- abstract reconstruction ---


def test_reconstruct_abstract():
    inv = {"studied.": [3], "Graphene": [0], "is": [1], "widely": [2]}
    assert papers._reconstruct_abstract(inv) == "Graphene is widely studied."


def test_reconstruct_abstract_repeated_word():
    inv = {"the": [0, 2], "more": [1], "merrier": [3]}
    assert papers._reconstruct_abstract(inv) == "the more the merrier"


def test_reconstruct_abstract_empty():
    assert papers._reconstruct_abstract(None) == ""
    assert papers._reconstruct_abstract({}) == ""


# --- work parsing ---


def test_work_minimal():
    w = papers._work({"id": "https://openalex.org/W123", "title": "T\nT2"})
    assert w.openalex_id == "W123"
    assert w.title == "T T2"  # newlines flattened
    assert w.doi == ""
    assert w.oa_status == "closed"
    assert w.authors == []
    assert w.doi_url == ""


def test_work_full():
    w = papers._work(
        {
            "id": "https://openalex.org/W2036113194",
            "doi": "https://doi.org/10.1002/jemt.20118",
            "title": "eXfoliator",
            "publication_year": 2004,
            "cited_by_count": 743,
            "open_access": {"is_oa": True, "oa_status": "green", "oa_url": "https://x/pdf"},
            "primary_location": {"source": {"display_name": "Microscopy Res."}},
            "authorships": [
                {"author": {"display_name": "A One"}},
                {"author": {}},  # missing display_name is skipped
            ],
            "referenced_works": ["https://openalex.org/W1", "https://openalex.org/W2"],
        }
    )
    assert w.doi == "10.1002/jemt.20118"  # prefix stripped
    assert w.doi_url == "https://doi.org/10.1002/jemt.20118"
    assert w.oa_status == "green"
    assert w.journal == "Microscopy Res."
    assert w.authors == ["A One"]
    assert w.referenced_works == ["W1", "W2"]


def test_work_null_locations():
    # OpenAlex ships explicit nulls for missing locations/oa
    w = papers._work({"id": "x", "primary_location": None, "open_access": None})
    assert w.journal == ""
    assert w.oa_url == ""
    assert w.oa_pdf_urls == []
    assert w.full_text_urls == []


def test_oa_pdf_urls_dedup_and_order():
    d = {
        "best_oa_location": {"is_oa": True, "pdf_url": "https://repo/best.pdf"},
        "locations": [
            {"is_oa": True, "pdf_url": "https://repo/best.pdf"},  # dupe of best → dropped
            {"is_oa": True, "pdf_url": "https://mirror/other.pdf"},
            {"is_oa": False, "pdf_url": "https://paywalled/x.pdf"},  # not OA → skipped
            {"is_oa": True, "pdf_url": None},  # no pdf → skipped
        ],
    }
    assert papers._oa_pdf_urls(d) == [
        "https://repo/best.pdf",
        "https://mirror/other.pdf",
    ]


def test_full_text_urls_appends_landing_page():
    w = papers._work(
        {
            "id": "x",
            "open_access": {"oa_url": "https://publisher/landing"},
            "best_oa_location": {"is_oa": True, "pdf_url": "https://repo/paper.pdf"},
        }
    )
    # direct PDF first, landing page last
    assert w.full_text_urls == ["https://repo/paper.pdf", "https://publisher/landing"]


def test_full_text_urls_no_dupe_when_oa_url_is_the_pdf():
    w = papers._work(
        {
            "id": "x",
            "open_access": {"oa_url": "https://repo/paper.pdf"},
            "best_oa_location": {"is_oa": True, "pdf_url": "https://repo/paper.pdf"},
        }
    )
    assert w.full_text_urls == ["https://repo/paper.pdf"]


# --- fetch DOI routing regex ---


@pytest.mark.parametrize(
    "url,doi",
    [
        ("https://doi.org/10.1002/jemt.20118", "10.1002/jemt.20118"),
        ("http://dx.doi.org/10.3390/nano12071098", "10.3390/nano12071098"),
        ("doi:10.1002/jemt.20118", "10.1002/jemt.20118"),
        ("10.1002/jemt.20118", "10.1002/jemt.20118"),
    ],
)
def test_fetch_doi_re_matches(url, doi):
    m = fetch._DOI_RE.search(url)
    assert m and m.group(1) == doi


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com/article/12345",
        "https://arxiv.org/abs/2401.12345",
        "https://example.com/price-is-10.99/deal",  # 10.99 has no /suffix
    ],
)
def test_fetch_doi_re_ignores(url):
    assert fetch._DOI_RE.search(url) is None


# --- cites W-id existence check ---


def test_cites_wid_fetches_work_to_validate(monkeypatch):
    """cites() must hit /works/W<id> to validate existence before filtering, so a bogus
    W-id raises a RuntimeError rather than silently returning an empty list."""
    fetched = []

    def fake_get(path, params=None):
        fetched.append(path)
        if "/works/W99999999" in path and (params is None or "filter" not in params):
            raise RuntimeError("OpenAlex has no record for W99999999")
        return {"results": []}

    monkeypatch.setattr(papers, "_get", fake_get)
    with pytest.raises(RuntimeError, match="W99999999"):
        papers.cites("W99999999")
    # The existence-check fetch must have been attempted
    assert any("W99999999" in p for p in fetched)


def test_papers_404_raises_lookup_error_and_cli_not_found(monkeypatch):
    """OpenAlex 404 maps to LookupError so `ko papers get --json` gets `code: "not_found"`."""
    import json

    import httpx2 as httpx
    from typer.testing import CliRunner

    from ko.cli import app

    def fake_get(url, **kw):
        return httpx.Response(404, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "get", fake_get)
    with pytest.raises(LookupError, match="OpenAlex has no record"):
        papers.get("10.1234/missing")

    r = CliRunner().invoke(app, ["papers", "get", "10.1234/missing", "--json"])
    assert r.exit_code == 1
    assert json.loads(r.stderr)["code"] == "not_found"


def test_papers_search_filters_sort_oa_and_abstracts(monkeypatch):
    seen = {}

    def fake_get(path, params=None):
        seen["path"], seen["params"] = path, params
        return {
            "results": [
                {
                    "id": "https://openalex.org/W42",
                    "doi": "https://doi.org/10.1016/j.atmosenv.2025.001",
                    "title": "PM2.5 forecasting in Lahore",
                    "publication_year": 2025,
                    "cited_by_count": 12,
                    "open_access": {"oa_status": "gold", "oa_url": "https://oa/paper.pdf"},
                    "primary_location": {"source": {"display_name": "Atmospheric Environment"}},
                    "authorships": [{"author": {"display_name": "S. Ali"}}],
                    "abstract_inverted_index": {"Lahore": [0], "PM2.5": [1]},
                }
            ]
        }

    monkeypatch.setattr(papers, "_get", fake_get)
    works = papers.search(
        "lahore pm2.5",
        n=5,
        since=2022,
        until=2026,
        sort="cited",
        oa_only=True,
        kind="article",
        with_abstract=True,
    )
    assert len(works) == 1
    assert works[0].abstract == "Lahore PM2.5"
    assert works[0].as_json()["doi_url"] == "https://doi.org/10.1016/j.atmosenv.2025.001"
    f = seen["params"]["filter"]
    assert "type:article" in f
    assert "search" not in seen["params"]  # full-text matching buries the paper asked for
    assert seen["params"]["search.title_abstract_keywords"] == "lahore pm2.5"
    assert "from_publication_date:2022-01-01" in f
    assert "to_publication_date:2026-12-31" in f
    assert "is_oa:true" in f
    assert seen["params"]["sort"] == "cited_by_count:desc"
    assert "abstract_inverted_index" in seen["params"]["select"]


def test_papers_search_and_cites_validation(monkeypatch):
    import json

    from typer.testing import CliRunner

    from ko.cli import app

    with pytest.raises(ValueError, match="invalid --sort"):
        papers.search("x", sort="bogus")
    with pytest.raises(ValueError, match="invalid --type"):
        papers.search("x", kind="podcast")
    with pytest.raises(ValueError, match="cannot be after"):
        papers.search("x", since=2026, until=2022)

    r = CliRunner().invoke(app, ["papers", "search", "pm2.5", "--sort", "bogus", "--json"])
    assert r.exit_code == 2
    assert json.loads(r.stderr)["code"] == "usage"


def test_papers_cites_supports_since_and_recent(monkeypatch):
    calls = []

    def fake_get(path, params=None):
        calls.append((path, params))
        if path.startswith("/works/"):
            return {"id": "https://openalex.org/W77"}
        return {"results": []}

    monkeypatch.setattr(papers, "_get", fake_get)
    papers.cites("W77", n=5, since=2024, sort="recent", oa_only=True)
    _, params = calls[-1]
    assert "cites:W77" in params["filter"]
    assert "from_publication_date:2024-01-01" in params["filter"]
    assert "is_oa:true" in params["filter"]
    assert params["sort"] == "publication_date:desc"


def test_papers_bibtex_doi_and_openalex_fallback(monkeypatch):
    import httpx2 as httpx

    monkeypatch.setattr(
        httpx,
        "get",
        lambda url, **kw: httpx.Response(200, text="@article{ali2025, title={PM2.5}}", request=httpx.Request("GET", url)),
    )
    assert papers.bibtex("10.1016/j.atmosenv.2025.001").startswith("@article{ali2025")

    # doi.org fails → falls back to OpenAlex metadata synthesis
    monkeypatch.setattr(
        httpx,
        "get",
        lambda url, **kw: httpx.Response(404, request=httpx.Request("GET", url)),
    )
    monkeypatch.setattr(
        papers,
        "_get",
        lambda path, params=None: {
            "id": "https://openalex.org/W42",
            "doi": "https://doi.org/10.1016/j.atmosenv.2025.001",
            "title": "PM2.5 Forecasting in Lahore",
            "publication_year": 2025,
            "primary_location": {"source": {"display_name": "Atmospheric Environment"}},
            "authorships": [{"author": {"display_name": "Sana Ali"}}],
        },
    )
    bib = papers.bibtex("W42")
    assert bib.startswith("@article{ali2025pm25")
    assert "author = {Sana Ali}" in bib
    assert "journal = {Atmospheric Environment}" in bib


def _openalex(monkeypatch, status, body, key=None):
    """Answer every OpenAlex call with (status, body); returns the calls made."""
    import httpx2 as httpx

    monkeypatch.setenv("OPENALEX_API_KEY", key) if key else monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    calls = []

    def fake_get(url, **kw):
        calls.append((url, kw))
        return httpx.Response(status, json=body, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "get", fake_get)
    monkeypatch.setattr(papers.time, "sleep", lambda s: None)
    return calls


def test_openalex_key_goes_in_the_header_not_the_url(monkeypatch):
    calls = _openalex(monkeypatch, 200, {"results": []}, key="sekret")
    papers.search("x")
    url, kw = calls[0]
    assert kw["headers"] == {"Authorization": "Bearer sekret"}
    assert "sekret" not in url + str(kw["params"])


@pytest.mark.parametrize(
    "status,body,key,says,code",
    [
        (429, {"reason": "daily_budget"}, None, "settings/api-key", "config"),
        (429, {"reason": "daily_budget"}, "k", "midnight UTC", "upstream"),
    ],
)
def test_openalex_refusals_fail_at_once(monkeypatch, status, body, key, says, code):
    calls = _openalex(monkeypatch, status, body, key=key)
    with pytest.raises(papers.PapersError, match=says) as e:
        papers.search("x")
    assert e.value.code == code
    assert len(calls) == 1  # waiting a second can't help


@pytest.mark.parametrize(
    "status,body,says",
    [(401, {"error": "Invalid or missing API key"}, "doesn't recognise"), (403, {"code": "key_not_activated"}, "isn't active yet")],
)
def test_a_bad_openalex_key_stops_an_agent_too(monkeypatch, status, body, says):
    from ko.agents import _toolsets
    from ko.config import MissingKeyError

    _openalex(monkeypatch, status, body, key="k")
    with pytest.raises(MissingKeyError, match=says):
        _toolsets.papers_search("x")


def test_openalex_per_second_limit_still_retries(monkeypatch):
    calls = _openalex(monkeypatch, 429, {"reason": "per_second"})
    with pytest.raises(papers.PapersError, match="fewer searches at once"):
        papers.search("x")
    assert len(calls) == 10


def test_search_covers_conference_papers_by_default(monkeypatch):
    seen = {}
    monkeypatch.setattr(papers, "_get", lambda path, params=None: seen.update(params) or {"results": []})
    papers.search("attention is all you need")
    assert seen["filter"] == "is_traditional:true,is_retracted:false"  # "Attention Is All You Need" is a conference-paper
    papers.search("x", kind="conference-paper")
    assert seen["filter"] == "type:conference-paper,is_retracted:false"


def test_bibtex_for_an_arxiv_id_uses_arxivs_own_doi(monkeypatch):
    import httpx2

    asked = []

    def get(url, **kw):
        asked.append(url)
        return httpx2.Response(200, text="@misc{x}", request=httpx2.Request("GET", url))

    monkeypatch.setattr(httpx2, "get", get)
    assert papers.bibtex("2612.19084") == "@misc{x}"
    assert asked == ["https://doi.org/10.48550/arXiv.2612.19084"]  # and no OpenAlex call


def test_semantic_search_sends_only_what_openalex_accepts(monkeypatch):
    seen = {}
    monkeypatch.setattr(papers, "_get", lambda path, params=None: seen.update(params) or {"results": []})
    papers.search("do planning rules raise prices", semantic=True, since=2020, oa_only=True, n=50)
    assert seen["search.semantic"] == "do planning rules raise prices"
    assert "sort" not in seen and "search.title_abstract_keywords" not in seen
    types = "type:" + "|".join(papers.WORK_TYPES)
    assert seen["filter"] == f"{types},is_retracted:false,publication_year:2020-,is_oa:true"


@pytest.mark.parametrize("kw,says", [({"n": 51}, "at most 50"), ({"sort": "cited"}, "closest match first"), ({"since": 20}, "4-digit")])
def test_semantic_search_refuses_what_it_cannot_do(kw, says):
    with pytest.raises(ValueError, match=says):
        papers.search("x", semantic=True, **kw)


def test_openalex_says_why_it_rejected_a_query(monkeypatch):
    calls = _openalex(monkeypatch, 400, {"error": "Invalid query", "message": "Your search is too long"})
    with pytest.raises(papers.PapersError, match="too long") as e:
        papers.search("x")
    assert e.value.code == "usage" and len(calls) == 1


@pytest.mark.parametrize(
    "title,retracted,shown",
    [
        ("Hydroxychloroquine and azithromycin", True, "RETRACTED: Hydroxychloroquine and azithromycin"),
        ("RETRACTED ARTICLE: Pluripotency", True, "RETRACTED ARTICLE: Pluripotency"),
        ("Fine", False, "Fine"),
        ("Unknown", None, "Unknown"),
    ],
)
def test_a_retracted_paper_says_so(monkeypatch, title, retracted, shown):
    import json

    from typer.testing import CliRunner

    from ko.cli import app

    runner = CliRunner()
    row = {"id": "https://openalex.org/W1", "title": title, "is_retracted": retracted}
    monkeypatch.setattr(papers, "_get", lambda path, params=None: {"results": [row]} if path == "/works" else row)
    monkeypatch.setattr(papers, "_s2_tldr", lambda doi: "")
    assert shown in runner.invoke(app, ["papers", "cites", "W1"]).stdout.split("\t")
    assert runner.invoke(app, ["papers", "get", "W1"]).stdout.startswith(shown)
    assert json.loads(runner.invoke(app, ["papers", "cites", "W1", "--json"]).stdout)[0]["is_retracted"] is retracted


def test_papers_get_keeps_a_whole_paper_marked_paid_and_skips_a_preview(monkeypatch):
    from typer.testing import CliRunner

    from ko.cli import app

    paper = papers.Work("W1", "10.1/x", "A paper", 2026, 0, "bronze", "https://publisher/x", "J")
    monkeypatch.setattr(papers, "get", lambda ref: paper)

    def run(length, warning):
        monkeypatch.setattr(fetch, "fetch", lambda url, **kw: fetch.Fetched("t" * length, "live", warning=warning))
        return CliRunner().invoke(app, ["papers", "get", "10.1/x"])

    whole = run(40_000, fetch.PAID)
    assert whole.stdout.startswith("ttt") and fetch.PAID in whole.stderr  # kept, and still says so
    assert run(40_000, f"{fetch.RETRACTED} · {fetch.PAID}").stdout.startswith("ttt")
    paper.oa_pdf_urls = ["https://repo/marked.pdf"]  # tried first; a copy with no mark still wins
    copies = {"https://repo/marked.pdf": fetch.Fetched("m" * 40_000, "pdf", warning=fetch.PAID), paper.oa_url: fetch.Fetched("clean", "live")}
    monkeypatch.setattr(fetch, "fetch", lambda url, **kw: copies[url])
    assert CliRunner().invoke(app, ["papers", "get", "10.1/x"]).stdout.startswith("clean")
    paper.oa_pdf_urls = []
    preview = run(900, fetch.PAID)
    assert "A paper" in preview.stdout and "skipped https://publisher/x" in preview.stderr
    assert "skipped" in run(40_000, "short page: it may be a landing page").stderr
