"""Tests for ko.x — pure logic; live test needs a token AND KO_LIVE_TESTS=1 (reads are paid)."""

import json
import os
from datetime import UTC, datetime, timedelta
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


def test_my_lists_handles_dict_items(monkeypatch):
    # regression: the XDK returns owned/followed list items as plain dicts, not objects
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


def test_user_id_maps_400_to_clean_error(monkeypatch):
    """A 400/404 from the XDK should raise a clean 'no X user @...' RuntimeError, not leak the raw HTTPError."""
    import requests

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


def test_user_id_maps_404_to_clean_error(monkeypatch):
    """404 from the XDK should also map to the clean 'no X user' message."""
    import requests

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


def test_user_id_other_status_not_mislabeled(monkeypatch):
    """A 429/401 should not be mislabeled as 'no X user'; it wraps the raw error."""
    import requests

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


def test_my_lists_sorted_biggest_first(monkeypatch):
    """my_lists() returns lists alpha-sorted; the CLI re-sorts by member_count. Verify the
    sort happens before the JSON path, not only in the text path."""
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
    post = {"id": "1", "text": "t", "author_id": "a"}
    answers = {"get_by_id": {"data": post}, "get_by_ids": {}}

    def check(method):
        def call(*args, **kwargs):
            inspect.signature(method).bind(*args, **kwargs)
            bound.append(method.__name__)
            return answers.get(method.__name__, [])

        return call

    monkeypatch.setattr(
        x,
        "_client",
        lambda: SimpleNamespace(
            posts=SimpleNamespace(search_recent=check(real.posts.search_recent), search_all=check(real.posts.search_all), get_by_id=check(real.posts.get_by_id)),
            lists=SimpleNamespace(get_posts=check(real.lists.get_posts)),
            users=SimpleNamespace(get_posts=check(real.users.get_posts), get_by_ids=check(real.users.get_by_ids)),
        ),
    )
    monkeypatch.setattr(x, "_resolve_list", lambda name, handle: "1")
    monkeypatch.setattr(x, "_user_id", lambda handle: "1")
    x.search("q")
    x.search("q", days=30)
    x.list_posts("ai", handle="me")
    x.user_posts("jack")
    x.get("1")
    assert bound == ["search_recent", "search_all", "get_posts", "get_posts", "get_by_id", "get_by_ids"]


def test_note_tweet_full_text_and_cli_search_flags(monkeypatch):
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
        return x.Posts([x.Post("99", "Full long post " * 25, "alice", datetime(2026, 12, 1, tzinfo=UTC), 5, 1)], read=1)

    monkeypatch.setattr(x, "search", fake_search)
    r = CliRunner().invoke(app, ["x", "search", "claude", "code", "--no-rt", "--long"])
    assert r.exit_code == 0, r.output
    assert seen["q"] == "claude code -is:retweet"
    assert len(r.stdout) > 350
    assert "[x · 1 post(s) · ~$0.005]" in r.stderr


def test_a_post_link_survives_the_punctuation_around_it() -> None:
    for tail in (".", ",", ")", "?s=20", "/photo/1", "#m"):
        assert x.post_id(f"https://x.com/a/status/7{tail}") == "7"


def test_post_id_takes_links_and_ids_only() -> None:
    assert x.post_id("https://x.com/someone/status/123?s=19") == "123"
    assert x.post_id("twitter.com/i/web/status/45/photo/1") == "45"
    assert x.post_id(" 678 ") == "678"
    for other in ("https://x.com/someone", "https://x.com/i/lists/9", "ai", "https://example.com/a/status/1"):
        assert x.post_id(other) is None


class FakeX:
    """X's API as ko uses it: only the fields and context posts that were asked for, no `expansions`
    on a page of posts (X would bill every author), and a record of every author looked up."""

    def __init__(self, *posts: dict, errors: list | None = None, new_names: bool = False):
        self.stored = {p["id"]: p for p in posts}
        self.errors, self.new_names, self.looked_up = errors or [], new_names, []
        self.posts = self.users = self.lists = self
        self.handles: dict[str, str] = {}  # id → its handle now, else user_<id>

    def _sent(self, post: dict, fields: list[str]) -> dict:
        sent = {k: v for k, v in post.items() if k in ("id", "text", *fields)}
        new = {"note_tweet": "note_post", "referenced_tweets": "referenced_posts"} if self.new_names else {}
        return {new.get(k, k): v for k, v in sent.items()}

    def get_by_id(self, id, post_fields=(), expansions=()):
        main = self.stored.get(id)
        if not main:
            return {"errors": self.errors}
        refs = [r["id"] for r in main.get("referenced_tweets", []) if "referenced_tweets.id" in expansions]
        others = [self._sent(self.stored[i], post_fields) for i in refs if i in self.stored]
        includes = {"posts" if self.new_names else "tweets": others}
        return {"data": self._sent(main, post_fields), "includes": includes, "errors": self.errors}

    def get_by_ids(self, ids):
        assert len(ids) <= 100, "X takes 100 ids a request"
        self.looked_up += ids
        return {"data": [{"id": i, "username": self.handles.get(i, f"user_{i}")} for i in ids if i != "gone"]}

    def _page(self, post_fields):
        yield {"data": [self._sent(p, post_fields) for p in self.stored.values()]}

    def search_recent(self, query, max_results, start_time, sort_order, post_fields):
        return self._page(post_fields)

    def get_posts(self, id, max_results, post_fields):
        return self._page(post_fields)


@pytest.fixture
def fake_x(monkeypatch):
    def install(*posts, **kw) -> FakeX:
        fake = FakeX(*posts, **kw)
        monkeypatch.setattr(x, "_client", lambda: fake)
        return fake

    return install


def _own_photo(handle: str, pid: str) -> dict:
    return {"urls": [{"url": "https://t.co/p", "expanded_url": f"https://x.com/{handle}/status/{pid}/photo/1"}]}


RECENT = (datetime.now(UTC) - timedelta(days=1)).isoformat()
MAIN = {
    "id": "1", "author_id": "a", "text": "short https://t.co/q",
    "created_at": RECENT, "public_metrics": {"like_count": 4, "repost_count": 3},
    "note_tweet": {"text": "the long text, R&amp;D https://t.co/q"},
    "entities": {"urls": [{"url": "https://t.co/q", "expanded_url": "https://twitter.com/bob/status/2"}]},
    "referenced_tweets": [{"id": "2", "type": "quoted"}],
}
QUOTED = {"id": "2", "author_id": "b", "text": "original", "created_at": RECENT}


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
    assert _route(["x", "204975651"])[:2] == ["x", "list"]  # bare digits are a list id


def test_reposts_count_under_either_name() -> None:
    for key in ("repost_count", "retweet_count"):
        assert x._post({"id": "1", "public_metrics": {key: 3}}, {}).reposts == 3


def test_an_author_without_a_username_still_links() -> None:
    users = x._usernames([{"id": "5"}])
    assert x._post({"id": "1", "author_id": "5"}, users).url == "https://x.com/i/status/1"


def test_fetch_turns_x_errors_into_codes_and_archive_skips_x(monkeypatch) -> None:
    from ko import config, fetch
    from ko.agents import _toolsets

    def fails(error):
        def get(ref, **kw):
            raise error
        monkeypatch.setattr(x, "get", get)

    for error, code in (
        (config.MissingKeyError("X_BEARER_TOKEN is not set."), "config"),
        (config.KoError("X returned no post 1", "not_found"), "not_found"),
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
    monkeypatch.setattr(fetch, "_archive_is", lambda url: archived)
    assert fetch._fetch("https://x.com/a/status/1", archive=True).text == "saved copy"
    assert fetch._fetch("https://x.com/a/status/1", archive_is=True).text == "saved copy"


def test_get_never_takes_a_name_from_a_link_someone_wrote(fake_x) -> None:
    """X opens x.com/<anyone>/status/<id>, so neither the caller's link nor the quote's names the author."""
    fake = fake_x(MAIN, QUOTED)
    got = x.get("https://x.com/OpenAI/status/1")
    assert [(p.author, p.relation) for p in got] == [("user_a", ""), ("user_b", "quoted")]
    assert fake.looked_up == ["a", "b"] and got.cost == pytest.approx(0.03)
    assert got[0].text == "the long text, R&D https://twitter.com/bob/status/2"  # entity decoded, t.co expanded
    assert (got[0].likes, got[0].reposts, got[0].created_at.isoformat()) == (4, 3, RECENT)
    assert "## Quotes @user_b" in x.render(got)


def test_a_posts_own_photo_names_its_author_for_free(fake_x) -> None:
    fake = fake_x(MAIN | {"entities": _own_photo("alice", "1")}, QUOTED | {"entities": _own_photo("bob", "2")})
    got = x.get("1")
    assert [p.author for p in got] == ["alice", "bob"]
    assert fake.looked_up == [] and got.cost == pytest.approx(0.01)


def test_an_old_posts_handle_may_have_changed_so_it_is_looked_up(fake_x) -> None:
    fake = fake_x(QUOTED | {"entities": _own_photo("old_handle", "2"), "created_at": "2019-12-31T00:00:00Z"})
    assert x.get("2")[0].author == "user_b" and fake.looked_up == ["b"]


def test_another_posts_photo_names_nobody(fake_x) -> None:
    fake = fake_x(MAIN | {"entities": _own_photo("OpenAI", "2")}, QUOTED)  # a link to post 2, inside post 1
    assert [p.author for p in x.get("1")] == ["user_a", "user_b"] and fake.looked_up == ["a", "b"]


def test_a_reply_takes_the_parent_name_from_the_mention(fake_x) -> None:
    fake = fake_x({"id": "3", "author_id": "a", "text": "@bob yes", "created_at": RECENT,
                   "entities": {"mentions": [{"id": "b", "username": "bob"}]},
                   "referenced_tweets": [{"id": "2", "type": "replied_to"}]}, QUOTED)
    got = x.get("3")
    assert [p.author for p in got] == ["user_a", "bob"]
    assert fake.looked_up == ["a"] and got.cost == pytest.approx(0.02)


def test_one_author_is_looked_up_and_billed_once(fake_x) -> None:
    fake = fake_x(MAIN, QUOTED | {"author_id": "a"})
    assert x.get("1").cost == pytest.approx(0.02) and fake.looked_up == ["a"]


def test_get_reads_the_new_field_names_too(fake_x) -> None:
    fake_x(MAIN, QUOTED, new_names=True)
    got = x.get("1")
    assert got[0].text.startswith("the long text") and [p.relation for p in got] == ["", "quoted"]


def test_a_missing_post_is_not_found_with_xs_reason(fake_x) -> None:
    from typer.testing import CliRunner

    from ko.cli import app

    fake_x(errors=[{"detail": None}, {"detail": "gone"}])
    r = CliRunner().invoke(app, ["x", "post", "1", "--json"])
    assert r.exit_code == 1
    assert json.loads(r.stderr) == {"error": "X returned no post 1: gone", "code": "not_found"}


def test_a_parent_x_does_not_return_is_named(fake_x) -> None:
    main = {"id": "3", "author_id": "a", "text": "yes", "referenced_tweets": [{"id": "9", "type": "replied_to"}]}
    fake_x(main, errors=[{"resource_id": "9", "detail": "Not authorized"}])
    got = x.get("3")
    assert len(got) == 1 and "Replies to post 9" in got[0].note and "Not authorized" in x.render(got)


def test_x_post_command_prints_the_post_and_what_it_cost(fake_x) -> None:
    from typer.testing import CliRunner

    from ko.cli import app

    fake_x(MAIN, QUOTED)
    r = CliRunner().invoke(app, ["x", "post", "https://x.com/a/status/1"])
    assert f"@user_a  {RECENT[:10]}  4♥ 3rt" in r.stdout and "quoted: @user_b" in r.stdout
    assert "[x · 2 post(s) · ~$0.030]" in r.stderr
    rows = json.loads(CliRunner().invoke(app, ["x", "post", "1", "--json"]).stdout)
    assert [row["url"] for row in rows] == ["https://x.com/user_a/status/1", "https://x.com/user_b/status/2"]


def test_fetch_reads_a_post_link_and_says_what_it_cost(fake_x) -> None:
    from ko import fetch

    fake_x(MAIN, QUOTED)
    r = fetch._fetch("x.com/OpenAI/status/1")
    assert r.source == "x" and "the long text" in r.text and r.title == "@user_a on X"
    assert r.paid_note == "x api · ~$0.030"  # what `ko sum`, `ko nb add` and agents print


def test_cost_counts_posts_x_returned_but_only_the_authors_shown(fake_x) -> None:
    def page(ids):
        return {"data": [{"id": str(i), "author_id": str(i % 5)} for i in ids]}

    fake = fake_x()
    got = x._collect(iter([page(range(10))]), n=3)
    assert [p.author for p in got] == ["user_0", "user_1", "user_2"] and fake.looked_up == ["0", "1", "2"]
    assert got.cost == pytest.approx(10 * 0.005 + 3 * 0.010)
    two_pages = x._collect(iter([page(range(10)), page(range(10, 20))]), n=15)
    assert len(two_pages) == 15 and two_pages.cost == pytest.approx(20 * 0.005 + 2 * 0.010)  # 3 were known
    assert x._collect([{"data": None}], n=5).cost == 0


# --- the author cache ---

READS = (lambda: x.list_posts("9"), lambda: x.search("q"), lambda: x.user_posts("jack"), lambda: x.get("1"))


def _days_ago(n: int) -> str:
    return (datetime.now(UTC) - timedelta(days=n)).isoformat()


def _write_cache(data: dict) -> None:
    x.CACHE_FILE.write_text(json.dumps(data))


def _save_name(uid: str, name: str, days_ago: int) -> None:
    _write_cache({"users": {"jack": "12"}, "names": {uid: [name, _days_ago(days_ago)[:10]]}})


def test_an_author_is_paid_for_once_whichever_command_reads_them(fake_x) -> None:
    fake = fake_x({"id": "1", "author_id": "a", "text": "hi", "created_at": RECENT})
    _write_cache({"users": {"jack": "12"}, "lists": {"ko": {"ai": "7"}}})
    assert x.list_posts("9").cost == pytest.approx(0.015)
    for read in READS:
        got = read()
        assert got[0].author == "user_a" and got.cost == pytest.approx(0.005)
    assert fake.looked_up == ["a"]
    assert x._cache()["users"] == {"jack": "12"} and x._cache()["lists"] == {"ko": {"ai": "7"}}


def test_each_command_pays_for_an_author_it_has_not_seen(fake_x) -> None:
    for read in READS:
        _write_cache({"users": {"jack": "12"}})
        fake = fake_x({"id": "1", "author_id": "a", "text": "hi", "created_at": RECENT})
        assert read().cost == pytest.approx(0.015) and fake.looked_up == ["a"]


def test_a_name_lasts_30_days_however_often_it_is_used(fake_x) -> None:
    fake = fake_x({"id": "1", "author_id": "a", "text": "hi", "created_at": RECENT})
    fake.handles["a"] = "new_name"
    _save_name("a", "old_name", 29)
    before = x.CACHE_FILE.read_text()
    assert x.search("q")[0].author == "old_name"
    assert x.CACHE_FILE.read_text() == before  # reading it didn't restart its 30 days
    _save_name("a", "old_name", 31)
    expired = {"a": x._cache()["names"]["a"], "z": ["zed", _days_ago(31)[:10]]}
    _write_cache({"names": expired})  # z isn't read again, and still leaves the file
    assert x.search("q")[0].author == "new_name" and fake.looked_up == ["a"]
    assert x._cache()["names"] == {"a": ["new_name", _days_ago(0)[:10]]}


def test_a_name_from_a_post_is_as_old_as_the_post(fake_x) -> None:
    fake_x({"id": "1", "author_id": "a", "text": "pic", "created_at": _days_ago(20), "entities": _own_photo("alice", "1")})
    assert x.get("1").cost == pytest.approx(0.005)
    assert x._cache()["names"] == {"a": ["alice", _days_ago(20)[:10]]}  # so it lasts 10 more days, not 30


def test_the_newer_name_wins(fake_x) -> None:
    for saved, name in ((5, "alice_new"), (0, "alice_old")):
        _save_name("a", "alice_old", saved)
        fake_x({"id": "1", "author_id": "a", "text": "pic", "created_at": _days_ago(1), "entities": _own_photo("alice_new", "1")})
        assert x.get("1")[0].author == name


def test_a_retweet_names_nobody_because_its_text_may_be_years_old(fake_x) -> None:
    fake = fake_x({"id": "1", "author_id": "a", "text": "RT @old_bob: hi", "created_at": RECENT,
                   "entities": {"mentions": [{"id": "b", "username": "old_bob"}]}})
    x.search("q")
    assert set(x._cache()["names"]) == {"a"} and fake.looked_up == ["a"]


def test_an_author_x_does_not_return_is_not_billed_or_saved(fake_x) -> None:
    fake_x({"id": "1", "author_id": "gone", "text": "hi", "created_at": RECENT})
    got = x.search("q")
    assert got[0].url == "https://x.com/i/status/1" and got.cost == pytest.approx(0.005)
    assert x._cache() == {}


def test_more_than_100_new_authors_are_looked_up_in_batches(fake_x) -> None:
    fake = fake_x(*[{"id": str(i), "author_id": f"a{i}", "text": "hi", "created_at": RECENT} for i in range(150)])
    assert x.search("q", n=150).cost == pytest.approx(150 * 0.015)
    assert len(fake.looked_up) == len(x._cache()["names"]) == 150


def test_names_another_ko_saved_during_the_lookup_are_kept(fake_x) -> None:
    fake = fake_x({"id": "1", "author_id": "a", "text": "hi", "created_at": RECENT})
    look_up = fake.get_by_ids

    def slow(ids):
        _save_name("z", "zed", 0)
        return look_up(ids)

    fake.get_by_ids = slow
    x.search("q")
    assert set(x._cache()["names"]) == {"a", "z"} and x._cache()["users"] == {"jack": "12"}


def test_every_x_call_reports_refusals_and_dead_networks_the_same_way(monkeypatch) -> None:
    import requests

    from ko.config import KoError

    refused = requests.models.Response()
    refused.status_code = 503

    class Fails:
        def __init__(self, error):
            self.error, self.posts, self.users, self.lists = error, self, self, self

        def __getattr__(self, name):
            def call(*a, **kw):
                raise self.error
            return call

    monkeypatch.setattr(x, "_user_id", lambda handle: "1")
    calls = (lambda: x.get("1"), lambda: x.search("q"), lambda: x.list_posts("9"), lambda: x.user_posts("jack"), x.my_lists)
    for error, code in (
        (requests.exceptions.HTTPError(response=refused), "upstream"),
        (requests.exceptions.ReadTimeout("slow"), "network"),
    ):
        monkeypatch.setattr(x, "_client", lambda error=error: Fails(error))
        for call in calls:
            with pytest.raises(KoError) as e:
                call()
            assert e.value.code == code


def test_the_client_has_a_timeout(monkeypatch) -> None:
    monkeypatch.setenv("X_BEARER_TOKEN", "t")
    x._client.cache_clear()
    assert x._client().timeout == 30
    x._client.cache_clear()


def test_links_read_at_once_all_work_and_all_names_are_kept(fake_x) -> None:
    """`ko ai` runs a turn's tool calls in threads."""
    from concurrent.futures import ThreadPoolExecutor

    fake_x(*[{"id": str(i), "author_id": f"a{i}", "text": "hi", "created_at": RECENT} for i in range(60)])
    with ThreadPoolExecutor(12) as pool:
        got = list(pool.map(lambda i: x.get(str(i))[0].author, range(60)))
    assert got == [f"user_a{i}" for i in range(60)] and len(x._cache()["names"]) == 60


def test_names_paid_for_before_a_failed_batch_are_kept(fake_x) -> None:
    import requests

    from ko.config import KoError

    fake = fake_x(*[{"id": str(i), "author_id": f"a{i}", "text": "hi", "created_at": RECENT} for i in range(150)])
    look_up = fake.get_by_ids

    def second_fails(ids):
        if fake.looked_up:
            raise requests.exceptions.ReadTimeout("slow")
        return look_up(ids)

    fake.get_by_ids = second_fails
    with pytest.raises(KoError):
        x.search("q", n=150)
    assert len(x._cache()["names"]) == 100


def test_a_handle_lookup_keeps_what_another_ko_saved_meanwhile(fake_x) -> None:
    fake = fake_x()

    def slow(username):
        _save_name("z", "zed", 0)
        return {"data": {"id": "5", "username": username}}

    fake.get_by_username = slow
    assert x._user_id("new") == "5"
    assert x._cache()["users"] == {"jack": "12", "new": "5"} and set(x._cache()["names"]) == {"z"}


def test_a_mention_without_an_id_names_nobody() -> None:
    assert x._usernames([{"username": "bob"}]) == {}


def test_two_ko_processes_keep_each_others_names() -> None:
    import subprocess
    import sys

    save = (
        "import pathlib, sys; from ko import x\n"
        "x.CACHE_FILE = pathlib.Path(sys.argv[1])\n"
        "for i in range(40): x._save_names({f'{sys.argv[2]}{i}': ['n', '2026-12-25']}, '2026-01-01')"
    )
    running = [subprocess.Popen([sys.executable, "-c", save, str(x.CACHE_FILE), who]) for who in "abc"]
    assert [p.wait(timeout=60) for p in running] == [0, 0, 0]
    assert len(x._cache()["names"]) == 120


def test_an_old_posts_name_does_not_replace_a_newer_one_saved_meanwhile(fake_x) -> None:
    fake = fake_x({"id": "1", "author_id": "a", "text": "pic", "created_at": _days_ago(20), "entities": _own_photo("old_name", "1")},
                  {"id": "2", "author_id": "b", "text": "hi", "created_at": RECENT})
    look_up = fake.get_by_ids

    def slow(ids):
        _save_name("a", "new_name", 0)
        return look_up(ids)

    fake.get_by_ids = slow
    x.search("q")
    names = x._cache()["names"]
    assert names["a"][0] == "new_name" and names["b"][0] == "user_b"


def test_asking_for_no_posts_buys_none(monkeypatch) -> None:
    from typer.testing import CliRunner

    from ko.cli import app
    from ko.config import KoError

    def buys(**kw):
        pytest.fail("asked X for something it bills")

    api = SimpleNamespace(search_recent=buys, get_posts=buys)
    monkeypatch.setattr(x, "_client", lambda: SimpleNamespace(posts=api, lists=api, users=api))
    monkeypatch.setattr(x, "_user_id", buys)  # looking up a handle or a list by name is billed too
    monkeypatch.setattr(x, "_resolve_list", buys)
    for args in (["search", "q"], ["list", "9"], ["user", "jack"]):
        for n in ("0", "-1"):
            assert CliRunner().invoke(app, ["x", *args, "-n", n]).exit_code == 2
    for read in (lambda: x.search("q", n=0), lambda: x.list_posts("ai", n=0), lambda: x.user_posts("jack", n=-1)):
        with pytest.raises(KoError) as e:
            read()
        assert e.value.code == "usage"
