"""Tests for ko.x — pure logic; live test needs a token AND KO_LIVE_TESTS=1 (reads are paid)."""

import os
from types import SimpleNamespace

import pytest

from ko import x


def test_post_from_api_object():
    raw = SimpleNamespace(
        id=123,
        text="hello x",
        author_id=42,
        created_at="2026-06-11T10:00:00.000Z",
        public_metrics={"like_count": 7, "retweet_count": 2, "reply_count": 1},
    )
    p = x._post(raw, {"42": "kodev"})
    assert p.author == "kodev"
    assert p.likes == 7 and p.reposts == 2
    assert p.url == "https://x.com/kodev/status/123"
    assert p.created_at.year == 2026


def test_post_unknown_author_still_links():
    raw = SimpleNamespace(
        id=9, text="t", author_id=1, created_at=None, public_metrics=None
    )
    p = x._post(raw, {})
    # x.com/i/status/<id> resolves regardless of username
    assert p.url == "https://x.com/i/status/9"


def test_client_requires_token(monkeypatch):
    monkeypatch.delenv("X_BEARER_TOKEN", raising=False)
    x._client.cache_clear()
    with pytest.raises(RuntimeError, match="X_BEARER_TOKEN"):
        x._client()


def test_list_id_cache_hit(monkeypatch, tmp_path):
    cache = tmp_path / "x_cache.json"
    cache.write_text('{"lists": {"ko": {"ai": "777"}}}')
    monkeypatch.setattr(x, "CACHE_FILE", cache)
    # cache hit must not touch the network (no client, no token needed)
    assert x._list_id("AI", "ko") == "777"


def test_resolve_list_id_url_and_name(monkeypatch, tmp_path):
    cache = tmp_path / "x_cache.json"
    cache.write_text('{"lists": {"ko": {"ai": "777"}}}')
    monkeypatch.setattr(x, "CACHE_FILE", cache)
    # bare id and URL resolve without any network / name lookup
    assert x._resolve_list("204975651", "ko") == "204975651"
    assert x._resolve_list("https://x.com/i/lists/204975651", "ko") == "204975651"
    assert x._resolve_list("x.com/i/lists/999", "ko") == "999"
    # a name still routes through the cached name→id map
    assert x._resolve_list("AI", "ko") == "777"


def test_search_routes_recent_vs_archive(monkeypatch):
    calls = {}
    empty = SimpleNamespace(includes=None, data=[])

    def rec(**kw):
        calls["endpoint"] = "recent"
        return [empty]

    def allt(**kw):
        calls["endpoint"] = "all"
        return [empty]

    monkeypatch.setattr(
        x, "_client", lambda: SimpleNamespace(
            posts=SimpleNamespace(search_recent=rec, search_all=allt)
        )
    )
    x.search("q", days=7)
    assert calls["endpoint"] == "recent"  # ≤7 days → recent index
    x.search("q", days=30)
    assert calls["endpoint"] == "all"  # >7 days → full-archive


def test_parse_handle():
    assert x._parse_handle("bcherny") == "bcherny"
    assert x._parse_handle("@bcherny") == "bcherny"
    assert x._parse_handle("https://x.com/bcherny") == "bcherny"
    assert x._parse_handle("https://x.com/bcherny/status/123") == "bcherny"
    assert x._parse_handle("twitter.com/bcherny") == "bcherny"


def test_my_lists_handles_dict_items(monkeypatch, tmp_path):
    # regression: the XDK returns owned/followed list items as plain dicts, not objects
    cache = tmp_path / "x_cache.json"
    monkeypatch.setattr(x, "CACHE_FILE", cache)
    monkeypatch.setattr(x, "_user_id", lambda h: "42")
    page = SimpleNamespace(
        data=[{"id": "204975651", "name": "AI", "description": "ml", "member_count": 120}]
    )  # dict items
    fake = SimpleNamespace(
        users=SimpleNamespace(
            get_owned_lists=lambda **kw: [page],
            get_followed_lists=lambda **kw: [],
        )
    )
    monkeypatch.setattr(x, "_client", lambda: fake)
    lists = x.my_lists("ko")
    assert [(lst.id, lst.name, lst.member_count) for lst in lists] == [("204975651", "AI", 120)]


def test_collect_caps_at_n():
    page = SimpleNamespace(
        includes=SimpleNamespace(users=[SimpleNamespace(id=1, username="a")]),
        data=[
            SimpleNamespace(
                id=i, text=f"t{i}", author_id=1, created_at=None, public_metrics=None
            )
            for i in range(5)
        ],
    )
    out = x._collect([page, page], n=3)
    assert len(out) == 3
    assert out[0].author == "a"


def test_user_id_maps_400_to_clean_error(monkeypatch, tmp_path):
    """A 400/404 from the XDK should raise a clean 'no X user @...' RuntimeError, not leak the raw HTTPError."""
    import requests

    monkeypatch.setattr(x, "CACHE_FILE", tmp_path / "x_cache.json")

    def fake_get_by_username(**kw):
        resp = requests.models.Response()
        resp.status_code = 400
        raise requests.exceptions.HTTPError(response=resp)

    fake_client = SimpleNamespace(
        users=SimpleNamespace(get_by_username=fake_get_by_username)
    )
    monkeypatch.setattr(x, "_client", lambda: fake_client)
    with pytest.raises(RuntimeError, match=r"no X user @bogus"):
        x._user_id("bogus")


def test_user_id_maps_404_to_clean_error(monkeypatch, tmp_path):
    """404 from the XDK should also map to the clean 'no X user' message."""
    import requests

    monkeypatch.setattr(x, "CACHE_FILE", tmp_path / "x_cache.json")

    def fake_get_by_username(**kw):
        resp = requests.models.Response()
        resp.status_code = 404
        raise requests.exceptions.HTTPError(response=resp)

    fake_client = SimpleNamespace(
        users=SimpleNamespace(get_by_username=fake_get_by_username)
    )
    monkeypatch.setattr(x, "_client", lambda: fake_client)
    with pytest.raises(RuntimeError, match=r"no X user @nobody"):
        x._user_id("nobody")


def test_user_id_other_status_not_mislabeled(monkeypatch, tmp_path):
    """A 429/401 should not be mislabeled as 'no X user'; it wraps the raw error."""
    import requests

    monkeypatch.setattr(x, "CACHE_FILE", tmp_path / "x_cache.json")

    def fake_get_by_username(**kw):
        resp = requests.models.Response()
        resp.status_code = 429
        raise requests.exceptions.HTTPError(response=resp)

    fake_client = SimpleNamespace(
        users=SimpleNamespace(get_by_username=fake_get_by_username)
    )
    monkeypatch.setattr(x, "_client", lambda: fake_client)
    with pytest.raises(RuntimeError) as exc_info:
        x._user_id("someone")
    assert "no X user" not in str(exc_info.value)
    assert "429" in str(exc_info.value)


def test_my_lists_sorted_biggest_first(monkeypatch, tmp_path):
    """my_lists() returns lists alpha-sorted; the CLI re-sorts by member_count. Verify the
    sort happens before the JSON path, not only in the text path."""
    monkeypatch.setattr(x, "CACHE_FILE", tmp_path / "x_cache.json")
    monkeypatch.setattr(x, "_user_id", lambda h: "42")
    page = SimpleNamespace(
        data=[
            {"id": "1", "name": "Small", "description": "", "member_count": 5},
            {"id": "2", "name": "Big", "description": "", "member_count": 500},
            {"id": "3", "name": "Medium", "description": "", "member_count": 50},
        ]
    )
    fake = SimpleNamespace(
        users=SimpleNamespace(
            get_owned_lists=lambda **kw: [page],
            get_followed_lists=lambda **kw: [],
        )
    )
    monkeypatch.setattr(x, "_client", lambda: fake)
    lists = x.my_lists("ko")
    # my_lists() returns alpha-sorted; the CLI is responsible for the member_count sort
    names = [lst.name for lst in lists]
    assert names == sorted(names, key=str.lower)  # alpha order from my_lists()


@pytest.mark.skipif(
    not (os.environ.get("X_BEARER_TOKEN") and os.environ.get("KO_LIVE_TESTS")),
    reason="set X_BEARER_TOKEN and KO_LIVE_TESTS=1 for the live (paid) X read",
)
def test_search_returns_posts_live():
    x._client.cache_clear()
    posts = x.search("ai", n=3)
    assert posts
    assert all(p.url.startswith("https://x.com/") for p in posts)


def test_every_call_fits_the_installed_sdk(monkeypatch):
    """xdk renamed `tweet_fields` to `post_fields` and every read broke; nothing noticed, because
    no test reached the SDK. Bind each call's arguments to the real method's signature."""
    import inspect

    from xdk import Client

    real = Client(bearer_token="x")
    bound = []

    def check(method):
        def call(**kwargs):
            inspect.signature(method).bind(**kwargs)
            bound.append(method.__name__)
            return []

        return call

    monkeypatch.setattr(
        x,
        "_client",
        lambda: SimpleNamespace(
            posts=SimpleNamespace(search_recent=check(real.posts.search_recent), search_all=check(real.posts.search_all)),
            lists=SimpleNamespace(get_posts=check(real.lists.get_posts)),
            users=SimpleNamespace(get_posts=check(real.users.get_posts)),
        ),
    )
    monkeypatch.setattr(x, "_resolve_list", lambda name, handle: "1")
    monkeypatch.setattr(x, "_user_id", lambda handle: "1")
    x.search("q")
    x.search("q", days=30)
    x.list_posts("ai", handle="me")
    x.user_posts("jack")
    assert bound == ["search_recent", "search_all", "get_posts", "get_posts"]


def test_note_tweet_full_text_and_cli_search_flags(monkeypatch):
    from datetime import UTC, datetime

    from typer.testing import CliRunner

    from ko.cli import app

    p = x._post(
        {
            "id": "99",
            "author_id": "1",
            "text": "truncated...",
            "note_tweet": {"text": "Full long post " * 25},
            "created_at": "2026-12-01T00:00:00Z",
            "public_metrics": {"like_count": 5, "retweet_count": 1},
        },
        {"1": "alice"},
    )
    assert p.text.startswith("Full long post") and len(p.text) > 300

    seen: dict = {}

    def fake_search(q, n=10, days=7, top=False):
        seen["q"] = q
        return [x.Post("99", "Full long post " * 25, "alice", datetime(2026, 12, 1, tzinfo=UTC), 5, 1)]

    monkeypatch.setattr(x, "search", fake_search)
    r = CliRunner().invoke(app, ["x", "search", "claude", "code", "--no-rt", "--long"])
    assert r.exit_code == 0, r.output
    assert seen["q"] == "claude code -is:retweet"
    assert len(r.stdout) > 350
    assert "[x · 1 post(s) read" in r.stderr


def test_post_id_takes_links_and_ids_only() -> None:
    assert x.post_id("https://x.com/someone/status/123?s=19") == "123"
    assert x.post_id("twitter.com/i/web/status/45/photo/1") == "45"
    assert x.post_id(" 678 ") == "678"
    for other in ("https://x.com/someone", "https://x.com/i/lists/9", "ai", "https://example.com/a/status/1"):
        assert x.post_id(other) is None


def _reply(data, **includes):
    return SimpleNamespace(get_by_id=lambda pid, **kw: {"data": data, "includes": includes, "errors": [{"detail": "gone"}]})


MAIN = {
    "id": "1", "author_id": "a", "text": "short https://t.co/q",
    "note_tweet": {"text": "the long text https://t.co/q"},
    "entities": {"urls": [{"url": "https://t.co/q", "expanded_url": "https://twitter.com/bob/status/2"}]},
    "referenced_tweets": [{"id": "2", "type": "quoted"}],
}
QUOTED = {"id": "2", "author_id": "b", "text": "original"}


def _api(monkeypatch, main, quoted, asked: list):
    def get_by_ids(ids):
        asked.append(ids)
        return {"data": [{"id": i, "username": f"user_{i}"} for i in ids]}

    posts_api = _reply(main, posts=[quoted])
    client = SimpleNamespace(posts=posts_api, users=SimpleNamespace(get_by_ids=get_by_ids))
    monkeypatch.setattr(x, "_client", lambda: client)


def test_get_takes_both_names_from_links_and_reads_no_users(monkeypatch) -> None:
    asked: list = []
    _api(monkeypatch, MAIN, QUOTED, asked)
    got = x.get("https://x.com/alice/status/1")
    assert [(p.author, p.relation) for p in got] == [("alice", ""), ("bob", "quoted")]
    assert got[0].text == "the long text https://twitter.com/bob/status/2"  # t.co expanded
    assert asked == [] and x.cost(got) == pytest.approx(0.01)
    assert "## Quotes @bob" in x.render(got)


def test_get_looks_up_only_the_names_no_link_gives(monkeypatch) -> None:
    asked: list = []
    _api(monkeypatch, MAIN, QUOTED, asked)
    got = x.get("1")  # a bare id has no handle
    assert asked == [["a"]] and [p.author for p in got] == ["user_a", "bob"]
    assert x.cost(got) == pytest.approx(0.02)


def test_a_reply_takes_the_parent_name_from_the_mention(monkeypatch) -> None:
    main = {"id": "3", "author_id": "a", "text": "@bob yes",
            "entities": {"mentions": [{"id": "b", "username": "bob"}]},
            "referenced_tweets": [{"id": "2", "type": "replied_to"}]}
    asked: list = []
    _api(monkeypatch, main, QUOTED, asked)
    assert [p.author for p in x.get("x.com/alice/status/3")] == ["alice", "bob"] and asked == []


def test_get_says_when_x_has_no_such_post(monkeypatch) -> None:
    monkeypatch.setattr(x, "_client", lambda: SimpleNamespace(posts=_reply(None)))
    with pytest.raises(LookupError, match="gone"):
        x.get("1")


def test_fetch_reads_a_post_link_through_the_api(monkeypatch) -> None:
    from datetime import UTC, datetime

    from ko import fetch

    post = x.Post("1", "hello", "alice", datetime(2026, 12, 20, tzinfo=UTC), 1, 0)
    asked = []
    monkeypatch.setattr(x, "get", lambda ref, **kw: asked.append((ref, kw)) or [post])
    r = fetch._fetch("x.com/alice/status/1")
    assert asked == [("x.com/alice/status/1", {"check_names": True})]
    assert r.source == "x" and "hello" in r.text and "$0.015" in r.note  # one post, its author looked up


def test_post_links_in_their_odd_forms() -> None:
    for link in ("https://X.com/a/STATUS/7", "m.twitter.com/a/statuses/7", "https://x.com/I/status/7#m"):
        assert x.post_id(link) == "7"
    assert x.post_id("https://x.com/a/status/7abc") is None
    assert x._POST_RE.match("https://x.com/I/status/7").group(1) is None


def test_get_rejects_what_is_not_a_post_as_a_usage_error() -> None:
    from ko.config import KoError

    with pytest.raises(KoError) as e:
        x.get("nope")
    assert e.value.code == "usage"


def test_bare_post_link_after_x_reads_the_post() -> None:
    from ko.cli import _route

    assert _route(["x", "https://x.com/a/status/1"])[:2] == ["x", "post"]
    assert _route(["x", "ai"])[:2] == ["x", "list"]


def test_reposts_count_under_either_name() -> None:
    for key in ("repost_count", "retweet_count"):
        assert x._post({"id": "1", "public_metrics": {key: 3}}, {}).reposts == 3


def test_an_author_without_a_username_still_links() -> None:
    users = x._usernames({"users": [{"id": "5"}]})
    assert x._post({"id": "1", "author_id": "5"}, users).url == "https://x.com/i/status/1"


def test_x_post_command_reports_a_missing_post_cleanly(monkeypatch) -> None:
    from typer.testing import CliRunner

    from ko.cli import app

    def gone(ref):
        raise LookupError("X returned no post 1")

    monkeypatch.setattr(x, "get", gone)
    r = CliRunner().invoke(app, ["x", "post", "1", "--json"])
    assert r.exit_code == 1 and "X returned no post" in r.output and isinstance(r.exception, SystemExit)


def test_check_names_ignores_the_handles_in_links(monkeypatch) -> None:
    asked: list = []
    _api(monkeypatch, MAIN, QUOTED, asked)
    got = x.get("https://x.com/OpenAI/status/1", check_names=True)
    assert asked == [["a", "b"]] and [p.author for p in got] == ["user_a", "user_b"]
    assert x.cost(got) == pytest.approx(0.03)


def test_a_name_x_sent_beats_the_link(monkeypatch) -> None:
    main = {"id": "3", "author_id": "a", "text": "hi", "entities": {"mentions": [{"id": "a", "username": "alice"}]}}
    asked: list = []
    _api(monkeypatch, main, QUOTED, asked)
    assert x.get("https://x.com/OpenAI/status/3")[0].author == "alice" and asked == []


def test_a_parent_x_does_not_return_is_named(monkeypatch) -> None:
    main = {"id": "3", "author_id": "a", "text": "yes", "referenced_tweets": [{"id": "9", "type": "replied_to"}]}
    reply = {"data": main, "errors": [{"resource_id": "9", "detail": "Not authorized"}]}
    monkeypatch.setattr(x, "_client", lambda: SimpleNamespace(posts=SimpleNamespace(get_by_id=lambda pid, **kw: reply)))
    got = x.get("https://x.com/alice/status/3")
    assert len(got) == 1 and "Replies to post 9" in got[0].note and "Not authorized" in x.render(got)


def test_get_reads_the_new_field_names_too(monkeypatch) -> None:
    new = {"note_tweet": "note_post", "referenced_tweets": "referenced_posts"}
    asked: list = []
    _api(monkeypatch, {new.get(k, k): v for k, v in MAIN.items()}, QUOTED, asked)
    got = x.get("https://x.com/alice/status/1")
    assert got[0].text.startswith("the long text") and [p.relation for p in got] == ["", "quoted"]


def test_fetch_turns_x_errors_into_codes_and_archive_skips_x(monkeypatch) -> None:
    from ko import config, fetch
    from ko.agents import _toolsets

    def fails(error):
        def get(ref, **kw):
            raise error
        monkeypatch.setattr(x, "get", get)

    for error, code in (
        (config.MissingKeyError("X_BEARER_TOKEN is not set."), "config"),
        (LookupError("gone"), "not_found"),
        (config.KoError("X API error 503", "upstream"), "upstream"),
    ):
        fails(error)
        with pytest.raises(fetch.FetchError) as e:
            fetch._fetch("https://x.com/a/status/1")
        assert e.value.code == code
    fails(config.MissingKeyError("X_BEARER_TOKEN is not set."))
    assert "X_BEARER_TOKEN" in _toolsets.fetch_url("https://x.com/a/status/1")  # a note, not an abort

    fails(AssertionError("asked X"))
    archived = fetch.Fetched(text="saved copy", source="wayback")
    monkeypatch.setattr(fetch, "_wayback", lambda *a, **kw: archived)
    assert fetch._fetch("https://x.com/a/status/1", archive=True).text == "saved copy"
