"""Hacker News via the Algolia API (hn.algolia.com). No auth, no key.

Four primitives matching how I actually read HN:
- `top` — top stories by points in a day window (my hckrnews.com top-10/20 habit;
  top-by-points ≈ hckrnews's front-page filter, since stories can't score without front-paging)
- `front_page` — what's on the front page *right now*, in HN's rank order (Firebase's
  `topstories` is the only source of rank; Algolia's `front_page` tag has the data but no order)
- `search` — matches from the last year, ranked by points (Algolia ranks word proximity
  above points, so its own order surfaces 2-point stories over 2000-point ones)
- `item` — one story + its comment tree as readable text

Algolia beats RSS and Firebase here: points + comment counts + date filters + whole comment
trees in one JSON call (Firebase is one request per item, and has no search). The exception is
`top_comment`: one comment + one reply is three small Firebase calls, faster than a whole tree.
"""

from __future__ import annotations

import html
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

ALGOLIA = "https://hn.algolia.com/api/v1"
FIREBASE = "https://hacker-news.firebaseio.com/v0"
DEFAULT_TOP_N = 10
DEFAULT_SEARCH_N = 10
DEFAULT_YEARS = 1
SEARCH_POOL = 30  # relevance hits fetched, then re-ranked by points
SEARCH_MIN_POINTS = 20  # drops never-front-paged noise; retried without when it leaves < n
DEFAULT_MAX_COMMENTS = 50


@dataclass
class Story:
    id: str
    title: str
    url: str | None  # None for Ask HN / text posts
    points: int
    num_comments: int
    created_at: datetime
    author: str = ""
    text: str = ""  # self-post body (Ask HN / Show HN / Tell HN); plain text

    @property
    def hn_url(self) -> str:
        return f"https://news.ycombinator.com/item?id={self.id}"


@dataclass
class Comment:
    author: str
    text: str
    depth: int  # 0 = top-level
    id: str = ""
    url: str = ""  # the comment's own HN link


@dataclass
class CommentHit:
    id: str
    author: str
    text: str
    story_id: str
    story_title: str
    created_at: datetime

    @property
    def hn_url(self) -> str:
        return f"https://news.ycombinator.com/item?id={self.id}"

    @property
    def story_hn_url(self) -> str:
        return f"https://news.ycombinator.com/item?id={self.story_id}" if self.story_id else ""


def _get(path: str, params: dict | None = None, base: str = ALGOLIA) -> dict | list:
    import httpx2 as httpx

    resp = httpx.get(f"{base}/{path}", params=params, timeout=30)
    try:
        resp.raise_for_status()
    except httpx.HTTPStatusError as e:
        status = e.response.status_code
        # Extract a user-friendly id from the path for item lookups
        if status == 404 and path.startswith("items/"):
            item_id = path.split("/", 1)[1]
            raise LookupError(f"HN item {item_id} not found") from None
        raise RuntimeError(f"HN API error {status}") from None
    return resp.json()


def _story(hit: dict) -> Story:
    raw_text = hit.get("story_text") or ""
    return Story(
        id=str(hit["objectID"]),
        title=hit.get("title") or "",
        url=hit.get("url") or None,
        points=hit.get("points") or 0,
        num_comments=hit.get("num_comments") or 0,
        created_at=datetime.fromtimestamp(hit["created_at_i"], tz=UTC),
        author=hit.get("author") or "",
        text=_strip_html(raw_text) if raw_text else "",
    )


def top(n: int = DEFAULT_TOP_N, days: int = 1) -> list[Story]:
    """Top stories by points over the last `days` days. `top(10)` ≈ hckrnews top-10."""
    cutoff = int((datetime.now(UTC) - timedelta(days=days)).timestamp())
    data = _get(
        "search",  # no query + popularity ranking ≈ points; we re-sort to guarantee it
        {
            "tags": "story",
            "numericFilters": f"created_at_i>{cutoff}",
            "hitsPerPage": n,
        },
    )
    stories = [_story(h) for h in data["hits"]]
    return sorted(stories, key=lambda s: s.points, reverse=True)


def front_page(n: int = DEFAULT_TOP_N) -> list[Story]:
    """Stories on the HN front page *right now*, in HN's own rank order.

    Rank comes from Firebase `topstories`; story data from Algolia's `front_page` tag (one call
    instead of one per item). Stories Algolia hasn't tagged yet are fetched from Firebase.
    """
    with ThreadPoolExecutor() as pool:
        ranked = pool.submit(_get, "topstories.json", base=FIREBASE)
        tagged = pool.submit(_get, "search", {"tags": "front_page", "hitsPerPage": 100})
        ids = [str(i) for i in ranked.result()[:n]]
        by_id = {h["objectID"]: _story(h) for h in tagged.result()["hits"]}
        missing = [i for i in ids if i not in by_id]

        def _maybe_firebase(item_id: str) -> Story | None:
            try:
                return _firebase_story(item_id)
            except LookupError:
                return None

        for story in pool.map(_maybe_firebase, missing):
            if story is not None:
                by_id[story.id] = story
    return [by_id[i] for i in ids if i in by_id]


def _firebase_story(item_id: str) -> Story:
    d = _get(f"item/{item_id}.json", base=FIREBASE)
    if not d or "time" not in d:  # Firebase answers an unknown id with 200 + null, not a 404
        raise LookupError(f"HN item {item_id} not found")
    raw_text = d.get("text") or ""
    return Story(
        id=str(d["id"]),
        title=d.get("title") or "",
        url=d.get("url") or None,
        points=d.get("score") or 0,
        num_comments=d.get("descendants") or 0,
        created_at=datetime.fromtimestamp(d["time"], tz=UTC),
        author=d.get("by") or "",
        text=_strip_html(raw_text) if raw_text else "",
    )


_URL_PREFIX_RE = re.compile(r"^https?://(www\.)?")
_SEARCH_TAGS = frozenset({"show_hn", "ask_hn"})


def _bare_url(url: str) -> str:
    return _URL_PREFIX_RE.sub("", url).rstrip("/")


def _is_url(query: str) -> bool:
    return query.startswith(("http://", "https://"))


def _under(url: str, prefix: str) -> bool:
    return url == prefix or url.startswith((prefix + "/", prefix + "?", prefix + "#"))


def _cutoff_filter(years: int, days: int | None) -> str | None:
    if days is not None:
        cutoff = datetime.now(UTC) - timedelta(days=days)
        return f"created_at_i>{int(cutoff.timestamp())}"
    if years:
        cutoff = datetime.now(UTC) - timedelta(days=365 * years)
        return f"created_at_i>{int(cutoff.timestamp())}"
    return None


def search(
    query: str,
    n: int = DEFAULT_SEARCH_N,
    years: int = DEFAULT_YEARS,
    by_date: bool = False,
    min_comments: int = 0,
    days: int | None = None,
    tag: str | None = None,
) -> list[Story]:
    """Search HN stories from the last `years` years (`days` overrides `years`; years=0 = all time).

    Title matches with >= SEARCH_MIN_POINTS come first; if they're fewer than n, the rest fill in
    after them (title matches at any points, then body/url matches). `by_date` = newest first
    within the same tiers, no points floor. `tag` restricts to `show_hn` or `ask_hn`. A URL query
    is a lookup ("was this on HN?"): all time, every submission of it.
    """
    if tag is not None and tag not in _SEARCH_TAGS:
        raise ValueError(f"unknown tag {tag!r} (want one of: {', '.join(sorted(_SEARCH_TAGS))})")
    is_url = _is_url(query)
    if is_url:  # Algolia matches scheme and www as words: https:// would miss the http:// posts
        query = _bare_url(query)
    filters = []
    if not is_url and (time_filter := _cutoff_filter(years, days)):
        filters.append(time_filter)
    if min_comments:
        filters.append(f"num_comments>={min_comments}")
    tags = f"story,{tag}" if tag else "story"

    def fetch(min_points: int = 0, field: str | None = None) -> list[dict]:
        f = filters + ([f"points>={min_points}"] if min_points else [])
        params = {
            "query": query,
            "tags": tags,
            "hitsPerPage": max(n, SEARCH_POOL),
            # typos let "trust"/"robust" match "rust" — harmless in Algolia's order (typos rank
            # last), but our points/date re-ranking lifts them to the top
            "typoTolerance": "false",
        }
        if f:
            # comma-joined, as Algolia documents it: repeated params silently drop all but the first
            params["numericFilters"] = ",".join(f)
        if field:
            params["restrictSearchableAttributes"] = field
        return _get("search_by_date" if by_date else "search", params)["hits"]

    def rank(hits: list[dict]) -> list[dict]:
        # title matches before body/url matches; then points (or Algolia's newest-first order)
        def key(h: dict) -> tuple[bool, int]:
            title_hit = h.get("_highlightResult", {}).get("title", {}).get("matchLevel") == "full"
            return title_hit, 0 if by_date else h.get("points") or 0

        return sorted(hits, key=key, reverse=True)  # stable: by_date order survives ties

    if is_url:
        # Algolia matches url *words*: "example.com" also hits systemd-by-example.com — keep only
        # this URL and pages under it
        hits = [h for h in fetch(field="url") if _under(_bare_url(h.get("url") or ""), query)]
        if not by_date:
            hits = sorted(hits, key=lambda h: h.get("points") or 0, reverse=True)
    else:
        hits = rank(fetch(0 if by_date else SEARCH_MIN_POINTS, field="title"))
        if len(hits) < n:  # niche topic: its best stories sit under the floor or only in bodies
            seen = {h["objectID"] for h in hits}
            hits += rank([h for h in fetch() if h["objectID"] not in seen])
    return [_story(h) for h in hits[:n]]


def search_comments(
    query: str,
    n: int = DEFAULT_SEARCH_N,
    years: int = DEFAULT_YEARS,
    by_date: bool = False,
    days: int | None = None,
) -> list[CommentHit]:
    """Search HN comments (Algolia `tags=comment`), relevance or newest-first (`by_date`)."""
    params: dict = {
        "query": query,
        "tags": "comment",
        "hitsPerPage": n,
        "typoTolerance": "false",
    }
    if time_filter := _cutoff_filter(years, days):
        params["numericFilters"] = time_filter
    hits = _get("search_by_date" if by_date else "search", params)["hits"]
    out: list[CommentHit] = []
    for h in hits:
        raw = h.get("comment_text") or ""
        if not raw:
            continue
        out.append(
            CommentHit(
                id=str(h["objectID"]),
                author=h.get("author") or "[deleted]",
                text=_strip_html(raw),
                story_id=str(h["story_id"]) if h.get("story_id") is not None else "",
                story_title=h.get("story_title") or "",
                created_at=datetime.fromtimestamp(h["created_at_i"], tz=UTC),
            )
        )
    return out[:n]


_TAG_RE = re.compile(r"<[^>]+>")
_LINK_RE = re.compile(r'<a href="([^"]+)"[^>]*>.*?</a>', re.DOTALL)


def _strip_html(text: str) -> str:
    """Algolia comment text is HTML — flatten to plain text, keep paragraph breaks.

    Links become their full href (HN truncates anchor text with an ellipsis).
    """
    text = text.replace("<p>", "\n\n").replace("</p>", "")
    text = _LINK_RE.sub(r"\1", text)
    return html.unescape(_TAG_RE.sub("", text)).strip()


def _count_comments(children: list[dict]) -> int:
    """Total text-bearing comments in the full tree — the truth, independent of any display cap."""
    return sum(
        (1 if c.get("text") else 0) + _count_comments(c.get("children") or [])
        for c in children
    )


def _iter(children: list[dict], depth: int, max_depth: int | None = None):
    """Text-bearing comments depth-first, in the order given (deleted/flagged come back text-less)."""
    if max_depth is not None and depth > max_depth:
        return
    for child in children:
        if child.get("text"):
            yield _comment(child, depth)
        if max_depth is None or depth < max_depth:
            yield from _iter(child.get("children") or [], depth + 1, max_depth)


def _walk(
    children: list[dict],
    depth: int,
    out: list[Comment],
    limit: int,
    max_depth: int | None = None,
    max_chars: int = 0,
) -> None:
    """Append comments in order until `limit` comments or `max_chars` of comment text (0 = no
    cap). A comment that would overrun the budget ends the walk, whole: text is never cut, and
    the first comment always goes in."""
    used = sum(len(c.text) for c in out)
    for c in _iter(children, depth, max_depth):
        if (limit and len(out) >= limit) or (max_chars and out and used + len(c.text) > max_chars):
            return
        out.append(c)
        used += len(c.text)


def _ranked(children: list[dict], kids: list[int]) -> list[dict]:
    """Algolia returns replies oldest first; HN's own ranking is Firebase's `kids` order."""
    rank = {k: i for i, k in enumerate(kids)}
    return sorted(children, key=lambda c: rank.get(c.get("id"), len(rank)))


def _tree(item_id: str) -> dict:
    """Algolia's whole comment tree for an item, top level re-ordered to HN's ranking."""
    with ThreadPoolExecutor() as pool:
        tree = pool.submit(_get, f"items/{item_id}")
        kids = pool.submit(_kids, item_id)
        data = tree.result()
        data["children"] = _ranked(data.get("children") or [], kids.result())
    return data


def _kids(item_id) -> list[int]:
    """HN's ranked reply ids from Firebase. Ranking is a nicety: if Firebase is down, [] keeps
    Algolia's (oldest-first) order rather than failing the command, with a note on stderr."""
    import httpx2 as httpx

    try:
        return (_get(f"item/{item_id}.json", base=FIREBASE) or {}).get("kids") or []
    except (RuntimeError, httpx.HTTPError, ValueError, KeyError) as e:
        print(f"note: HN ranking unavailable ({e}); comments are oldest first", file=sys.stderr)
        return []


def _comment(d: dict, depth: int) -> Comment:
    cid = str(d.get("id", ""))
    return Comment(
        d.get("author") or "[deleted]", _strip_html(d["text"]), depth, cid, f"https://news.ycombinator.com/item?id={cid}"
    )


def _first_live(kids: list[int]) -> dict | None:
    """The first Firebase reply in `kids` (HN's rank order) that still has text, in Algolia's
    field names so `_comment` reads it. Dead and deleted comments are skipped."""
    for k in kids:
        d = _get(f"item/{k}.json", base=FIREBASE) or {}
        if d.get("text") and not d.get("dead") and not d.get("deleted"):
            return {"id": d["id"], "author": d.get("by"), "text": d["text"], "kids": d.get("kids") or []}
    return None


def top_comment(story_id: str) -> tuple[Comment | None, Comment | None]:
    """HN's top-ranked comment on a story, and the top-ranked reply to it (either may be None).
    Walks Firebase story → first live kid → its first live kid: a few small calls (one more per
    dead or deleted comment skipped) instead of Algolia's whole tree.
    If Firebase fails, Algolia's tree in oldest-first order, with a note on stderr."""
    import httpx2 as httpx

    try:
        story = _get(f"item/{story_id}.json", base=FIREBASE) or {}
        top = _first_live(story.get("kids") or [])
        reply = _first_live(top["kids"]) if top else None
    except (RuntimeError, httpx.HTTPError, ValueError, KeyError) as e:  # ValueError: a non-JSON body
        print(f"note: HN ranking unavailable ({e}); comments are oldest first", file=sys.stderr)
        top = next((c for c in _get(f"items/{story_id}").get("children") or [] if c.get("text")), None)
        reply = next((c for c in top.get("children") or [] if c.get("text")), None) if top else None
    if top is None:
        return None, None
    return _comment(top, 0), _comment(reply, 1) if reply else None


def parse_item_id(ref: str) -> str:
    """Extract and validate a numeric HN item id from an id or HN URL."""
    s = ref.strip()
    if m := re.search(r"[?&]id=(\d+)", s):
        return m[1]
    if s.isdigit():
        return s
    raise ValueError(f"not an HN item id or URL: {ref!r} (want digits or news.ycombinator.com/item?id=...)")


def item(
    item_id: str,
    max_comments: int = DEFAULT_MAX_COMMENTS,
    max_depth: int | None = None,
    max_chars: int = 0,
) -> tuple[Story, list[Comment]]:
    """One story + its comments, depth-first. Top-level comments in HN's ranked order (from
    Firebase); replies under them oldest first (ranking those costs a call per comment).

    `max_comments=0` = no cap. `max_depth=0` = top-level comments only, `1` = + direct replies,
    `None` = unlimited. `max_chars` stops before the comment that would take the comment text
    past that many characters (0 = no cap; whole comments only). Comment and self-post text are plain (HTML stripped). `item_id` may be a
    pasted item URL (news.ycombinator.com/item?id=123).
    """
    item_id = parse_item_id(item_id)
    data = _tree(item_id)
    raw_text = data.get("text") or ""
    story = Story(
        id=str(data["id"]),
        title=data.get("title") or "",
        url=data.get("url") or None,
        points=data.get("points") or 0,
        num_comments=0,  # set below to the full-tree total (not the capped count)
        created_at=datetime.fromtimestamp(data["created_at_i"], tz=UTC),
        author=data.get("author") or "",
        text=_strip_html(raw_text) if raw_text else "",
    )
    children = data.get("children") or []
    comments: list[Comment] = []
    _walk(children, 0, comments, max_comments, max_depth=max_depth, max_chars=max_chars)
    # true total, so a capped result is detectable (len(comments) < num_comments)
    story.num_comments = _count_comments(children)
    return story, comments
