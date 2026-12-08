"""Offline tests for ko.reddit (app-only OAuth client + CLI + bare routing)."""

from __future__ import annotations

import json
import time

import httpx2 as httpx
import pytest
from typer.testing import CliRunner

from ko import reddit
from ko.cli import _route, app

runner = CliRunner()


@pytest.fixture(autouse=True)
def _clean_reddit(monkeypatch):
    reddit._TOKEN_CACHE.clear()
    monkeypatch.setenv("REDDIT_CLIENT_ID", "cid_test")
    monkeypatch.setenv("REDDIT_CLIENT_SECRET", "sec_test")
    yield
    reddit._TOKEN_CACHE.clear()


def test_parse_thread_url_and_ref():
    assert reddit.parse_thread_url("https://www.reddit.com/r/LocalLLaMA/comments/1abc23/my_post/") == (
        "LocalLLaMA",
        "1abc23",
    )
    assert reddit.parse_thread_url("https://old.reddit.com/comments/1abc23/") == (None, "1abc23")
    assert reddit.parse_thread_url("https://redd.it/1abc23") == (None, "1abc23")
    assert reddit.parse_thread_url("https://www.reddit.com/r/Python/s/xYz99") is None
    assert reddit.parse_thread_url("https://example.com/r/Python/comments/1abc23/") is None

    assert reddit.parse_thread_ref("1abc23") == (None, "1abc23")
    with pytest.raises(reddit.RedditError) as exc:
        reddit.parse_thread_ref("https://www.reddit.com/r/Python/s/xYz99")
    assert exc.value.code == "usage" and "/s/" in exc.value.msg


def test_missing_creds_raises_config_error(monkeypatch):
    monkeypatch.delenv("REDDIT_CLIENT_ID", raising=False)
    monkeypatch.delenv("REDDIT_CLIENT_SECRET", raising=False)
    monkeypatch.setattr(reddit.config, "setting", lambda *a, **k: "")
    assert not reddit.is_configured()
    with pytest.raises(reddit.RedditError) as exc:
        reddit.search("xpeng")
    assert exc.value.code == "config" and "REDDIT_CLIENT_ID" in exc.value.msg


def test_search_auth_caches_token_and_filters_window(monkeypatch):
    token_calls = 0
    get_calls: list[tuple[str, dict]] = []
    now = time.time()

    def fake_post(url, *, auth, data, headers, timeout):
        nonlocal token_calls
        token_calls += 1
        assert url == reddit.TOKEN_URL
        assert auth == ("cid_test", "sec_test")
        assert data == {"grant_type": "client_credentials"}
        assert "kotools" in headers["User-Agent"]
        return httpx.Response(
            200,
            json={"access_token": "tok1", "expires_in": 3600},
            request=httpx.Request("POST", url),
        )

    def fake_get(url, *, params, headers, timeout, follow_redirects):
        get_calls.append((url, dict(params)))
        assert headers["Authorization"] == "bearer tok1"
        assert params["raw_json"] == "1"
        payload = {
            "data": {
                "children": [
                    {
                        "kind": "t3",
                        "data": {
                            "id": "new1",
                            "title": "Xpeng X9 review",
                            "subreddit": "ElectricVehicles",
                            "author": "alice",
                            "score": 140,
                            "num_comments": 42,
                            "created_utc": now - 5 * 86400,
                            "permalink": "/r/ElectricVehicles/comments/new1/xpeng_x9/",
                            "is_self": True,
                            "selftext": "Great van.",
                        },
                    },
                    {
                        "kind": "t3",
                        "data": {
                            "id": "old1",
                            "title": "Old Xpeng rumour",
                            "subreddit": "ElectricVehicles",
                            "author": "bob",
                            "score": 20,
                            "num_comments": 5,
                            "created_utc": now - 40 * 86400,
                            "permalink": "/r/ElectricVehicles/comments/old1/old/",
                            "is_self": True,
                        },
                    },
                ]
            }
        }
        return httpx.Response(200, json=payload, request=httpx.Request("GET", url))

    monkeypatch.setattr(reddit.httpx, "post", fake_post)
    monkeypatch.setattr(reddit.httpx, "get", fake_get)

    posts = reddit.search("xpeng x9", sub="r/ElectricVehicles", days=14, n=10)
    assert [p.id for p in posts] == ["new1"]
    assert get_calls[0][0] == "https://oauth.reddit.com/r/ElectricVehicles/search"
    assert get_calls[0][1]["restrict_sr"] == "1" and get_calls[0][1]["t"] == "month"

    # Second call reuses the cached bearer token (no second POST /access_token)
    reddit.search("xpeng", n=5)
    assert token_calls == 1


def test_thread_parses_nested_comments_and_rejects_wrong_subreddit(monkeypatch):
    monkeypatch.setattr(reddit, "_get_token", lambda force_refresh=False: "tok1")
    payload = [
        {
            "data": {
                "children": [
                    {
                        "kind": "t3",
                        "data": {
                            "id": "abc12",
                            "title": "Test thread",
                            "subreddit": "LocalLLaMA",
                            "author": "op",
                            "score": 99,
                            "num_comments": 2,
                            "created_utc": 1750000000,
                            "permalink": "/r/LocalLLaMA/comments/abc12/test_thread/",
                            "is_self": True,
                            "selftext": "Body text",
                        },
                    }
                ]
            }
        },
        {
            "data": {
                "children": [
                    {
                        "kind": "t1",
                        "data": {
                            "id": "c1",
                            "author": "u1",
                            "score": 15,
                            "created_utc": 1750000100,
                            "body": "Top comment",
                            "replies": {
                                "data": {
                                    "children": [
                                        {
                                            "kind": "t1",
                                            "data": {
                                                "id": "c2",
                                                "author": "u2",
                                                "score": 7,
                                                "created_utc": 1750000200,
                                                "body": "Nested reply",
                                                "replies": "",
                                            },
                                        },
                                        {"kind": "more", "data": {"count": 5}},
                                    ]
                                }
                            },
                        },
                    },
                    {"kind": "t1", "data": {"id": "c_del", "author": "[deleted]", "body": "[deleted]", "replies": ""}},
                ]
            }
        },
    ]
    monkeypatch.setattr(
        reddit.httpx,
        "get",
        lambda url, **kw: httpx.Response(200, json=payload, request=httpx.Request("GET", url)),
    )

    t = reddit.thread("https://www.reddit.com/r/LocalLLaMA/comments/abc12/test_thread/")
    assert t.post.title == "Test thread"
    assert len(t.comments) == 1 and t.comments[0].replies[0].body == "Nested reply"
    md = reddit.render_thread_md(t)
    assert "# Test thread" in md and "Top comment" in md and "  - **u/u2**" in md

    with pytest.raises(reddit.RedditError, match="is in r/LocalLLaMA, not r/Python") as exc:
        reddit.thread("https://www.reddit.com/r/Python/comments/abc12/x/")
    assert exc.value.code == "not_found"


def test_cli_reddit_search_thread_and_bare_routing(monkeypatch):
    assert _route(["reddit", "xpeng", "x9"]) == ["reddit", "search", "xpeng", "x9"]
    assert _route(["reddit", "-r", "LocalLLaMA", "qwen"]) == ["reddit", "search", "-r", "LocalLLaMA", "qwen"]
    assert _route(["reddit", "https://www.reddit.com/r/Python/comments/abc12/t/"]) == [
        "reddit",
        "thread",
        "https://www.reddit.com/r/Python/comments/abc12/t/",
    ]

    post = reddit.Post(
        id="p1",
        title="Hello world",
        subreddit="Python",
        author="alice",
        score=42,
        num_comments=7,
        created_utc=1750000000,
        date="2025-06-15",
        url="https://www.reddit.com/r/Python/comments/p1/hello/",
    )
    monkeypatch.setattr(reddit, "search", lambda q, **kw: [post])
    r = runner.invoke(app, ["reddit", "search", "hello", "world"])
    assert r.exit_code == 0, r.output
    assert r.stdout.strip() == "2025-06-15\t42\t7\tr/Python\tHello world\thttps://www.reddit.com/r/Python/comments/p1/hello/"

    rj = runner.invoke(app, ["reddit", "search", "hello", "--json"])
    assert rj.exit_code == 0 and json.loads(rj.stdout)[0]["id"] == "p1"

    monkeypatch.setattr(reddit, "thread", lambda ref, **kw: reddit.Thread(post=post, comments=[]))
    rt = runner.invoke(app, ["reddit", "thread", "p1"])
    assert rt.exit_code == 0 and "# Hello world" in rt.stdout
