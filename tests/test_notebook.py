"""Tests for ko.notebook (Gemini Notebook REST API v1 wrapper) and `ko nb` CLI."""

from __future__ import annotations

import json
import os

import pytest
import requests
from typer.testing import CliRunner

from ko import fetch as fetch_mod
from ko import google_auth, notebook
from ko.cli import app


class _FakeResp:
    def __init__(self, status_code: int = 200, body: dict | str | None = None, headers: dict | None = None):
        self.status_code = status_code
        self.reason = f"HTTP {status_code}"
        self.headers = headers or {}
        if body is None:
            self.content = b""
            self.text = ""
            self._json = None
        elif isinstance(body, str):
            self.content = body.encode()
            self.text = body
            self._json = None
        else:
            self.text = json.dumps(body)
            self.content = self.text.encode()
            self._json = body

    def json(self):
        if self._json is None:
            raise ValueError("not json")
        return self._json


class _FakeSession:
    def __init__(self, responses: list[_FakeResp | Exception], credentials=None):
        self.calls: list[dict] = []
        self._responses = list(responses)
        self.credentials = credentials
        self.closed = False

    def close(self):
        self.closed = True

    def request(self, method, url, **kwargs):
        data = kwargs.get("data")
        payload = data.read() if hasattr(data, "read") else data
        self.calls.append(
            {
                "method": method,
                "url": url,
                "params": kwargs.get("params"),
                "json": kwargs.get("json"),
                "headers": kwargs.get("headers"),
                "data": payload,
            }
        )
        nxt = self._responses.pop(0)
        if isinstance(nxt, Exception):
            raise nxt
        return nxt


def test_notebook_not_in_discovery_apis():
    assert "notebook" not in google_auth._APIS


def test_notebook_id_extracts_url_resource_uuid_and_returns_none_for_title():
    uid = "550e8400-e29b-41d4-a716-446655440000"
    assert notebook.notebook_id(uid) == uid
    assert notebook.notebook_id(f"notebooks/{uid}") == uid
    assert notebook.notebook_id(f"https://notebook.google.com/notebook/{uid}") == uid
    assert notebook.notebook_id(f"https://notebooklm.google.com/notebook/{uid}") == uid
    assert notebook.notebook_id("notebooks/bad?x=1") is None
    assert notebook.notebook_id("notebooks/bad#frag") is None
    assert notebook.notebook_id("Research Notes") is None


def test_list_notebooks_filters_owned_and_paginates(monkeypatch):
    sess = _FakeSession(
        [
            _FakeResp(
                200,
                {
                    "notebooks": [
                        {
                            "name": "notebooks/nb-1",
                            "displayName": "Alpha",
                            "createTime": "2026-11-29T10:00:00Z",
                        }
                    ],
                    "nextPageToken": "p2",
                },
            ),
            _FakeResp(
                200,
                {
                    "notebooks": [
                        {
                            "name": "notebooks/nb-2",
                            "displayName": "Beta",
                            "createTime": "2026-11-30T10:00:00Z",
                        }
                    ]
                },
            ),
        ]
    )
    monkeypatch.setattr(notebook, "_session", lambda readonly, account=None: sess)

    nbs = notebook.list_notebooks()
    assert [(n.id, n.title) for n in nbs] == [("nb-1", "Alpha"), ("nb-2", "Beta")]
    assert sess.calls[0]["params"]["filter"] == "notebook.is_owner = true"
    assert sess.calls[1]["params"]["pageToken"] == "p2"


def test_resolve_notebook_exact_substring_and_ambiguity(monkeypatch):
    sample = [
        notebook.Notebook("id-1", "notebooks/id-1", "AI Research"),
        notebook.Notebook("id-2", "notebooks/id-2", "AI Papers"),
        notebook.Notebook("id-3", "notebooks/id-3", "Q4 Roadmap"),
    ]
    monkeypatch.setattr(notebook, "list_notebooks", lambda owned_only=False, account=None: sample)

    assert notebook.resolve_notebook("ai research").id == "id-1"
    assert notebook.resolve_notebook("roadmap").id == "id-3"
    with pytest.raises(notebook.NotebookError, match="2 notebooks match"):
        notebook.resolve_notebook("ai")
    with pytest.raises(notebook.NotebookNotFound, match="no notebook matching"):
        notebook.resolve_notebook("nonexistent")


def test_error_mapping_workspace_scope_unactivated_and_404(monkeypatch):
    monkeypatch.setattr(notebook, "active_account", lambda: "sfl")

    # Workspace account -> AuthError naming personal account fix
    sess = _FakeSession(
        [
            _FakeResp(
                403,
                {
                    "error": {
                        "code": 403,
                        "message": "Workspace accounts are not supported.",
                        "details": [{"reason": "WORKSPACE_ACCOUNT_NOT_SUPPORTED"}],
                    }
                },
            )
        ]
    )
    monkeypatch.setattr(notebook, "_session", lambda readonly, account=None: sess)
    with pytest.raises(google_auth.AuthError, match="Workspace account") as exc:
        notebook.list_notebooks()
    assert exc.value.fix == "ko google auth <tag>"

    # Insufficient scope -> AuthError naming re-consent
    sess2 = _FakeSession(
        [
            _FakeResp(
                403,
                {
                    "error": {
                        "code": 403,
                        "message": "Request had insufficient authentication scopes.",
                        "details": [{"reason": "ACCESS_TOKEN_SCOPE_INSUFFICIENT"}],
                    }
                },
            )
        ]
    )
    monkeypatch.setattr(notebook, "_session", lambda readonly, account=None: sess2)
    with pytest.raises(google_auth.AuthError) as exc2:
        notebook.list_notebooks()
    assert exc2.value.fix == "ko google auth sfl"

    # Never opened notebook.google.com -> clear 404 message
    sess3 = _FakeSession([_FakeResp(404, {"error": {"code": 404, "message": "Account not found for user"}})])
    monkeypatch.setattr(notebook, "_session", lambda readonly, account=None: sess3)
    with pytest.raises(notebook.NotebookError, match="notebook.google.com"):
        notebook.list_notebooks()


def test_rate_limit_429_retries_with_backoff(monkeypatch):
    slept: list[float] = []
    monkeypatch.setattr(notebook.time, "sleep", lambda s: slept.append(s))
    sess = _FakeSession(
        [
            _FakeResp(429, {"error": {"message": "Too many requests"}}, headers={"Retry-After": "3"}),
            _FakeResp(200, {"name": "notebooks/nb-1", "displayName": "OK"}),
        ]
    )
    monkeypatch.setattr(notebook, "_session", lambda readonly, account=None: sess)

    nb = notebook.create_notebook("OK")
    assert nb.id == "nb-1"
    assert slept == [3.0]


def test_inline_text_limit_fails_loud():
    too_big = "a" * (notebook.MAX_INLINE_BYTES + 1)
    with pytest.raises(notebook.NotebookError, match="1 MB"):
        notebook.add_text_source("nb-1", too_big, title="huge")


def test_upload_file_source_sends_media_and_enforces_200mib(monkeypatch, tmp_path):
    pdf = tmp_path / "brief.pdf"
    pdf.write_bytes(b"%PDF-1.4 hello")

    sess = _FakeSession(
        [
            _FakeResp(
                200,
                {
                    "source": {
                        "name": "notebooks/nb-1/sources/s1",
                        "displayName": "brief.pdf",
                        "mimeType": "application/pdf",
                        "state": "PROCESSING",
                    }
                },
            )
        ]
    )
    monkeypatch.setattr(notebook, "_session", lambda **kw: sess)

    src = notebook.upload_file_source("nb-1", pdf)
    assert src.id == "s1" and src.kind == "pdf" and src.state == "PROCESSING"
    assert sess.closed is True
    call = sess.calls[0]
    assert call["url"] == f"{notebook.UPLOAD_BASE}/notebooks/nb-1/sources:upload"
    assert call["params"] == {"uploadType": "media", "source.displayName": "brief.pdf"}
    assert call["headers"] == {"Content-Type": "application/pdf"}
    assert call["data"] == b"%PDF-1.4 hello"

    # Limit enforcement without allocating 200 MiB on disk
    monkeypatch.setattr(notebook, "MAX_UPLOAD_BYTES", 5)
    with pytest.raises(notebook.NotebookError, match="200 MiB"):
        notebook.upload_file_source("nb-1", pdf)

    # Missing, empty, and unknown extension fail loud
    with pytest.raises(notebook.NotebookError, match="file not found"):
        notebook.upload_file_source("nb-1", tmp_path / "nope.pdf")
    empty = tmp_path / "empty.pdf"
    empty.write_bytes(b"")
    with pytest.raises(notebook.NotebookError, match="file is empty"):
        notebook.upload_file_source("nb-1", empty)
    weird = tmp_path / "blob.xyzunknownext"
    weird.write_bytes(b"abc")
    with pytest.raises(notebook.NotebookError, match="MIME type"):
        notebook.upload_file_source("nb-1", weird)


def test_upload_reopens_stream_on_401_refresh_and_429_retry(monkeypatch, tmp_path):
    pdf = tmp_path / "doc.pdf"
    pdf.write_bytes(b"%PDF-payload")
    monkeypatch.setattr(notebook.time, "sleep", lambda _: None)

    refreshed = []

    class _Creds:
        def refresh(self, req):
            refreshed.append(req)

    seen_kwargs = {}
    sess = _FakeSession(
        [
            _FakeResp(401, {"error": {"message": "expired"}}),
            _FakeResp(429, {"error": {"message": "rate limited"}}, headers={"Retry-After": "1"}),
            _FakeResp(200, {"source": {"name": "notebooks/nb-1/sources/s7", "displayName": "doc.pdf", "state": "ACTIVE"}}),
        ],
        credentials=_Creds(),
    )

    def fake_session(**kw):
        seen_kwargs.update(kw)
        return sess

    monkeypatch.setattr(notebook, "_session", fake_session)
    src = notebook.upload_file_source("nb-1", pdf)
    assert src.id == "s7"
    assert seen_kwargs["max_refresh_attempts"] == 0
    assert len(refreshed) == 1
    assert [c["data"] for c in sess.calls] == [b"%PDF-payload", b"%PDF-payload", b"%PDF-payload"]
    assert sess.closed is True


def test_401_and_refresh_error_map_to_auth_error(monkeypatch):
    from google.auth.exceptions import RefreshError

    monkeypatch.setattr(notebook, "active_account", lambda: "home")
    sess_401 = _FakeSession([_FakeResp(401, {"error": {"message": "invalid credentials"}})])
    monkeypatch.setattr(notebook, "_session", lambda **kw: sess_401)
    with pytest.raises(google_auth.AuthError, match="authentication failed") as e1:
        notebook.list_notebooks()
    assert e1.value.fix == "ko google auth home"

    sess_ref = _FakeSession([RefreshError("token revoked")])
    monkeypatch.setattr(notebook, "_session", lambda **kw: sess_ref)
    with pytest.raises(google_auth.AuthError, match="couldn't refresh") as e2:
        notebook.list_notebooks()
    assert e2.value.fix == "ko google auth home"


def test_resolve_notebook_falls_back_from_slug_title_and_matches_short_id(monkeypatch):
    slug = "2026-Q4-Product-Strategy"  # 24 chars, spaceless
    sample = [
        notebook.Notebook("short-1", "notebooks/short-1", slug),
        notebook.Notebook("short-2", "notebooks/short-2", "Notes"),
    ]
    monkeypatch.setattr(notebook, "get_notebook", lambda nid, account=None: (_ for _ in ()).throw(notebook.NotebookNotFound("404")))
    monkeypatch.setattr(notebook, "list_notebooks", lambda owned_only=False, account=None: sample)

    assert notebook.resolve_notebook(slug).id == "short-1"
    assert notebook.resolve_notebook("short-2").id == "short-2"


def test_poll_sources_isolates_per_source_errors_handles_deleting_and_timeout(monkeypatch):
    monkeypatch.setattr(notebook.time, "sleep", lambda _: None)
    s_ok = notebook.Source("s1", "notebooks/n/sources/s1", "Good", "web", state="PROCESSING")
    s_err = notebook.Source("s2", "notebooks/n/sources/s2", "Broken", "web", state="PROCESSING")
    s_del = notebook.Source("s3", "notebooks/n/sources/s3", "Gone", "web", state="DELETING")
    s_noname = notebook.Source("", "", "Unnamed", "web", state="PROCESSING")

    def fake_get(name, account=None):
        if name.endswith("s1"):
            return notebook.Source("s1", name, "Good", "web", state="ACTIVE")
        raise notebook.NotebookNotFound("deleted mid-poll")

    monkeypatch.setattr(notebook, "get_source", fake_get)
    out = notebook.poll_sources([s_ok, s_err, s_del, s_noname], interval=0.0, timeout=10.0)
    assert [s.state for s in out] == ["ACTIVE", "FAILED", "FAILED", "FAILED"]
    assert "deleted mid-poll" in out[1].error
    assert "DELETING" in out[2].error
    assert "missing source resource name" in out[3].error

    # Timeout marks pending source FAILED
    s_slow = notebook.Source("s4", "notebooks/n/sources/s4", "Slow", "web", state="PROCESSING")
    out_to = notebook.poll_sources([s_slow], interval=0.0, timeout=0.0)
    assert out_to[0].state == "FAILED" and "timed out" in out_to[0].error


def test_add_sources_fetch_dedupes_batch_and_propagates_config_and_auth_errors(monkeypatch):
    from ko import config

    monkeypatch.setattr(
        fetch_mod,
        "fetch",
        lambda url, save=False: fetch_mod.Fetched(text="# Body", source="live", title="Title"),
    )
    monkeypatch.setattr(
        notebook,
        "add_text_source",
        lambda nb_id, text, title=None, mime_type="text/markdown", account=None: notebook.Source(
            "s1", "notebooks/n/sources/s1", title, "markdown", state="ACTIVE"
        ),
    )
    res = notebook.add_sources("n", ["https://a.test/p", "https://a.test/p/"], fetch_urls=True)
    assert [r.status for r in res] == ["added", "skipped"]
    assert "duplicate" in res[1].error

    # MissingKeyError from fetch must propagate, not be swallowed as per-target failure
    monkeypatch.setattr(
        fetch_mod,
        "fetch",
        lambda url, save=False: (_ for _ in ()).throw(config.MissingKeyError("VERCEL_AI_GATEWAY_API_KEY not set")),
    )
    with pytest.raises(config.MissingKeyError):
        notebook.add_sources("n", ["https://a.test/pdf"], fetch_urls=True)

    # Multi-target --title rejected; empty stdin fails cleanly (against real add_text_source)
    monkeypatch.undo()
    with pytest.raises(ValueError, match="--title"):
        notebook.add_sources("n", ["a", "b"], title="One")
    res_empty = notebook.add_sources("n", ["-"], stdin_text="   ")
    assert res_empty[0].status == "failed" and "empty" in res_empty[0].error

    # AuthError propagates immediately rather than landing in AddResult
    monkeypatch.setattr(
        notebook,
        "add_text_source",
        lambda *a, **kw: (_ for _ in ()).throw(google_auth.AuthError("bad token", fix="ko google auth home")),
    )
    with pytest.raises(google_auth.AuthError):
        notebook.add_sources("n", ["-"], stdin_text="hello")


def test_rename_notebook_and_cli_rename(monkeypatch):
    sess = _FakeSession([_FakeResp(200, {"name": "notebooks/nb-1", "displayName": "Renamed"})])
    monkeypatch.setattr(notebook, "_session", lambda **kw: sess)
    updated = notebook.rename_notebook("nb-1", "Renamed")
    assert updated.id == "nb-1" and updated.title == "Renamed"
    assert sess.calls[0]["method"] == "PATCH"
    assert sess.calls[0]["params"] == {"updateMask": "display_name"}

    monkeypatch.setattr(
        google_auth,
        "account_status",
        lambda name, lookup=False: google_auth.AccountStatus(name, "oauth", "me@gmail.com", [], None),
    )
    monkeypatch.setattr(notebook, "resolve_notebook", lambda ref: notebook.Notebook("nb-1", "notebooks/nb-1", "Old"))
    monkeypatch.setattr(notebook, "rename_notebook", lambda nid, t: notebook.Notebook(nid, f"notebooks/{nid}", t))
    r = CliRunner().invoke(app, ["nb", "rename", "Old", "New Title"])
    assert r.exit_code == 0 and r.stdout.strip() == "nb-1"

    # Empty title rejected before resolve_notebook is ever called
    monkeypatch.setattr(notebook, "resolve_notebook", lambda ref: pytest.fail("should not resolve on empty title"))
    r_empty = CliRunner().invoke(app, ["nb", "rename", "Old", "   "])
    assert r_empty.exit_code == 2

    # Duplicate `-` rejected with usage error
    r_dup_stdin = CliRunner().invoke(app, ["nb", "add", "nb-1", "-", "-"])
    assert r_dup_stdin.exit_code == 2


def test_add_sources_dedupes_urls_handles_stdin_fetch_and_polls(monkeypatch, tmp_path):
    monkeypatch.setattr(notebook.time, "sleep", lambda _: None)
    monkeypatch.setattr(
        notebook,
        "list_sources",
        lambda nb_id, account=None: [
            notebook.Source("s0", "notebooks/nb-1/sources/s0", "Existing", "web", url="https://example.com/dup", state="ACTIVE")
        ],
    )
    added_calls: list[tuple] = []

    def fake_add_url(nb_id, url, title=None, account=None):
        added_calls.append(("url", url))
        return notebook.Source("s1", "notebooks/nb-1/sources/s1", "Docs", "web", url=url, state="PROCESSING")

    def fake_add_text(nb_id, text, title=None, mime_type="text/markdown", account=None):
        added_calls.append(("text", title, text))
        return notebook.Source("s2", "notebooks/nb-1/sources/s2", title or "stdin", "markdown", state="PROCESSING")

    poll_states = {
        "notebooks/nb-1/sources/s1": [
            notebook.Source("s1", "notebooks/nb-1/sources/s1", "Docs", "web", url="https://example.com/new", state="ACTIVE")
        ],
        "notebooks/nb-1/sources/s2": [
            notebook.Source("s2", "notebooks/nb-1/sources/s2", "My Note", "markdown", state="FAILED", error="bad encoding")
        ],
    }

    monkeypatch.setattr(notebook, "add_url_source", fake_add_url)
    monkeypatch.setattr(notebook, "add_text_source", fake_add_text)
    monkeypatch.setattr(notebook, "get_source", lambda name, account=None: poll_states[name].pop(0))

    results = notebook.add_sources(
        "nb-1",
        ["https://example.com/dup/", "https://example.com/new", "-"],
        stdin_text="# My Note\n\nBody text",
        poll_interval=0.0,
    )
    assert [r.status for r in results] == ["skipped", "added", "failed"]
    assert results[0].error == "already in notebook"
    assert results[1].source.state == "ACTIVE"
    assert results[2].error == "bad encoding"
    assert added_calls == [
        ("url", "https://example.com/new"),
        ("text", "My Note", "# My Note\n\nBody text"),
    ]


def test_add_sources_with_fetch_pushes_markdown(monkeypatch):
    monkeypatch.setattr(
        fetch_mod,
        "fetch",
        lambda url, save=False: fetch_mod.Fetched(text="# Walled Article\nContent", source="archive", title="Walled Article"),
    )
    captured: list[tuple] = []

    def fake_add_text(nb_id, text, title=None, mime_type="text/markdown", account=None):
        captured.append((title, mime_type, text))
        return notebook.Source("s9", "notebooks/nb-1/sources/s9", title, "markdown", state="ACTIVE")

    monkeypatch.setattr(notebook, "add_text_source", fake_add_text)

    results = notebook.add_sources("nb-1", ["https://walled.example/story"], fetch_urls=True)
    assert len(results) == 1 and results[0].status == "added"
    assert captured == [("Walled Article", "text/markdown", "# Walled Article\nContent")]


def test_requests_exception_becomes_network_error(monkeypatch):
    sess = _FakeSession([requests.ConnectionError("dns fail")])
    monkeypatch.setattr(notebook, "_session", lambda readonly, account=None: sess)
    with pytest.raises(ConnectionError, match="dns fail"):
        notebook.list_notebooks()


def test_markdown_title_skips_frontmatter_and_html_comments():
    assert notebook._markdown_title("<!-- source: report.pdf -->\n\n# Q4 Summary\n\nBody") == "Q4 Summary"
    assert notebook._markdown_title("---\ntitle: x\n---\n\n<!-- note -->\n# Real Heading\n") == "Real Heading"


def test_cli_nb_ls_show_new_and_add_exit_codes(monkeypatch):
    monkeypatch.setattr(
        google_auth,
        "account_status",
        lambda name, lookup=False: google_auth.AccountStatus(name, "oauth", "me@gmail.com", [], None),
    )
    nb = notebook.Notebook("nb-1", "notebooks/nb-1", "Agent Quickstart", "2026-11-30T10:00:00Z")
    src = notebook.Source("s1", "notebooks/nb-1/sources/s1", "Gemini Docs", "web", "https://ai.google.dev", state="ACTIVE")

    monkeypatch.setattr(notebook, "list_notebooks", lambda owned_only=True, n=0: [nb])
    r = CliRunner().invoke(app, ["nb", "ls"])
    assert r.exit_code == 0, r.output
    assert r.stdout == "Agent Quickstart\t30 Nov 2026\tnb-1\n"

    # Hidden alias `notebook` works identically
    rj = CliRunner().invoke(app, ["notebook", "ls", "--json"])
    assert rj.exit_code == 0
    assert json.loads(rj.stdout)[0]["id"] == "nb-1"

    monkeypatch.setattr(notebook, "resolve_notebook", lambda ref: nb)
    monkeypatch.setattr(notebook, "list_sources", lambda nid: [src])
    rs = CliRunner().invoke(app, ["nb", "show", "Agent"])
    assert rs.exit_code == 0
    assert rs.stdout == "Gemini Docs\tweb\thttps://ai.google.dev\tACTIVE\n"

    monkeypatch.setattr(notebook, "create_notebook", lambda title: nb)
    rn = CliRunner().invoke(app, ["nb", "new", "Agent Quickstart"])
    assert rn.exit_code == 0
    assert rn.stdout.strip() == "nb-1"

    # Partial failure in `nb add` names the failure on stderr and exits 1
    monkeypatch.setattr(
        notebook,
        "add_sources",
        lambda nid, targets, **kw: [
            notebook.AddResult("https://ok.test", "added", src),
            notebook.AddResult("missing.pdf", "failed", None, "file not found: missing.pdf"),
        ],
    )
    ra = CliRunner().invoke(app, ["nb", "add", "nb-1", "https://ok.test", "missing.pdf"])
    assert ra.exit_code == 1
    assert "added\tGemini Docs\tweb\ts1" in ra.stdout
    assert "FAILED missing.pdf: file not found: missing.pdf" in ra.stderr


@pytest.mark.skipif(
    not os.environ.get("KO_LIVE_TESTS") or not google_auth.token_file().exists(),
    reason="live smoke test (requires KO_LIVE_TESTS=1 and a personal Gmail token)",
)
def test_live_notebook_list_smoke():
    nbs = notebook.list_notebooks(n=5)
    assert isinstance(nbs, list)
