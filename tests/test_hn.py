"""Offline tests for ko.hn — pure logic only, no Algolia calls."""

from datetime import UTC, datetime

import pytest

from ko import hn


def test_strip_html():
    raw = '<p>First &amp; foremost.</p><p>See <a href="https://x.io/full" rel="nofollow">https://x.io/fu...</a> &gt; here</p>'
    assert hn._strip_html(raw) == "First & foremost.\n\nSee https://x.io/full > here"


def test_walk_depth_first_with_cap():
    tree = [
        {
            "author": "a",
            "text": "top",
            "children": [
                {"author": "b", "text": "reply", "children": []},
                {"author": None, "text": None, "children": []},  # deleted — skipped
            ],
        },
        {"author": "c", "text": "second top", "children": []},
    ]
    out: list[hn.Comment] = []
    hn._walk(tree, 0, out, limit=0)
    assert [(c.author, c.depth) for c in out] == [("a", 0), ("b", 1), ("c", 0)]

    capped: list[hn.Comment] = []
    hn._walk(tree, 0, capped, limit=2)
    assert len(capped) == 2


def test_count_comments_is_full_total():
    tree = [
        {
            "text": "top",
            "children": [
                {"text": "reply", "children": [{"text": "deep", "children": []}]},
                {"text": None, "children": []},  # deleted — not counted
            ],
        },
        {"text": "sibling", "children": []},
    ]
    # every text-bearing node anywhere in the tree, independent of any display cap
    assert hn._count_comments(tree) == 4


def _hit(id_: str, points: int, title_match: bool = True) -> dict:
    level = "full" if title_match else "none"
    return {
        "objectID": id_,
        "title": id_,
        "points": points,
        "created_at_i": 1750000000,
        "_highlightResult": {"title": {"matchLevel": level}},
    }


def test_search_comma_joins_numeric_filters(monkeypatch):
    """Regression: repeated numericFilters params make Algolia keep only the first filter
    (min_comments silently ignored). Algolia documents a comma-joined string."""
    calls = []
    monkeypatch.setattr(hn, "_get", lambda path, params: calls.append(params) or {"hits": []})
    hn.search("rust", n=0, years=1, min_comments=30)
    nf = calls[0]["numericFilters"]
    assert isinstance(nf, str)
    assert nf.startswith("created_at_i>") and nf.endswith(",num_comments>=30,points>=20")


def test_search_ranks_by_points_and_backfills_under_floor(monkeypatch):
    """Algolia ranks word proximity above points; we re-rank by points. Title matches over the
    floor come first; when they're fewer than n, the rest fill in — title matches before
    body-only matches, whatever their points (niche topics)."""
    calls = []

    def fake_get(path, params):
        calls.append(params)
        first = "points>=" in params.get("numericFilters", "")
        assert first == (params.get("restrictSearchableAttributes") == "title")
        if first:
            return {"hits": [_hit("a", 30), _hit("b", 900)]}
        return {"hits": [_hit("b", 900), _hit("body", 50, title_match=False), _hit("c", 5)]}

    monkeypatch.setattr(hn, "_get", fake_get)
    assert [s.id for s in hn.search("x", n=4)] == ["b", "a", "c", "body"]
    assert len(calls) == 2
    calls.clear()
    assert [s.id for s in hn.search("x", n=2)] == ["b", "a"]
    assert len(calls) == 1  # floor already filled n — no second call


def test_search_url_is_all_time_lookup(monkeypatch):
    calls = []
    monkeypatch.setattr(hn, "_get", lambda path, params: calls.append(params) or {"hits": []})
    hn.search("https://www.typeof.net/Iosevka/", years=1)
    assert len(calls) == 1 and "numericFilters" not in calls[0]
    # scheme and www stripped: Algolia matches them as words, so https:// misses http:// posts
    assert calls[0]["query"] == "typeof.net/Iosevka"
    assert calls[0]["restrictSearchableAttributes"] == "url"


def test_search_url_keeps_only_that_url_and_below(monkeypatch):
    """Algolia matches url words, so a bare domain also hits other domains containing them."""
    urls = ["http://www.example.com/", "https://example.com/a", "https://systemd-by-example.com/",
            "https://example.community/x", None]
    hits = [{**_hit(str(i), i), "url": u} for i, u in enumerate(urls)]
    monkeypatch.setattr(hn, "_get", lambda path, params: {"hits": hits})
    assert sorted(s.id for s in hn.search("https://example.com")) == ["0", "1"]


def test_firebase_null_item_is_clean_not_found(monkeypatch):
    monkeypatch.setattr(hn, "_get", lambda path, params=None, base=hn.ALGOLIA: None)
    with pytest.raises(LookupError, match=r"HN item 42 not found"):
        hn._firebase_story("42")


def test_front_page_keeps_hn_rank(monkeypatch):
    """Order comes from Firebase topstories; Algolia supplies the data; untagged stories
    (Algolia lag) are fetched from Firebase."""

    def fake_get(path, params=None, base=hn.ALGOLIA):
        if path == "topstories.json":
            return [3, 1, 2, 9]
        if path == "item/2.json":
            return {"id": 2, "title": "new", "score": 7, "descendants": 1, "time": 1750000000}
        assert params["tags"] == "front_page"
        return {"hits": [_hit("1", 500), _hit("3", 40)]}

    monkeypatch.setattr(hn, "_get", fake_get)
    stories = hn.front_page(n=3)
    assert [s.id for s in stories] == ["3", "1", "2"]
    assert stories[2].points == 7


def test_story_from_hit():
    s = hn._story(
        {
            "objectID": "123",
            "title": "T",
            "url": None,
            "points": 5,
            "num_comments": None,
            "created_at_i": 1750000000,
        }
    )
    assert s.url is None
    assert s.num_comments == 0
    assert s.hn_url.endswith("id=123")
    assert s.created_at == datetime.fromtimestamp(1750000000, tz=UTC)


def test_get_404_raises_clean_not_found(monkeypatch):
    """_get on items/<id> with a 404 should raise LookupError, not leak httpx internals."""
    import httpx2 as httpx

    def fake_get(url, params, timeout):
        resp = httpx.Response(404, request=httpx.Request("GET", url))
        return resp

    monkeypatch.setattr(httpx, "get", fake_get)
    with pytest.raises(LookupError, match=r"HN item 9999999 not found"):
        hn._get("items/9999999")


def test_get_non_404_raises_generic_error(monkeypatch):
    """_get on a non-404 HTTP error should raise a clean 'HN API error <status>' RuntimeError."""
    import httpx2 as httpx

    def fake_get(url, params, timeout):
        resp = httpx.Response(503, request=httpx.Request("GET", url))
        return resp

    monkeypatch.setattr(httpx, "get", fake_get)
    with pytest.raises(RuntimeError, match=r"HN API error 503"):
        hn._get("search")


def test_search_by_date_keeps_algolia_order(monkeypatch):
    """Newest first, no points floor; title matches still lead the body-only fill."""

    def fake_get(path, params):
        assert path == "search_by_date" and "numericFilters" in params
        assert "points>=" not in params["numericFilters"]
        if params.get("restrictSearchableAttributes") == "title":
            return {"hits": [_hit("new", 1), _hit("old", 900)]}
        return {"hits": [_hit("newer-body", 3, title_match=False), _hit("new", 1)]}

    monkeypatch.setattr(hn, "_get", fake_get)
    assert [s.id for s in hn.search("x", by_date=True, n=3)] == ["new", "old", "newer-body"]


def test_ranked_follows_firebase_kids_not_algolia_order():
    children = [{"id": 1}, {"id": 2}, {"id": 3}, {"id": 4}]
    assert [c["id"] for c in hn._ranked(children, [3, 1])] == [3, 1, 2, 4]  # unranked keep their order, last


def test_tree_keeps_algolia_order_when_firebase_fails(monkeypatch):
    def fake_get(path, params=None, base=hn.ALGOLIA):
        if base == hn.FIREBASE:
            raise RuntimeError("HN API error 503")
        return {"id": 1, "children": [{"id": 5}, {"id": 4}]}

    monkeypatch.setattr(hn, "_get", fake_get)
    assert [c["id"] for c in hn._tree("1")["children"]] == [5, 4]


def test_item_takes_a_pasted_url(monkeypatch):
    asked = []

    def fake_tree(item_id):
        asked.append(item_id)
        return {"id": 50195959, "title": "T", "points": 1, "created_at_i": 0, "children": []}

    monkeypatch.setattr(hn, "_tree", fake_tree)
    hn.item("https://news.ycombinator.com/item?id=50195959")
    assert asked == ["50195959"]


_FB = {
    "1": {"id": 1, "kids": [10, 11, 12]},
    "10": {"id": 10, "deleted": True},  # HN's top slot, deleted: skipped
    "11": {"id": 11, "by": "dead1", "text": "flagged", "dead": True},  # Firebase keeps dead text
    "12": {"id": 12, "by": "ann", "text": "top <i>one</i>", "kids": [20, 21]},
    "20": {"id": 20, "by": "bob", "text": "reply"},
}


def _fb_get(path, params=None, base=hn.ALGOLIA):
    assert base == hn.FIREBASE, "no Algolia call when Firebase answers"
    return _FB.get(path.removeprefix("item/").removesuffix(".json"))


def test_top_comment_walks_firebase_in_rank_order(monkeypatch):
    monkeypatch.setattr(hn, "_get", _fb_get)
    top, reply = hn.top_comment("1")
    assert (top.author, top.text, top.depth, top.url) == ("ann", "top one", 0, "https://news.ycombinator.com/item?id=12")
    assert (reply.author, reply.text, reply.depth, reply.id) == ("bob", "reply", 1, "20")


def test_top_comment_none_when_no_live_comment(monkeypatch):
    monkeypatch.setattr(hn, "_get", _fb_get)
    assert hn.top_comment("10") == (None, None)  # no kids
    monkeypatch.setitem(_FB, "2", {"id": 2, "kids": [10, 11]})
    assert hn.top_comment("2") == (None, None)  # only deleted and dead ones


def test_top_comment_falls_back_to_algolia_when_firebase_fails(monkeypatch, capsys):
    tree = {"id": 1, "children": [{"id": 5}, {"id": 4, "author": "old", "text": "first",
                                               "children": [{"id": 6, "author": "r", "text": "re"}]}]}

    def fake_get(path, params=None, base=hn.ALGOLIA):
        if base == hn.FIREBASE:
            raise RuntimeError("HN API error 503")
        return tree

    monkeypatch.setattr(hn, "_get", fake_get)
    top, reply = hn.top_comment("1")
    assert (top.author, reply.author) == ("old", "r")
    assert "comments are oldest first" in capsys.readouterr().err


def test_top_comment_falls_back_when_firebase_fails_partway(monkeypatch, capsys):
    """The story call works, a later one returns junk (a proxy's HTML page): Algolia's answer, not a crash."""
    tree = {"id": 1, "children": [{"id": 4, "author": "old", "text": "first", "children": []}]}

    def fake_get(path, params=None, base=hn.ALGOLIA):
        if base == hn.FIREBASE:
            if path == "item/1.json":
                return {"id": 1, "kids": [4]}
            raise ValueError("Expecting value: line 1 column 1")
        return tree

    monkeypatch.setattr(hn, "_get", fake_get)
    top, reply = hn.top_comment("1")
    assert top.author == "old" and reply is None
    assert "comments are oldest first" in capsys.readouterr().err


def test_walk_respects_max_depth():
    tree = [
        {
            "author": "a",
            "text": "top",
            "children": [
                {
                    "author": "b",
                    "text": "reply",
                    "children": [{"author": "deep", "text": "nested", "children": []}],
                }
            ],
        },
        {"author": "c", "text": "second top", "children": []},
    ]
    top_only: list[hn.Comment] = []
    hn._walk(tree, 0, top_only, limit=0, max_depth=0)
    assert [(c.author, c.depth) for c in top_only] == [("a", 0), ("c", 0)]

    shallow: list[hn.Comment] = []
    hn._walk(tree, 0, shallow, limit=0, max_depth=1)
    assert [(c.author, c.depth) for c in shallow] == [("a", 0), ("b", 1), ("c", 0)]


def test_item_keeps_author_and_self_post_text_and_cli_renders_op(monkeypatch):
    import json

    from typer.testing import CliRunner

    from ko.cli import app

    tree = {
        "id": 99,
        "title": "Ask HN: Best local LLM?",
        "author": "alice",
        "text": "<p>Running on 64GB Mac.</p>",
        "url": None,
        "points": 120,
        "created_at_i": 1750000000,
        "children": [
            {
                "id": 100,
                "author": "bob",
                "text": "Try Qwen.",
                "children": [
                    {
                        "id": 101,
                        "author": "alice",
                        "text": "Thanks!",
                        "children": [{"id": 102, "author": "carol", "text": "Deep", "children": []}],
                    }
                ],
            }
        ],
    }
    monkeypatch.setattr(hn, "_tree", lambda item_id: tree)

    runner = CliRunner()
    r = runner.invoke(app, ["hn", "item", "99", "--depth", "1"])
    assert r.exit_code == 0
    assert "by alice" in r.stdout
    assert "Running on 64GB Mac." in r.stdout
    assert "[alice (OP)]" in r.stdout
    assert "Deep" not in r.stdout
    assert "depth <= 1" in r.stderr

    r_json = runner.invoke(app, ["hn", "item", "99", "--depth", "0", "--json"])
    assert r_json.exit_code == 0
    payload = json.loads(r_json.stdout)
    assert payload["story"]["author"] == "alice"
    assert payload["story"]["text"] == "Running on 64GB Mac."
    assert payload["story"]["hn_url"].endswith("id=99")
    assert [c["author"] for c in payload["comments"]] == ["bob"]


def test_search_days_tag_and_comments(monkeypatch):
    import json

    from typer.testing import CliRunner

    from ko.cli import app

    calls = []
    monkeypatch.setattr(hn, "_get", lambda path, params: calls.append((path, params)) or {"hits": []})
    hn.search("ko", n=5, days=14, tag="show_hn")
    assert calls[0][1]["tags"] == "story,show_hn"
    assert "created_at_i>" in calls[0][1]["numericFilters"]

    with pytest.raises(ValueError, match="unknown tag"):
        hn.search("ko", tag="bogus")

    comment_hit = {
        "objectID": "777",
        "author": "dev",
        "comment_text": "<p>Works well in prod.</p>",
        "story_id": 555,
        "story_title": "Show HN: ko",
        "created_at_i": 1750000000,
    }
    monkeypatch.setattr(hn, "_get", lambda path, params: {"hits": [comment_hit]})
    hits = hn.search_comments("prod", n=5, days=7, by_date=True)
    assert len(hits) == 1
    assert hits[0].text == "Works well in prod."
    assert hits[0].hn_url.endswith("id=777") and hits[0].story_hn_url.endswith("id=555")

    runner = CliRunner()
    r = runner.invoke(app, ["hn", "search", "prod", "--comments", "--json"])
    assert r.exit_code == 0
    data = json.loads(r.stdout)
    assert data[0]["id"] == "777" and data[0]["story_id"] == "555"

    assert runner.invoke(app, ["hn", "search", "x", "--days", "7", "--years", "1"]).exit_code == 2
    assert runner.invoke(app, ["hn", "search", "x", "--show", "--ask"]).exit_code == 2
    assert runner.invoke(app, ["hn", "search", "x", "--comments", "--min-comments", "5"]).exit_code == 2
    assert runner.invoke(app, ["hn", "top", "--now", "-d", "7"]).exit_code == 2
    assert runner.invoke(app, ["hn", "item", "notanid"]).exit_code == 2

    # Unquoted multi-word search joins words cleanly
    calls.clear()
    monkeypatch.setattr(hn, "_get", lambda path, params: calls.append((path, params)) or {"hits": []})
    runner.invoke(app, ["hn", "search", "flash", "attention"])
    assert calls[0][1]["query"] == "flash attention"

    # URL lookup with --new preserves Algolia newest-first order instead of re-sorting by points
    hits = [
        {**_hit("newer", 5), "url": "https://example.com/a"},
        {**_hit("older", 500), "url": "https://example.com/a"},
    ]
    monkeypatch.setattr(hn, "_get", lambda path, params: {"hits": hits})
    assert [s.id for s in hn.search("https://example.com/a", by_date=True)] == ["newer", "older"]


def test_walk_stops_at_the_char_budget_whole_comments_only():
    tree = [
        {"id": 1, "author": "a", "text": "x" * 50, "children": [{"id": 2, "author": "b", "text": "y" * 40, "children": []}]},
        {"id": 3, "author": "c", "text": "z" * 5, "children": []},
    ]
    out: list[hn.Comment] = []
    hn._walk(tree, 0, out, limit=0, max_chars=60)
    assert [c.author for c in out] == ["a"]  # b would overrun; the walk ends there, c isn't squeezed in
    first: list[hn.Comment] = []
    hn._walk(tree, 0, first, limit=0, max_chars=10)
    assert [c.author for c in first] == ["a"]  # the first comment always goes in, never cut
    assert first[0].text == "x" * 50


def test_item_not_found_exits_1_under_json(monkeypatch):
    import json

    from typer.testing import CliRunner

    from ko.cli import app

    def gone(item_id):
        raise LookupError(f"HN item {item_id} not found")

    monkeypatch.setattr(hn, "_tree", gone)
    r = CliRunner().invoke(app, ["hn", "item", "999999999999", "--json", "-n", "40", "--depth", "1"])
    assert r.exit_code == 1
    assert r.stdout == "" and json.loads(r.stderr)["code"] == "not_found"  # AGENTS.md: errors on stderr
