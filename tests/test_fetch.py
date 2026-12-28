"""Offline tests for ko.fetch — routing logic + extraction, no network."""

import json
import socket

import httpx2 as httpx
import pytest
from typer.testing import CliRunner

from ko import fetch
from ko.cli import app

runner = CliRunner()


def _fake_fetch(**by_url):
    """Build a fetch() replacement: known URL → its Fetched, unknown → raises (a failed fetch)."""

    def fake(url, **kw):
        if url in by_url:
            return by_url[url]
        raise RuntimeError("dead link")

    return fake


def test_arxiv_id_detection():
    assert fetch._arxiv_id("https://arxiv.org/abs/2412.20138") == "2412.20138"
    assert fetch._arxiv_id("https://arxiv.org/html/2412.20138v2") == "2412.20138"
    # /pdf/ deliberately does NOT match — those fall through to the PDF parser
    assert fetch._arxiv_id("https://arxiv.org/pdf/2412.20138v2") is None
    assert fetch._arxiv_id("https://example.com/paper.pdf") is None


def test_reddit_mirror_rewrites_known_hosts():
    # straight host swap per mirror, path + query preserved, ladder order
    out = fetch._reddit_mirrors("https://www.reddit.com/r/Python/comments/abc/title/?x=1")
    assert out == [
        "https://safereddit.com/r/Python/comments/abc/title/?x=1",
        "https://reddit.synth.download/r/Python/comments/abc/title/?x=1",
    ]
    for host in ("reddit.com", "old.reddit.com", "np.reddit.com", "m.reddit.com"):
        out = fetch._reddit_mirrors(f"https://{host}/r/x/comments/1/t/")
        assert out[0] == "https://safereddit.com/r/x/comments/1/t/"


def test_reddit_mirrors_pass_through_non_reddit_and_short_links():
    # non-reddit, redd.it short links, and /s/ share links are left for the normal path
    assert fetch._reddit_mirrors("https://example.com/r/Python/comments/abc/") is None
    assert fetch._reddit_mirrors("https://redd.it/abc123") is None
    assert fetch._reddit_mirrors("https://www.reddit.com/r/Python/s/xYz123") is None


def test_reddit_mirror_ladder_is_config_overridable(monkeypatch):
    # instance churn is THE failure mode — a dead ladder must be swappable without a release
    monkeypatch.setenv("KO_REDDIT_MIRRORS", "mine.example, other.example")
    out = fetch._reddit_mirrors("https://www.reddit.com/r/x/comments/1/t/")
    assert out == [
        "https://mine.example/r/x/comments/1/t/",
        "https://other.example/r/x/comments/1/t/",
    ]


def test_reddit_route_sets_source_and_note(monkeypatch):
    # a live reddit fetch routes through the ladder; source + note name WHICH mirror
    # served — a rotation makes the note load-bearing for debugging
    def fake_get(url, **kw):
        assert url.startswith(("https://safereddit.com/", "https://reddit.synth.download/"))
        assert not url.startswith("https://www.reddit.com")  # never reddit itself
        html = (
            "<html><head><title>T</title></head><body><article><h1>Thread</h1>"
            '<a href="/r/Python/comments/abc/title/">permalink</a>'
            "<p>A long enough comment body that trafilatura keeps it as real content "
            "rather than discarding it as boilerplate navigation or footer noise.</p>"
            "</article></body></html>"
        )
        return httpx.Response(200, html=html, request=httpx.Request("GET", url))

    monkeypatch.setattr(fetch.httpx, "get", fake_get)
    r = fetch.fetch("https://www.reddit.com/r/Python/comments/abc/title/")
    assert r.source == "reddit-mirror"
    assert "safereddit.com" in r.note  # substitution is visible/debuggable


def test_reddit_ladder_falls_through_a_dead_first_mirror(monkeypatch):
    # first mirror up-but-empty (churned/blocked/challenge page), second serves —
    # first non-empty EXTRACT wins, not first 200
    def fake_get(url, **kw):
        if url.startswith("https://safereddit.com/"):
            # a challenge page: 200, but nothing extractable (script-only body)
            return httpx.Response(
                200, html="<html><body><script>var x=1;</script></body></html>",
                request=httpx.Request("GET", url),
            )
        html = (
            "<html><head><title>T</title></head><body><article><h1>Thread</h1>"
            '<a href="/r/Python/comments/abc/title/">permalink</a>'
            "<p>A long enough comment body that trafilatura keeps it as real content "
            "rather than discarding it as boilerplate navigation or footer noise.</p>"
            "</article></body></html>"
        )
        return httpx.Response(200, html=html, request=httpx.Request("GET", url))

    monkeypatch.setattr(fetch.httpx, "get", fake_get)
    r = fetch.fetch("https://www.reddit.com/r/Python/comments/abc/title/")
    assert r.source == "reddit-mirror"
    assert "reddit.synth.download" in r.note  # the SECOND mirror served this one


def test_reddit_mirror_dead_falls_back_to_wayback_of_original(monkeypatch):
    # every mirror down → recover via Wayback of the ORIGINAL reddit url, never a mirror
    def dead_get(url, **kw):
        return httpx.Response(404, request=httpx.Request("GET", url))

    monkeypatch.setattr(fetch.httpx, "get", dead_get)
    seen = {}

    def fake_wayback(url, date):
        seen["url"] = url
        return fetch.Fetched("archived thread", "wayback")

    monkeypatch.setattr(fetch, "_wayback", fake_wayback)
    r = fetch.fetch("https://www.reddit.com/r/Python/comments/abc/title/")
    assert r.source == "wayback"
    assert seen["url"] == "https://www.reddit.com/r/Python/comments/abc/title/"  # original


def test_wikipedia_route_uses_extract_api(monkeypatch):
    # the api.php call, not the article HTML page — routing must never hit /wiki/ directly
    def fake_get(url, **kw):
        assert url == "https://en.wikipedia.org/w/api.php"
        assert kw["params"]["titles"] == "BYD Auto"  # underscore -> space, decoded from URL
        assert kw["params"]["explaintext"] == 1
        body = {"query": {"pages": {"123": {"extract": "BYD Auto is a car company.\n\n== History ==\nText."}}}}
        return httpx.Response(200, json=body, request=httpx.Request("GET", url))

    monkeypatch.setattr(fetch.httpx, "get", fake_get)
    r = fetch.fetch("https://en.wikipedia.org/wiki/BYD_Auto")
    assert r.source == "live" and "wikipedia extract" in r.note
    assert "== History ==" in r.text and "BYD Auto is a car company" in r.text


def test_wikipedia_namespace_pages_fall_through(monkeypatch):
    # Talk:/Category:/etc. aren't articles — must never reach the extract API
    calls = []

    def fake_get(url, **kw):
        calls.append(url)
        assert "api.php" not in url  # would mean we wrongly tried the extract API
        html = "<html><body><article><p>talk page content here, long enough.</p></article></body></html>"
        return httpx.Response(200, html=html, request=httpx.Request("GET", url))

    monkeypatch.setattr(fetch.httpx, "get", fake_get)
    fetch.fetch("https://en.wikipedia.org/wiki/Talk:BYD_Auto")
    assert calls  # the generic path ran instead


def test_wikipedia_missing_extract_falls_through_to_generic(monkeypatch):
    # extract API says the page doesn't exist -> generic path still gets a shot, not an error
    calls = []

    def fake_get(url, **kw):
        if url.endswith(".md"):
            return httpx.Response(404, request=httpx.Request("GET", url))
        calls.append(url)
        if "api.php" in url:
            body = {"query": {"pages": {"-1": {"missing": True}}}}
            return httpx.Response(200, json=body, request=httpx.Request("GET", url))
        html = "<html><body><article><p>fallback page content, long enough to keep.</p></article></body></html>"
        return httpx.Response(200, html=html, request=httpx.Request("GET", url))

    monkeypatch.setattr(fetch.httpx, "get", fake_get)
    r = fetch.fetch("https://en.wikipedia.org/wiki/Some_Missing_Page")
    assert len(calls) == 2  # tried the extract API, then fell through
    assert r.source == "live" and "wikipedia extract" not in r.note


def test_pdf_name_sanitized():
    assert (
        fetch._pdf_name("https://x.com/a/My Paper (final).pdf")
        == "My_Paper__final_.pdf"
    )
    assert fetch._pdf_name("https://x.com/report") == "report.pdf"
    assert fetch._pdf_name("https://x.com/") == "download.pdf"


def _archive(monkeypatch, timemap: int, page: httpx.Response):
    monkeypatch.setattr(fetch.httpx, "head", lambda url, **kw: httpx.Response(timemap))
    monkeypatch.setattr(fetch.httpx, "get", lambda url, **kw: page)


def test_archive_is_no_capture_is_the_timemap_404(monkeypatch):
    _archive(monkeypatch, 404, httpx.Response(500))  # the capture page is never asked for
    with pytest.raises(RuntimeError, match="no archive.today capture"):
        fetch._archive_is("https://example.com/never")


def test_archive_is_detects_captcha_block(monkeypatch):
    _archive(monkeypatch, 200, httpx.Response(429, text="<html>please solve the CAPTCHA</html>"))
    with pytest.raises(RuntimeError, match="CAPTCHA"):
        fetch._archive_is("https://example.com/paywalled")


def test_archive_is_detects_the_200_recaptcha_page(monkeypatch):
    # archive.li's real block page: 200, title = the host, a g-recaptcha div (2026-12-10)
    page = '<html><title>archive.li</title>' + "x" * 3000 + '<div id="g-recaptcha"></div></html>'
    _archive(monkeypatch, 200, httpx.Response(200, text=page))
    with pytest.raises(RuntimeError, match="CAPTCHA"):
        fetch._archive_is("https://www.economist.com/leaders/x")


def test_archive_is_keeps_a_capture_that_embeds_a_recaptcha_form(monkeypatch):
    page = "<html><title>A long read</title>" + "<p>story</p>" * 1000 + '<div class="g-recaptcha"></div></html>'
    _archive(monkeypatch, 200, httpx.Response(200, text=page, request=httpx.Request("GET", "https://archive.li/x")))
    article = "A long read about something real. " * 20
    monkeypatch.setattr(fetch, "_extract", lambda html, url: article)
    assert article.strip() in fetch._archive_is("https://example.com/story").text


def test_archive_is_refuses_a_200_block_page(monkeypatch):
    # the text ko once returned as an Economist article (2026-12-10)
    text = (
        "## What can I do to prevent this in the future?\n\nIf you are on a personal connection, like"
        " at home, you can run an anti-virus scan on your device to make sure it is not infected with"
        " malware."
    )
    _archive(monkeypatch, 200, httpx.Response(200, text="<html></html>", request=httpx.Request("GET", "https://archive.li/x")))
    monkeypatch.setattr(fetch, "_extract", lambda html, url: text)
    with pytest.raises(RuntimeError, match="block page"):
        fetch._archive_is("https://www.economist.com/leaders/x")


def test_rescue_prefers_the_browser_even_when_an_archive_answers_first(monkeypatch):
    import time

    monkeypatch.setattr(fetch.shutil, "which", lambda name: "/bin/agent-browser")
    monkeypatch.setenv("EXA_API_KEY", "k")

    def slow_browser(url):
        time.sleep(0.2)
        return fetch.Fetched("live page", "browser")

    monkeypatch.setattr(fetch, "_browser", slow_browser)
    monkeypatch.setattr(fetch, "_exa", lambda url: fetch.Fetched("exa copy", "exa"))
    monkeypatch.setattr(fetch, "_archive_is", lambda url: fetch.Fetched("old capture", "archive.is"))
    monkeypatch.setattr(fetch, "_wayback", lambda url, date: fetch.Fetched("older", "wayback"))
    r = fetch._rescue("https://example.com/x", None, dead=False, why="refused (403)")
    assert r.source == "browser"


def test_rescue_falls_through_failures_and_names_them_all(monkeypatch):
    monkeypatch.setattr(fetch.shutil, "which", lambda name: None)  # no agent-browser
    monkeypatch.delenv("EXA_API_KEY", raising=False)
    monkeypatch.setattr(fetch, "_archive_is", lambda url: (_ for _ in ()).throw(RuntimeError("captcha")))
    monkeypatch.setattr(fetch, "_wayback", lambda url, date: fetch.Fetched("recovered", "wayback"))
    assert fetch._rescue("https://example.com/x", None, dead=False, why="w").source == "wayback"
    monkeypatch.setattr(fetch, "_wayback", lambda url, date: (_ for _ in ()).throw(RuntimeError("no capture")))
    with pytest.raises(RuntimeError, match=r"refused \(403\).*archive.today: captcha; wayback: no capture"):
        fetch._rescue("https://example.com/x", None, dead=False, why="refused (403)")


def test_fetch_cache_reuses_then_fresh_refetches(monkeypatch):
    calls = []

    def fake_get(url, **kw):
        if url.endswith(".md"):
            return httpx.Response(404, request=httpx.Request("GET", url))
        calls.append(url)
        html = "<html><body><article><p>a page body long enough to extract.</p></article></body></html>"
        return httpx.Response(200, html=html, request=httpx.Request("GET", url))

    monkeypatch.setattr(fetch.httpx, "get", fake_get)
    first = fetch.fetch("https://example.com/c")
    again = fetch.fetch("https://example.com/c")
    assert len(calls) == 1 and again.text == first.text and again.note.startswith("cached 0m ago")
    fetch.fetch("https://example.com/c", fresh=True)
    assert len(calls) == 2


_PROSE = "<p>" + "A long enough paragraph that trafilatura treats it as real content. " * 6 + "</p>"


def _page(block: str) -> str:
    return f"<html><body><article><h1>Guide</h1>{_PROSE}{block}{_PROSE}</article></body></html>"


@pytest.mark.parametrize(
    "block",
    [
        pytest.param(  # mkdocs-material: an anchor on every line
            '<div class="highlight"><pre><span></span><code>'
            '<a id="l1" name="l1" href="#l1"></a>uv build\n<a id="l2" name="l2" href="#l2"></a>uv publish\n'
            "</code></pre></div>",
            id="line-anchors",
        ),
        pytest.param("<pre><code>uv build<br>uv publish</code></pre>", id="br-lines"),
        pytest.param(
            '<pre><code><div class="ec-line"><span>uv build</span></div>'
            '<div class="ec-line"><span>uv publish</span></div></code></pre>',
            id="line-elements",
        ),
    ],
)
def test_extract_keeps_code_blocks_and_their_lines(block):
    text = fetch._extract(_page(block), "https://example.com/docs")
    assert "```" in text
    assert "uv build\nuv publish" in text


@pytest.mark.parametrize(
    "block,expected_lang",
    [
        pytest.param('<pre><code class="language-python">print(1)\nprint(2)</code></pre>', "python", id="code-language-class"),
        pytest.param('<pre class="lang-bash"><code>uv sync\nuv run pytest</code></pre>', "bash", id="pre-lang-class"),
        pytest.param('<pre data-language="ts"><code>const x: number = 1\nconst y = 2</code></pre>', "ts", id="shiki-data-language"),
        pytest.param('<div class="highlight language-rust"><pre><code>fn main() {}\n// ok</code></pre></div>', "rust", id="wrapper-language-class"),
        pytest.param('<pre lang="sql"><code>SELECT 1;\nSELECT 2;</code></pre>', "sql", id="pre-lang-attr"),
    ],
)
def test_extract_preserves_code_language_hints(block, expected_lang):
    text = fetch._extract(_page(block), "https://example.com/docs")
    assert f"```{expected_lang}\n" in text


def test_extract_survives_a_control_character_in_code():
    text = fetch._extract(_page("<pre><code>before\x0cafter\nnext</code></pre>"), "https://example.com/docs")
    assert "beforeafter" in text


def test_extract_on_empty_html_is_none():
    assert fetch._extract("", "https://example.com/docs") is None


def _site(monkeypatch, pages: dict[str, tuple[int, str, str]]) -> list[str]:
    """A fake site: URL → (status, content type, body), with every request recorded."""
    asked: list[str] = []

    def get(url, **kw):
        asked.append(str(url))
        status, kind, body = pages.get(str(url), (404, "text/html", "<html>missing</html>"))
        return httpx.Response(
            status, headers={"content-type": kind}, text=body, request=httpx.Request("GET", str(url))
        )

    monkeypatch.setattr(fetch.httpx, "get", get)
    return asked


_DOC = "https://docs.example.com/guide"
_MD = "---\ntitle: Guide\n---\n# Guide\n\n" + "Real documentation written as markdown. " * 20


def test_fetch_prefers_the_markdown_version_a_page_names(monkeypatch):
    link = '<html><head><link rel="alternate" type="text/markdown" href="/raw/guide.md"></head>'
    asked = _site(
        monkeypatch,
        {
            _DOC: (200, "text/html", link + _page("").removeprefix("<html>")),
            "https://docs.example.com/raw/guide.md": (200, "text/markdown", _MD),
        },
    )
    result = fetch.fetch(_DOC, fresh=True)
    assert result.text == _MD.strip() and "markdown version" in result.note
    assert f"{_DOC}.md" not in asked


def test_fetch_guesses_page_dot_md(monkeypatch):
    _site(
        monkeypatch,
        {_DOC: (200, "text/html", _page("")), f"{_DOC}.md": (200, "text/plain; charset=utf-8", _MD)},
    )
    assert fetch.fetch(_DOC, fresh=True).text == _MD.strip()


@pytest.mark.parametrize(
    "reply",
    [
        pytest.param((404, "text/markdown", _MD), id="error-status"),
        pytest.param((200, "text/html", _MD), id="html-type"),
        pytest.param((200, "text/plain", "<!DOCTYPE html><html>" + "x" * 900), id="html-shell"),
        pytest.param((200, "text/markdown", "# Page Not Found\n\n" + "Sorry. " * 20), id="soft-404"),
        pytest.param((200, "text/plain", "A summary, not the page. " * 5), id="too-short"),
    ],
)
def test_fetch_ignores_a_bad_markdown_answer(monkeypatch, reply):
    _site(monkeypatch, {_DOC: (200, "text/html", _page("")), f"{_DOC}.md": reply})
    assert "A long enough paragraph" in fetch.fetch(_DOC, fresh=True).text


@pytest.mark.parametrize(
    "url",
    ["https://example.com/", "https://example.com/search?q=x", "https://example.com/report.html"],
)
def test_fetch_does_not_guess_markdown_for_a_root_a_query_or_a_file(monkeypatch, url):
    asked = _site(monkeypatch, {url: (200, "text/html", _page(""))})
    fetch.fetch(url, fresh=True)
    assert asked == [url]


def test_fetch_follows_a_named_source_on_another_host_but_not_another_scheme(monkeypatch):
    head = '<html><head><link rel="alternate" type="text/markdown" href="{}"></head>'
    body = _page("").removeprefix("<html>")
    raw = "https://raw.example.org/guide.md"
    _site(monkeypatch, {_DOC: (200, "text/html", head.format(raw) + body), raw: (200, "text/plain", _MD)})
    assert fetch.fetch(_DOC, fresh=True).text == _MD.strip()
    asked = _site(monkeypatch, {_DOC: (200, "text/html", head.format("file:///etc/passwd") + body)})
    assert "A long enough paragraph" in fetch.fetch(_DOC, fresh=True).text
    assert asked == [_DOC]


def _fetch_json(args: list[str]) -> tuple[int, list[dict]]:
    r = runner.invoke(app, ["fetch", "--json", "--fresh", *args])
    return r.exit_code, json.loads(r.stdout.splitlines()[0])


@pytest.mark.parametrize(
    "status, code", [(404, "not_found"), (410, "not_found"), (403, "blocked"), (503, "blocked")]
)
def test_failed_fetch_names_why_and_live_only_asks_nobody_else(monkeypatch, status, code):
    monkeypatch.setattr(fetch, "_live_only", False)
    asked = _site(monkeypatch, {_DOC: (status, "text/html", "<html>no</html>")})
    exit_code, rows = _fetch_json(["--live-only", _DOC])
    assert exit_code == 1
    assert rows[0]["code"] == code
    assert asked == [_DOC]  # no Exa, archive or browser: the URL stayed with its own site
    assert "no fallback" not in rows[0]["error"]


def test_unreachable_is_a_network_code(monkeypatch):
    monkeypatch.setattr(fetch, "_live_only", False)

    def down(url, **kw):
        raise httpx.ConnectError("no route")

    monkeypatch.setattr(fetch.httpx, "get", down)
    _, rows = _fetch_json(["--live-only", _DOC])
    assert rows[0]["code"] == "network"


def test_live_only_skips_reddit_mirrors(monkeypatch):
    monkeypatch.setattr(fetch, "_live_only", False)
    url = "https://www.reddit.com/r/python/comments/abc123/x/"
    asked = _site(monkeypatch, {url: (403, "text/html", "<html>no</html>")})
    _, rows = _fetch_json(["--live-only", url])
    assert asked == [url] and rows[0]["code"] == "blocked"


def test_live_only_refuses_the_archives():
    r = runner.invoke(app, ["fetch", "--live-only", "--archive", _DOC])
    assert r.exit_code == 2


def test_fetch_json_has_the_page_title(monkeypatch):
    html = _page("").replace("<html>", "<html><head><title>The &amp; Guide\n | Site</title></head>")
    _site(monkeypatch, {_DOC: (200, "text/html", html)})
    _, rows = _fetch_json([_DOC])
    assert rows[0]["title"] == "The & Guide | Site"


@pytest.mark.parametrize(
    "text, title",
    [
        ('---\ndescription: x\ntitle: "From YAML"\n---\n# Heading', "From YAML"),
        ("intro\n\n## [Linked](https://x.dev#a) heading\n", "Linked heading"),
        ("no heading here", ""),
    ],
)
def test_text_title(text, title):
    assert fetch._text_title(text) == title


def test_timeout_is_its_own_code_and_covers_the_whole_url(monkeypatch):
    import threading

    release = threading.Event()
    monkeypatch.setattr(fetch, "fetch", lambda url, **kw: release.wait(5))
    with pytest.raises(fetch.FetchError) as e:
        fetch.fetch_within(0.05, _DOC)
    release.set()
    assert e.value.code == "timeout"


def test_fetch_within_returns_the_result_and_raises_the_failure(monkeypatch):
    ok = fetch.Fetched(text="hi", source="live")
    monkeypatch.setattr(fetch, "fetch", lambda url, **kw: ok)
    assert fetch.fetch_within(5, _DOC) is ok

    def fail(url, **kw):
        raise fetch.FetchError("gone", "not_found")

    monkeypatch.setattr(fetch, "fetch", fail)
    with pytest.raises(fetch.FetchError):
        fetch.fetch_within(5, _DOC)


def test_live_only_does_not_serve_a_cached_archive_copy(monkeypatch):
    monkeypatch.setattr(fetch, "_live_only", False)
    copy = fetch.Fetched(text="from an archive", source="wayback")
    monkeypatch.setattr(fetch, "_fetch", lambda *a, **k: copy)
    assert fetch.fetch(_DOC).source == "wayback"
    monkeypatch.setattr(fetch, "_live_only", True)
    live = fetch.Fetched(text="from the site", source="live")
    monkeypatch.setattr(fetch, "_fetch", lambda *a, **k: live)
    assert fetch.fetch(_DOC).source == "live"


def test_live_only_keeps_a_scan_off_the_ocr_model(monkeypatch, tmp_path):
    asked = []
    monkeypatch.setattr(fetch.doc_mod, "parse", lambda path, ocr=None: asked.append(ocr) or "")
    monkeypatch.setattr(fetch, "_live_only", True)
    with pytest.raises(fetch.FetchError) as e:
        fetch._pdf(b"%PDF", "https://x.dev/scan.pdf", save=False)
    assert asked == [False] and e.value.code == "blocked"


def test_a_private_markdown_link_costs_the_link_not_the_page(monkeypatch):
    head = '<html><head><link rel="alternate" type="text/markdown" href="http://127.0.0.1/x.md"></head>'
    page = httpx.Response(
        200, html=head + _page("").removeprefix("<html>"), request=httpx.Request("GET", _DOC)
    )

    def get(url, **kw):
        if url == _DOC:
            return page
        raise fetch.NotPublic("127.0.0.1 is a local or private address")

    monkeypatch.setattr(fetch.httpx, "get", get)
    assert "A long enough paragraph" in fetch.fetch(_DOC, fresh=True).text


def test_titles_ignore_an_svg_title_and_a_later_frontmatter_block():
    assert fetch._html_title("<head><title>Real</title></head><svg><title>Icon</title></svg>") == "Real"
    assert fetch._html_title("<head></head><svg><title>Icon</title></svg>") == ""
    assert fetch._text_title("---\nfoo: 1\n---\nx\n---\ntitle: Z\n---") == ""


def test_extract_html_to_markdown():
    html = """<html><head><title>T</title></head><body>
    <nav>menu junk</nav>
    <article><h1>Real Title</h1><p>The actual content paragraph, which needs to be
    long enough that trafilatura treats it as real content rather than boilerplate
    noise from a navigation sidebar or footer.</p></article>
    <footer>copyright junk</footer></body></html>"""
    text = fetch._extract(html, "https://example.com/post")
    assert text is not None
    assert "actual content paragraph" in text
    assert "menu junk" not in text


# --- CLI: token banner + multi-URL orchestration -----------------------------


def test_fetch_banner_has_source_and_tokens():
    # ~4 chars/token, and the note detail is appended when present
    r = fetch.Fetched(text="x" * 40, source="live", note="saved /tmp/x.pdf")
    from ko.cli_web import _fetch_banner

    banner = _fetch_banner(r)
    assert banner == "[live · ~10 tokens · saved /tmp/x.pdf]"


def test_cli_single_url_stdout_byte_identical(monkeypatch):
    # single URL: stdout is the raw text, no `# url` header (it's piped everywhere)
    monkeypatch.setattr(
        fetch, "fetch", _fake_fetch(**{"http://a": fetch.Fetched("BODY", "live")})
    )
    r = runner.invoke(app, ["fetch", "http://a"])
    assert r.exit_code == 0
    assert r.stdout == "BODY\n"
    assert "~1 tokens" in r.stderr  # the consistent banner still fires on stderr


def test_cli_multi_url_delimited(monkeypatch):
    monkeypatch.setattr(
        fetch,
        "fetch",
        _fake_fetch(
            **{"http://a": fetch.Fetched("AAA", "live"), "http://b": fetch.Fetched("BBB", "live")}
        ),
    )
    r = runner.invoke(app, ["fetch", "http://a", "http://b"])
    assert r.exit_code == 0
    # each doc under a `# <url>` header, `---`-separated
    assert r.stdout == "# http://a\n\nAAA\n\n---\n\n# http://b\n\nBBB\n"
    assert r.stderr.count("tokens") == 2  # one banner per document


def test_cli_multi_url_partial_failure_exit_0(monkeypatch):
    monkeypatch.setattr(
        fetch, "fetch", _fake_fetch(**{"http://a": fetch.Fetched("AAA", "live")})
    )
    r = runner.invoke(app, ["fetch", "http://a", "http://dead"])
    assert r.exit_code == 0  # any success → exit 0
    # >1 URL requested → header format even though only one came back; no trailing rule
    assert r.stdout == "# http://a\n\nAAA\n"
    assert "failed: http://dead" in r.stderr


def test_cli_multi_url_all_fail_exit_1(monkeypatch):
    monkeypatch.setattr(fetch, "fetch", _fake_fetch())  # every URL raises
    r = runner.invoke(app, ["fetch", "http://x", "http://y"])
    assert r.exit_code == 1
    assert "no content returned for any" in r.stderr


def test_wikipedia_ref_parses_the_host_strictly():
    """Host-parsed routing: the old regex captured the TAIL of long subdomains (nds-nl → nl,
    the wrong article) and matched wikipedia URLs embedded inside another URL."""
    assert fetch._wikipedia_ref("https://en.wikipedia.org/wiki/Dog") == ("en", "Dog")
    assert fetch._wikipedia_ref("en.wikipedia.org/wiki/Dog") == ("en", "Dog")  # scheme-less
    assert fetch._wikipedia_ref("https://en.m.wikipedia.org/wiki/Dog") == ("en", "Dog")  # mobile share URL
    assert fetch._wikipedia_ref("https://nds-nl.wikipedia.org/wiki/Grunn") == ("nds-nl", "Grunn")
    assert fetch._wikipedia_ref("https://simple.wikipedia.org/wiki/Dog") == ("simple", "Dog")
    assert fetch._wikipedia_ref("https://zh-min-nan.wikipedia.org/wiki/X") == ("zh-min-nan", "X")
    # subpage titles keep their slashes; query/fragment never leak into the title
    assert fetch._wikipedia_ref("https://en.wikipedia.org/wiki/A/B?x=1#s") == ("en", "A/B")


def test_wikipedia_ref_rejects_non_article_hosts_and_paths():
    # an embedded wikipedia URL must NOT hijack the outer fetch
    assert fetch._wikipedia_ref("https://example.com/r?u=en.wikipedia.org/wiki/Dog") is None
    assert fetch._wikipedia_ref("https://www.wikipedia.org/wiki/Dog") is None  # www is not a language
    assert fetch._wikipedia_ref("https://wikipedia.org/wiki/Dog") is None  # no lang subdomain
    assert fetch._wikipedia_ref("https://en.wikipedia.org/w/index.php?title=Dog") is None  # not /wiki/
    assert fetch._wikipedia_ref("https://en.wikipedia.org/wiki/") is None  # empty title
    assert fetch._wikipedia_ref("https://en.wikipedia.beevil.org/wiki/Dog") is None  # lookalike host


def test_live_fetch_sends_the_navigation_header_bundle(monkeypatch):
    # The whole bot-wall fix is these headers — a silent drop would 403 again with no test failing.
    seen = {}

    def fake_get(url, **kw):
        if url.endswith(".md"):
            return httpx.Response(404, request=httpx.Request("GET", url))
        seen.update(kw.get("headers") or {})
        html = "<html><body><article><p>a page body long enough to extract.</p></article></body></html>"
        return httpx.Response(200, html=html, request=httpx.Request("GET", url))

    monkeypatch.setattr(fetch.httpx, "get", fake_get)
    fetch.fetch("https://example.com/page")
    assert seen["Sec-Fetch-Mode"] == "navigate"
    assert seen["Sec-Fetch-User"] == "?1"  # load-bearing: dropping it re-403s drive.com.au
    assert seen["Upgrade-Insecure-Requests"] == "1"
    assert seen["User-Agent"].startswith("kotools/")  # our own UA, not a spoofed Chrome
    assert "markdown" not in seen["Accept"]  # we no longer negotiate for it


def test_volunteered_markdown_passes_through_unextracted(monkeypatch):
    # We stopped ASKING for markdown; a server that sends it anyway has already extracted,
    # and trafilatura returns None on short markdown bodies (would fake a paywall).
    body = "# Title\n\nA short markdown doc, well under trafilatura's floor.\n"

    def fake_get(url, **kw):
        return httpx.Response(
            200,
            text=body,
            headers={"content-type": "text/markdown; charset=utf-8", "x-markdown-tokens": "17"},
            request=httpx.Request("GET", url),
        )

    monkeypatch.setattr(fetch.httpx, "get", fake_get)
    r = fetch.fetch("https://llmstxt.org/index.md")
    assert r.text == body and r.source == "live" and "17 tokens" in r.note


@pytest.mark.parametrize(
    "status,expect_archive_is",
    [(403, True), (429, True), (401, True), (503, True), (404, False), (410, False)],
)
def test_refused_tries_archive_is_first_but_gone_goes_straight_to_wayback(
    monkeypatch, status, expect_archive_is
):
    # A 403 means the page EXISTS and a wall said no — archive.today's JS capture is the
    # right first try. A 404 means gone, and Wayback is the historical archive.
    tried = []

    def fake_get(url, **kw):
        if "archive.org" in url:
            tried.append("wayback")
            raise httpx.ConnectError("nope")
        tried.append("live")
        return httpx.Response(status, text="blocked", request=httpx.Request("GET", url))

    def fake_head(url, **kw):  # archive.today's timemap lookup, its first request
        tried.append("archive.is")
        raise httpx.ConnectError("nope")

    monkeypatch.setattr(fetch.httpx, "get", fake_get)
    monkeypatch.setattr(fetch.httpx, "head", fake_head)
    with pytest.raises(RuntimeError):
        fetch.fetch("https://www.drive.com.au/reviews/some-car/")
    assert ("archive.is" in tried) is expect_archive_is
    assert "wayback" in tried  # either way we still end at Wayback


def test_cli_fetch_json_keeps_order_and_reports_failures(monkeypatch):

    from typer.testing import CliRunner

    from ko import cli_web
    from ko.cli import app

    def fake(u, **kw):
        if "bad" in u:
            raise RuntimeError("unreachable")
        return cli_web.fetch_mod.Fetched(text="x" * 40, source="live")

    monkeypatch.setattr(cli_web.fetch_mod, "fetch", fake)
    r = CliRunner().invoke(app, ["fetch", "https://a.com", "https://bad.com", "--json"])
    assert r.exit_code == 0, r.output
    rows = json.loads(r.stdout)
    assert rows[0] == {"url": "https://a.com", "title": "", "source": "live", "tokens": 10, "note": "", "warning": "", "text": "x" * 40}
    assert rows[1] == {"url": "https://bad.com", "error": "unreachable", "code": "error"}


_THREAD = (
    "<html><body><article><h1>Thread</h1>{link}"
    "<p>A long enough comment body that trafilatura keeps it as real content "
    "rather than discarding it as boilerplate navigation or footer noise.</p></article></body></html>"
)


def test_reddit_id_from_another_subreddit_is_an_error(monkeypatch):
    # r/LocalLLaMA/comments/1ft0000 came back as an r/Line6Helix thread (2026-10-27)
    html = _THREAD.format(link='<a href="/r/Line6Helix/comments/1ft0000/amp/">x</a>')
    monkeypatch.setattr(
        fetch.httpx, "get", lambda url, **kw: httpx.Response(200, html=html, request=httpx.Request("GET", url))
    )
    with pytest.raises(RuntimeError, match="is in r/Line6Helix, not r/LocalLLaMA"):
        fetch.fetch("https://www.reddit.com/r/LocalLLaMA/comments/1ft0000/x/", fresh=True)


def test_bot_wall_is_not_a_live_page(monkeypatch):
    wall = "<html><body><p>Please click the box below to let us know you're not a robot.</p></body></html>"
    monkeypatch.setattr(
        fetch.httpx, "get", lambda url, **kw: httpx.Response(200, html=wall, request=httpx.Request("GET", url))
    )
    seen = {}

    def fake_rescue(url, date, *, dead, why, code="blocked"):
        seen.update(dead=dead, why=why)
        return fetch.Fetched(text="the article", source="browser")

    monkeypatch.setattr(fetch, "_rescue", fake_rescue)
    r = fetch.fetch("https://www.bloomberg.com/news/articles/x", fresh=True)
    assert r.source == "browser" and seen == {"dead": False, "why": "the live page is a bot check"}
    assert not fetch._walled("A long article about captcha design. " * 60)  # long pages never count


def test_fetch_json_is_an_array_even_when_every_url_fails(monkeypatch):
    def boom(u, **kw):
        raise RuntimeError("dead")

    monkeypatch.setattr(fetch, "fetch", boom)
    r = runner.invoke(app, ["fetch", "https://a.example", "--json"])
    assert r.exit_code == 1
    assert json.loads(r.stdout) == [{"url": "https://a.example", "error": "dead", "code": "error"}]


@pytest.fixture
def guarded(monkeypatch):
    """`public_only()` with the patch it makes undone after the test, and DNS under the test's control."""
    answers = {}

    def lookup(host, *args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (answers.get(host, host), 80))]

    monkeypatch.setattr(socket, "getaddrinfo", lookup)
    monkeypatch.setattr(fetch, "_public_only", False)
    fetch.public_only()
    yield answers
    # monkeypatch restores getaddrinfo and the flag, in that order, on teardown


@pytest.mark.parametrize(
    "address",
    ["127.0.0.1", "10.1.2.3", "192.168.1.1", "169.254.169.254", "100.100.1.1", "0.0.0.0", "224.0.0.1", "198.18.0.1",
     "::1", "::7f00:1", "fe80::1", "fc00::1", "fec0::1", "::ffff:127.0.0.1", "64:ff9b::7f00:1", "2002:7f00:1::"],
)
def test_public_only_refuses_a_private_address(address):
    assert not fetch._is_public(address)


@pytest.mark.parametrize("address", ["93.184.216.34", "8.8.8.8", "2606:4700:4700::1111"])
def test_public_only_allows_a_public_address(address):
    assert fetch._is_public(address)


def test_public_only_checks_what_a_name_resolves_to(guarded):
    guarded["rebound.example"] = "127.0.0.1"
    with pytest.raises(fetch.NotPublic, match="rebound.example"):
        socket.getaddrinfo("rebound.example", 80)
    guarded["fine.example"] = "93.184.216.34"
    assert socket.getaddrinfo("fine.example", 80)


def test_public_only_refusal_stops_the_rescue_ladder(guarded, monkeypatch, tmp_path):
    """A redirect to localhost is not a dead link: no archive or browser rung runs after it."""
    monkeypatch.setattr(fetch, "cache_dir", lambda: tmp_path)

    def get(url, **kw):
        socket.getaddrinfo("127.0.0.1", 80)
        raise AssertionError("unreachable")

    monkeypatch.setattr(fetch.httpx, "get", get)
    monkeypatch.setattr(fetch, "_rescue", lambda *a, **k: pytest.fail("rescued a refused address"))
    with pytest.raises(fetch.NotPublic):
        fetch.fetch("https://a.example/post")


def test_public_only_has_no_browser_rung(guarded, monkeypatch):
    monkeypatch.setattr(fetch.shutil, "which", lambda name: "/bin/agent-browser")
    names = [name for name, _ in fetch._rescuers("https://a.example/", None, dead=False)]
    assert "browser" not in names


def test_public_only_does_not_read_the_cache(guarded, monkeypatch, tmp_path):
    monkeypatch.setattr(fetch, "cache_dir", lambda: tmp_path)
    url = "https://a.example/page"
    path = fetch._cache_path(url, False, False, None)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"text": "from an unchecked run", "source": "live", "note": ""}))
    monkeypatch.setattr(fetch, "_fetch", lambda *a, **k: fetch.Fetched(text="fresh", source="live"))
    assert fetch.fetch(url).text == "fresh"


def test_public_only_saves_no_pdf(guarded, monkeypatch, tmp_path):
    monkeypatch.setattr(fetch, "cache_dir", lambda: tmp_path)
    seen = {}

    def fake(url, **kw):
        seen.update(kw)
        return fetch.Fetched(text="x", source="pdf")

    monkeypatch.setattr(fetch, "_fetch", fake)
    fetch.fetch("https://a.example/report.pdf", save=True)
    assert seen["save"] is False


def test_fetch_bare_host_goes_live_over_https(monkeypatch):
    # `ko fetch example.com` used to fail live (no scheme) and come back as a Wayback snapshot.
    seen = []

    def fake_get(url, **kw):
        seen.append(str(url))
        if str(url).endswith(".md"):
            return httpx.Response(404, request=httpx.Request("GET", url))
        return httpx.Response(200, html=_page(""), request=httpx.Request("GET", url))

    monkeypatch.setattr(fetch.httpx, "get", fake_get)
    monkeypatch.setattr(fetch, "_rescue", lambda *a, **k: pytest.fail("rescue ran for a live page"))
    r = fetch.fetch("example.com/guide")
    assert seen[0] == "https://example.com/guide" and r.source == "live"


@pytest.mark.parametrize("url", ["notaurl", "ftp://example.com/x", "::1", "https://"])
def test_fetch_non_web_url_is_usage_and_skips_paid_fallbacks(monkeypatch, url):
    monkeypatch.setattr(fetch.httpx, "get", lambda *a, **k: pytest.fail("fetched a non-URL"))
    monkeypatch.setattr(fetch, "_rescue", lambda *a, **k: pytest.fail("sent a non-URL to archives/Exa"))
    result = runner.invoke(app, ["fetch", url, "--json"])
    assert result.exit_code == 2
    assert json.loads(result.stdout)[0]["code"] == "usage"


def test_fetch_several_urls_failing_the_same_way_share_the_code(monkeypatch):
    monkeypatch.setattr(fetch, "_rescue", lambda *a, **k: pytest.fail("sent a non-URL to archives/Exa"))
    result = runner.invoke(app, ["fetch", "not a url", "ftp://x", "--json"])
    assert result.exit_code == 2 and json.loads(result.stderr.splitlines()[-1])["code"] == "usage"


def test_fetch_bare_doi_without_oa_copy_goes_to_doi_org(monkeypatch):
    from ko import papers

    seen = []

    def fake_get(url, **kw):
        seen.append(str(url))
        return httpx.Response(200, html=_page(""), request=httpx.Request("GET", url))

    monkeypatch.setattr(papers, "record", lambda doi: papers._work({}))
    monkeypatch.setattr(fetch.httpx, "get", fake_get)
    fetch.fetch("10.1234/abc")
    assert seen[0] == "https://doi.org/10.1234/abc"


def test_fetch_youtube_preserves_yt_error_code(monkeypatch):
    """`ko fetch <yt-url>` preserves `YtError.code` (e.g. no_captions) instead of collapsing to 'error'."""
    from ko import yt

    def fake_transcript(vid):
        raise yt.YtError("captions disabled", code="no_captions")

    monkeypatch.setattr(yt, "transcript", fake_transcript)
    with pytest.raises(fetch.FetchError) as exc:
        fetch.fetch("https://youtu.be/dQw4w9WgXcQ")
    assert exc.value.code == "no_captions"
    assert "captions disabled" in str(exc.value)


def test_fetch_arxiv_url_falls_back_to_pdf_when_html_raises(monkeypatch):
    """When arxiv.fetch raises (paper has no HTML/ar5iv/HF version), fetch.py falls back to PDF."""
    from ko import arxiv as arxiv_mod

    monkeypatch.setattr(
        arxiv_mod,
        "fetch",
        lambda aid, **kw: (_ for _ in ()).throw(RuntimeError("does not have an HTML version")),
    )
    seen = []

    def fake_get(url, **kw):
        seen.append(str(url))
        return httpx.Response(200, content=b"%PDF-1.4\n", request=httpx.Request("GET", url))

    monkeypatch.setattr(fetch.httpx, "get", fake_get)
    monkeypatch.setattr(fetch, "_pdf", lambda raw, url, save: fetch.Fetched(text="PDF body", source="pdf"))
    r = fetch.fetch("https://arxiv.org/abs/2401.12345", save=False)
    assert r.source == "pdf" and r.text == "PDF body"
    assert seen == ["https://arxiv.org/pdf/2401.12345"]


def test_fetch_github_blob_readme_and_releases(monkeypatch):
    from ko import pkg as pkg_mod

    monkeypatch.setattr(pkg_mod, "_gh_headers", dict)
    routes = {
        "https://raw.githubusercontent.com/vercel/ai/main/README.md": httpx.Response(
            200, text="# Raw File\nhello", request=httpx.Request("GET", "https://raw.githubusercontent.com/vercel/ai/main/README.md")
        ),
        "https://api.github.com/repos/vercel/ai": httpx.Response(
            200,
            json={"description": "AI SDK", "stargazers_count": 15000, "license": {"spdx_id": "Apache-2.0"}, "pushed_at": "2026-12-01T00:00:00Z"},
            request=httpx.Request("GET", "https://api.github.com/repos/vercel/ai"),
        ),
        "https://api.github.com/repos/vercel/ai/readme": httpx.Response(
            200, text="# Vercel AI SDK\nDocs body", request=httpx.Request("GET", "https://api.github.com/repos/vercel/ai/readme")
        ),
        "https://api.github.com/repos/vercel/ai/releases/tags/v6.0.0": httpx.Response(
            200,
            json={"tag_name": "v6.0.0", "name": "AI SDK 6", "published_at": "2026-11-10T00:00:00Z", "body": "Big release"},
            request=httpx.Request("GET", "https://api.github.com/repos/vercel/ai/releases/tags/v6.0.0"),
        ),
    }
    monkeypatch.setattr(
        fetch.httpx,
        "get",
        lambda url, **kw: routes.get(str(url), httpx.Response(404, request=httpx.Request("GET", str(url)))),
    )

    r_blob = fetch.fetch("https://github.com/vercel/ai/blob/main/README.md")
    assert r_blob.source == "github" and r_blob.text == "# Raw File\nhello"

    r_repo = fetch.fetch("https://github.com/vercel/ai")
    assert r_repo.source == "github" and "15,000★" in r_repo.text and "# Vercel AI SDK" in r_repo.text

    r_rel = fetch.fetch("https://github.com/vercel/ai/releases/tag/v6.0.0")
    assert r_rel.source == "github" and "# v6.0.0 — AI SDK 6 (2026-11-10)" in r_rel.text and "Big release" in r_rel.text


def test_fetch_github_issue_and_pr(monkeypatch):
    from ko import pkg as pkg_mod

    monkeypatch.setattr(pkg_mod, "_gh_headers", dict)
    routes = {
        "https://api.github.com/repos/vercel/ai/issues/42": httpx.Response(
            200,
            json={
                "title": "Fix streaming timeout",
                "state": "open",
                "user": {"login": "alice"},
                "created_at": "2026-11-01T00:00:00Z",
                "labels": [{"name": "bug"}],
                "body": "Stream drops after 30s.",
            },
            request=httpx.Request("GET", "https://api.github.com/repos/vercel/ai/issues/42"),
        ),
        "https://api.github.com/repos/vercel/ai/issues/42/comments?per_page=30": httpx.Response(
            200,
            json=[{"user": {"login": "bob"}, "created_at": "2026-11-02T00:00:00Z", "body": "Confirmed on v6."}],
            request=httpx.Request("GET", "https://api.github.com/repos/vercel/ai/issues/42/comments?per_page=30"),
        ),
    }
    monkeypatch.setattr(
        fetch.httpx,
        "get",
        lambda url, **kw: routes.get(str(url), httpx.Response(404, request=httpx.Request("GET", str(url)))),
    )
    r = fetch.fetch("https://github.com/vercel/ai/issues/42", fresh=True)
    assert r.source == "github" and "# Issue #42: Fix streaming timeout" in r.text and "Confirmed on v6." in r.text


def test_fetch_reddit_uses_oauth_when_configured_and_allows_s_slug(monkeypatch):
    from ko import reddit as reddit_mod

    # /r/python/comments/abc12/s/ is NOT a /r/<sub>/s/<code> share link
    assert fetch._reddit_mirrors("https://www.reddit.com/r/python/comments/abc12/s/") is not None

    post = reddit_mod.Post(
        id="abc12",
        title="OAuth thread",
        subreddit="LocalLLaMA",
        author="alice",
        score=50,
        num_comments=3,
        created_utc=1750000000,
        date="2025-06-15",
        url="https://www.reddit.com/r/LocalLLaMA/comments/abc12/oauth_thread/",
        selftext="Official API body",
    )
    monkeypatch.setattr(reddit_mod, "is_configured", lambda: True)
    monkeypatch.setattr(reddit_mod, "thread", lambda url: reddit_mod.Thread(post=post, comments=[]))
    r = fetch.fetch("https://www.reddit.com/r/LocalLLaMA/comments/abc12/oauth_thread/", fresh=True)
    assert r.source == "reddit" and "# OAuth thread" in r.text and "Official API body" in r.text

    # Mirror dead + Wayback dead raises typed FetchError(code="blocked")
    monkeypatch.setattr(reddit_mod, "is_configured", lambda: False)
    monkeypatch.setattr(
        fetch.httpx,
        "get",
        lambda url, **kw: httpx.Response(503, request=httpx.Request("GET", url)),
    )
    monkeypatch.setattr(fetch, "_wayback", lambda url, date: (_ for _ in ()).throw(RuntimeError("no snap")))
    with pytest.raises(fetch.FetchError) as exc:
        fetch.fetch("https://www.reddit.com/r/Python/comments/dead1/t/", fresh=True)
    assert exc.value.code == "blocked"


def _serve(monkeypatch, html):
    monkeypatch.setattr(
        fetch.httpx, "get", lambda url, **kw: httpx.Response(200, html=html, request=httpx.Request("GET", url))
    )


def test_short_page_warns_and_lists_its_pdfs(monkeypatch):
    _serve(monkeypatch, """<html><head><meta name="citation_pdf_url" content="https://x.org/download/9"></head>
        <body><article><h1>A paper</h1><p>Just the abstract of the paper, in a sentence or two.</p>
        <a href="/files/paper.PDF#page=2">PDF</a><a href="/files/paper.PDF">again</a><a href="/about">About</a>
        </article></body></html>""")
    r = fetch.fetch("https://x.org/paper/?id=9", fresh=True)
    assert r.source == "live" and "abstract" in r.text  # a warning, not a failure
    assert "short page" in r.warning
    assert "https://x.org/download/9, https://x.org/files/paper.PDF" in r.warning
    assert r.warning.count("paper.PDF") == 1 and "about" not in r.warning
    assert fetch.fetch("https://x.org/paper/?id=9").warning == r.warning  # the cache keeps it


def test_long_page_has_no_warning(monkeypatch):
    _serve(monkeypatch, "<html><body><article>" + "<p>A real sentence about housing. </p>" * 100
          + '<a href="/a.pdf">PDF</a></article></body></html>')
    assert fetch.fetch("https://x.org/long/?id=1", fresh=True).warning == ""


def test_openreview_check_is_a_wall():
    assert fetch._walled("OpenReview.net Verifying your browser Complete the check below to continue to OpenReview")


def test_short_page_lists_five_pdfs_and_counts_the_rest(monkeypatch):
    links = "".join(f'<a href="/{i}.pdf">{i}</a>' for i in range(7))
    _serve(monkeypatch, f'<html><head><meta name="citation_pdf_url" content=""></head><body><article><p>Seven reports here.</p>{links}</article></body></html>')
    w = fetch.fetch("https://x.org/reports/?all=1", fresh=True).warning
    assert w.endswith("https://x.org/4.pdf (+2 more)") and "all=1" not in w  # an empty tag isn't the page itself


def test_agent_tool_passes_the_warning_on(monkeypatch):
    from ko.agents import _toolsets

    monkeypatch.setattr(fetch, "fetch", lambda url, **kw: fetch.Fetched(text="stub", source="live", warning="short page: x"))
    assert _toolsets.fetch_url("https://x.org") == "stub\n\n[short page: x]"


@pytest.mark.parametrize("oa", ["", "https://repo.org/paper"])
def test_fetching_a_retracted_doi_says_so(monkeypatch, oa):
    from ko import papers

    work = papers._work({"is_retracted": True, "open_access": {"oa_url": oa}})
    monkeypatch.setattr(papers, "record", lambda doi: work)
    _serve(monkeypatch, "<html><body><article>" + "<p>The paper itself, in many words, again and again.</p>" * 60 + "</article></body></html>")
    assert fetch.fetch("https://doi.org/10.1234/abc", fresh=True).warning == fetch.RETRACTED
    assert fetch.fetch("https://doi.org/10.1234/abc").warning == fetch.RETRACTED  # from the cache too


_LONG = "".join(f"<p>Paragraph {i} of the post, long enough to be read as real content by the extractor.</p>" for i in range(30))


def _article(head: str = "", after: str = "") -> str:
    return f"<html><head><title>T</title>{head}</head><body><article><h1>T</h1>{_LONG}</article>{after}</body></html>"


def _ld(value: str) -> str:
    return f'<script type="application/ld+json">{{"@type":"NewsArticle","isAccessibleForFree":{value}}}</script>'


def test_paid_article_warns(monkeypatch):
    for value, warning in (("false", fetch.PAID), ('"False"', fetch.PAID), ("true", ""), ('"True"', "")):
        _serve(monkeypatch, _article(_ld(value)))
        assert fetch.fetch("https://x.org/p/paid?v=1", fresh=True).warning == warning
    # a post that only talks about the flag isn't a paid one
    _serve(monkeypatch, _article(after='<p>Set "isAccessibleForFree": false in your page.</p>'))
    assert fetch.fetch("https://x.org/p/paid?v=1", fresh=True).warning == ""


_real_browser = fetch._browser  # conftest turns it off inside tests


def test_the_outermost_paid_flag_decides():
    def page(*blocks):
        return "".join(f'<script type="application/ld+json">{b}</script>' for b in blocks)

    part = '"hasPart":{"isAccessibleForFree":"False"}'
    assert fetch._paid(page(f'{{"isAccessibleForFree":true,{part}}}')) == ""  # Wired: free, with a paid part
    assert fetch._paid(page(f'{{"isAccessibleForFree":false,{part}}}')) == fetch.PAID
    assert fetch._paid(page(f"{{{part}}}")) == fetch.PAID  # MIT Technology Review: only the part is marked
    assert fetch._paid(page('{"@graph":[{"@type":"WebSite"},{"isAccessibleForFree":"https://schema.org/False"}]}')) == fetch.PAID
    # a list or an @graph isn't a level: the free WebPage doesn't hide the paid article beside it
    assert fetch._paid(page('{"isAccessibleForFree":true}', '{"@graph":[{"isAccessibleForFree":false}]}')) == fetch.PAID
    # nor does the site's own free flag, in another script, hide an article with a paid part
    assert fetch._paid(page('{"@type":"WebSite","isAccessibleForFree":true}', f"{{{part}}}")) == fetch.PAID
    for messy in ("<![CDATA[{}]]>", "<!-- {} -->", "{};", "[{},]"):
        assert fetch._paid(page(messy.replace("{}", '{"isAccessibleForFree":false}'))) == fetch.PAID
        assert fetch._paid(page(messy.replace("{}", '{"isAccessibleForFree":true}'))) == ""
    assert fetch._paid(page("[" * 200_000)) == ""
    assert fetch._paid(page("not json", '{"@type":"NewsArticle"}')) == ""


def test_paid_warning_reaches_the_other_routes(monkeypatch):
    html = _article(_ld("false"))
    monkeypatch.setattr(fetch, "_ab", lambda *a, **kw: {"result": html})
    assert _real_browser("https://x.org/p/paid").warning == fetch.PAID

    def wayback(url, **kw):
        found = {"archived_snapshots": {"closest": {"status": "200", "timestamp": "20260101"}}}
        kind = {"json": found} if "available" in url else {"html": html}
        return httpx.Response(200, **kind, request=httpx.Request("GET", url))

    monkeypatch.setattr(fetch.httpx, "get", wayback)
    assert fetch._wayback("https://x.org/p/paid").warning == fetch.PAID

    _serve(monkeypatch, html)
    monkeypatch.setattr(fetch, "_markdown_version", lambda *a: fetch.Fetched("# Post", "live"))
    assert fetch._fetch("https://x.org/p/paid").warning == fetch.PAID


def test_an_x_page_that_needs_a_browser_names_the_command(monkeypatch):
    notice = "We’ve detected that JavaScript is disabled in this browser. Please enable JavaScript to continue using x.com."
    monkeypatch.setattr(fetch, "_rescue", lambda *a, **k: pytest.fail("paid to rescue an X page"))
    monkeypatch.setattr(fetch.httpx, "get", lambda url, **kw: httpx.Response(
        200, html=f"<html><body><article><p>{notice}</p></article></body></html>", request=httpx.Request("GET", url)))
    with pytest.raises(fetch.FetchError, match="ko x user") as e:
        fetch._fetch("https://x.com/OpenAI")
    assert e.value.code == "blocked"
    assert "JavaScript is disabled" in fetch._fetch("https://blog.example.com/js").text  # a page about it is a page


def test_one_failed_url_reports_and_logs_its_own_reason(monkeypatch):
    from ko import logs

    logged = {}
    monkeypatch.setattr(logs, "add", lambda **kw: logged.update(kw))
    monkeypatch.setattr(fetch, "fetch", _fake_fetch())
    r = runner.invoke(app, ["fetch", "http://dead", "--json"])
    reason = json.loads(r.stdout)[0]["error"]
    assert json.loads(r.stderr)["error"] == reason == logged["error_msg"]
    runner.invoke(app, ["fetch", "http://dead", "http://gone"])
    assert logged["fetch_errors"] == "error: http://dead | error: http://gone"


def test_short_paid_preview_says_paid_not_short(monkeypatch):
    _serve(monkeypatch, f"<html><head>{_ld('false')}</head><body><article><p>This post is for paid subscribers only.</p></article></body></html>")
    assert fetch.fetch("https://x.org/p/paid?v=2", fresh=True).warning == fetch.PAID


def test_substack_comments_are_left_out():
    comment = "<p>A reader disagrees with all of this, at some length, in a comment.</p>"
    html = _article().replace("</article>", f'<div id="substack-comments">{comment}</div></article>')
    assert "reader disagrees" in fetch._extract(html.replace("substack-comments", "x"), "https://blog.example.com/p/post")
    text = fetch._extract(html, "https://blog.example.com/p/post")
    assert "Paragraph 29" in text and "reader disagrees" not in text


def test_everything_that_fetches_an_x_post_says_what_it_cost(monkeypatch, capsys):
    from ko import cli_ai, notebook
    from ko.agents import _toolsets

    post = fetch.Fetched(text="a post", source="x", note="x api · ~$0.015", title="@a on X")
    monkeypatch.setattr(fetch, "fetch", lambda url, **kw: post)
    monkeypatch.setattr(notebook, "add_text_source", lambda *a, **kw: notebook.Source("s", "n", "t", "markdown", state="ACTIVE"))
    url = "https://x.com/a/status/1"
    for read in (
        lambda: cli_ai._gather(url),
        lambda: notebook.add_sources("nb", [url], fetch_urls=True),
        lambda: _toolsets.fetch_url(url),
    ):
        read()
        assert "~$0.015" in capsys.readouterr().err
