"""X (Twitter) via the official XDK (X API v2). Needs X_BEARER_TOKEN.

Primitives: `get` — one post by its link or id, with what it quotes or replies to (also how
`ko fetch` reads a post link: the website only serves a JavaScript notice); `search` over recent posts (the API's recent index covers ~the last
7 days); `list_posts` — an X list, addressed by name (one of mine; `ko x ai` = my
AI list), a bare list id, or an `x.com/i/lists/<id>` URL (id/URL read any public
list directly, no owned/followed lookup); `user_posts` — one user's timeline by
@handle / bare handle / profile URL; and `my_lists` — my lists with descriptions +
member counts. Param names mirror the SDK (`max_results`, `start_time`,
`sort_order`) so agent-written code composes with X's docs.

Lookups are cached in ko's state dir (~/.local/state/ko): user and list ids for good, author
names for 30 days (`_authors`). An author costs twice what a post does, and the SDK caches nothing.
Home timeline and **your likes** are NOT here: those endpoints need OAuth
user-context (a UserToken), not the app-only bearer — adding them means an OAuth
login flow. Search (incl. full-archive), list + user timelines, and owned lists all
work app-only. To scope a search: `list:<id>` (a list) / `from:<handle>` operators.

💸 Cost (as of 2026-02, X's default is **pay-per-use** — prepaid credits bought in the
X Developer Console, charged per API call):
  - $0.005 per post read and $0.010 per user read, billed on everything returned, shown or not.
    The same thing read again the same UTC day is free. `Posts.cost` is the one estimate.
    Authors are never requested with the posts: X would bill each one on every read. `_authors` looks up
    only the names it doesn't have, so a post is $0.015 at most and $0.005 once its author is known.
  - $0.001 per *owned* read (your own lists/followers) → `ko x lists` ≈ **a cent**.
  - Cap 3M post reads/month (above that = Enterprise). Legacy Basic ($200/mo) / Pro
    ($5k/mo) remain for prior subscribers only. So mind big `--n` and tight loops.
  Pricing: https://docs.x.com/x-api/getting-started/pricing

⚠️ Tier note: search + list timelines + user timelines + owned_lists read fine on a
working bearer (verified). `followed_lists` is gated separately and can 403 while
everything else works — `my_lists` skips it rather than failing.
"""

from __future__ import annotations

import fcntl
import json
import re
import sys
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from html import unescape
from itertools import batched
from typing import TYPE_CHECKING

from . import config
from .dirs import state_file, write_atomic

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

    from xdk import Client

DEFAULT_MAX_RESULTS = 10
DEFAULT_DAYS = 7  # recent-search index only goes back ~7 days
DEFAULT_LIST_N = 20
NAME_DAYS = 30  # how long an author's name is trusted: people change their handles
POST_FIELDS = ["created_at", "public_metrics", "author_id", "note_tweet", "entities"]
CACHE_FILE = state_file("x_cache.json")  # state, not config — never dotfile-synced


def _default_handle() -> str:
    """My X handle for `ko x lists` / `ko x <name>`: KO_X_HANDLE env → config `[x] handle`
    → 'ko'. The app-only bearer can't self-identify (get_me needs OAuth user-context), so the
    handle is configured once, not auto-detected."""
    return config.setting("KO_X_HANDLE", "x", "handle", "ko")


@dataclass
class XList:
    id: str
    name: str
    description: str = ""
    member_count: int = 0


@dataclass
class Post:
    id: str
    text: str
    author: str  # username, no @
    created_at: datetime
    likes: int
    reposts: int
    relation: str = ""  # "quoted", "replied_to" or "retweeted", on a post `get` returns as context
    note: str = ""  # what `get` couldn't show: a quoted or replied-to post X didn't return

    @property
    def url(self) -> str:
        return f"https://x.com/{self.author}/status/{self.id}"


class Posts(list[Post]):
    """Posts to show, and `cost`: the dollars X bills for every post and author it returned."""

    def __init__(self, posts: Iterable[Post] = (), *, read: int = 0, users: int = 0):
        super().__init__(posts)
        self.cost = read * 0.005 + users * 0.010


@contextmanager
def _x_errors():
    """A failed X request as one clean error: `upstream` if X refused it, `network` if it never answered."""
    import requests

    try:
        yield
    except requests.exceptions.HTTPError as e:
        status = e.response.status_code if e.response is not None else 0
        raise config.KoError(f"X API error {status}: {e}", "upstream") from None
    except requests.exceptions.RequestException as e:
        raise config.KoError(f"couldn't reach the X API: {e}", "network") from None


@lru_cache(maxsize=1)
def _client() -> Client:
    from xdk import (
        Client,  # ~0.2 s (generated schemas) — only when X is actually called
    )

    token = config.require_key(
        "X_BEARER_TOKEN",
        "Create an app at https://developer.x.com/, grab the Bearer Token, export "
        "X_BEARER_TOKEN=<token>. Reads are pay-per-use (prepaid credits, ~$0.005/post "
        "read); see https://docs.x.com/x-api/getting-started/pricing",
    )
    return Client(bearer_token=token, timeout=30)  # its default is to wait for ever


def _field(obj, name, default=None):
    """Read a field whether the XDK handed us a dict or a model object.

    search_recent returns posts/users as plain dicts; other SDK paths and our
    tests use objects. Normalise both so callers don't care which.
    """
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _either(obj, *names):
    """The first of these fields that is set: X is renaming tweet → post, so responses may use either."""
    return next((v for n in names if (v := _field(obj, n))), None)


def _entities(p, kind: str) -> list:
    """A post's `urls` or `mentions`, from the post and from its long-form text."""
    boxes = (_field(p, "entities"), _field(_either(p, "note_tweet", "note_post"), "entities"))
    return [e for box in boxes for e in _field(box, kind) or []]


def _created(p) -> datetime | None:
    created = _field(p, "created_at")
    return datetime.fromisoformat(created) if isinstance(created, str) else created


def _post(p, users: dict[str, str]) -> Post:
    metrics = _field(p, "public_metrics") or {}
    if hasattr(metrics, "model_dump"):  # pydantic model or plain dict, per SDK path
        metrics = metrics.model_dump()
    note = _either(p, "note_tweet", "note_post")
    # X escapes `&`, `<` and `>`
    full_text = unescape((_field(note, "text", "") if note else "") or _field(p, "text", ""))
    # X shortens every link to t.co and sends the real address alongside
    for link in _entities(p, "urls"):
        short, real = _field(link, "url"), _field(link, "expanded_url")
        if short and real:
            full_text = full_text.replace(short, real)
    return Post(
        id=str(_field(p, "id")),
        text=full_text,
        author=users.get(
            str(_field(p, "author_id", "")), "i"
        ),  # 'i' → x.com/i/status/<id> still resolves
        created_at=_created(p) or datetime.now(UTC),
        likes=int(metrics.get("like_count") or 0),
        reposts=int(metrics.get("repost_count") or metrics.get("retweet_count") or 0),
    )


# the id ends at a non-word character or the end: `/status/1.` is post 1, `/status/1abc` isn't
_POST_RE = re.compile(
    r"^(?:https?://)?(?:www\.|mobile\.|m\.)?(?:twitter|x)\.com/(?:i/web|i|(\w+))/status(?:es)?/(\d+)(?!\w)",
    re.IGNORECASE,
)


def post_id(ref: str) -> str | None:
    """A post link (`x.com/<handle>/status/<id>`) or a bare post id → the id, else None."""
    ref = ref.strip()
    if ref.isdigit():
        return ref
    m = _POST_RE.match(ref)
    return m.group(2) if m else None


@_x_errors()
def get(ref: str) -> Posts:
    """One post, then the posts it quotes or replies to (one level). Each post is billed.

    The handle in `ref`, or in a link to a quoted post, isn't used as the author: X opens
    `x.com/<anyone>/status/<id>` whoever wrote the post."""
    pid = post_id(ref)
    if not pid:
        raise config.KoError(f"not an X post link or id: {ref!r}", "usage")
    resp = _client().posts.get_by_id(
        pid,
        post_fields=[*POST_FIELDS, "referenced_tweets"],
        expansions=["referenced_tweets.id"],
    )
    data = _field(resp, "data")
    errors = _field(resp, "errors") or []
    if not data:  # deleted, protected or suspended: a 200 with `errors` and no data
        why = "; ".join(d for e in errors if (d := _field(e, "detail")))
        raise config.KoError(f"X returned no post {pid}" + (f": {why}" if why else ""), "not_found")
    others = {str(_field(p, "id")): p for p in _either(_field(resp, "includes"), "posts", "tweets") or []}
    found, missing_posts = [("", data)], []
    for r in _either(data, "referenced_tweets", "referenced_posts") or []:
        kind, rid = _field(r, "type", ""), str(_field(r, "id"))
        if rid in others:
            found.append((kind, others[rid]))
        else:  # deleted or protected: say so, or a reply reads as a post of its own
            missing_posts.append(_missing_note(kind, rid, errors))

    names, looked_up = _authors([p for _, p in found])
    out = []
    for relation, raw in found:
        post = _post(raw, names)
        post.relation = relation
        out.append(post)
    out[0].note = " ".join(missing_posts)
    return Posts(out, read=1 + len(others), users=looked_up)


def _missing_note(kind: str, rid: str, errors: list) -> str:
    ids = ("resource_id", "value")
    why = next((_field(e, "detail") for e in errors if rid in [str(_field(e, k)) for k in ids]), None)
    label = _RELATIONS.get(kind, "Refers to ")
    return f"[{label}post {rid}, which X didn't return: {why or 'no reason given'}]"


def _authors(posts: list) -> tuple[dict[str, str], int]:
    """The username behind each author id, and how many X billed us to look up.

    A name comes from the cache, from the posts themselves (`_named_in`), or from a lookup. It lasts
    NAME_DAYS from the day X gave it; using it doesn't extend that, so a changed handle gets noticed."""
    now = datetime.now(UTC)
    oldest = _day(now - timedelta(days=NAME_DAYS))
    names = {uid: known for uid, known in _cache().get("names", {}).items() if known[1] >= oldest}
    new = {}
    for uid, name, day in _named_in(posts):
        if day > (new.get(uid) or names.get(uid) or ("", oldest))[1]:
            new[uid] = [name, day]
    _save_names(new, oldest)
    looked_up = 0
    unknown = sorted({str(uid) for p in posts if (uid := _field(p, "author_id"))} - set(names) - set(new))
    for ids in batched(unknown, 100):  # the API's limit
        found = _usernames(_field(_client().users.get_by_ids(ids=list(ids)), "data"))
        looked_up += len(found)
        new |= {uid: [name, _day(now)] for uid, name in found.items()}
        _save_names(new, oldest)  # each batch is paid for, so keep it even if the next one fails
    return {uid: name for uid, (name, _) in (names | new).items()}, looked_up


def _save_names(new: dict[str, list[str]], oldest: str) -> None:
    """Add these names to the cache. The newer name wins: another read may have saved one meanwhile."""
    if not new:
        return
    with _cache_update() as cache:
        kept = {uid: known for uid, known in cache.get("names", {}).items() if known[1] >= oldest}
        cache["names"] = kept | {uid: known for uid, known in new.items() if uid not in kept or known[1] >= kept[uid][1]}


def _day(when: datetime) -> str:
    return when.astimezone(UTC).date().isoformat()


def _named_in(posts: list) -> Iterator[tuple[str, str, str]]:
    """(author id, username, day posted) for everyone X's response already names, for free.
    The day matters: a handle inside a post isn't updated when its owner changes it."""
    for p in posts:
        # a retweet carries the original's text, which may be years older than the retweet
        if not (created := _created(p)) or _field(p, "text", "").startswith("RT @"):
            continue
        for uid, name in _usernames(_entities(p, "mentions")).items():
            yield uid, name, _day(created)
        for link in _entities(p, "urls"):
            # X links a post's own photo or video as x.com/<author>/status/<id>/photo/1. Nobody else
            # can: a post's id doesn't exist until it's posted. Any other link may name anyone.
            own = _POST_RE.match(_field(link, "expanded_url") or "")
            author = _field(p, "author_id")
            if own and author and own.group(1) and own.group(2) == str(_field(p, "id")):
                yield str(author), own.group(1), _day(created)


_RELATIONS = {"quoted": "Quotes ", "replied_to": "Replies to ", "retweeted": "Retweets "}


def render(posts: list[Post]) -> str:
    """Posts as markdown, full text, context posts under their relation."""
    blocks = []
    for p in posts:
        label = _RELATIONS.get(p.relation, "")
        head = f"{label}@{p.author} · {p.created_at:%Y-%m-%d} · {p.likes} likes, {p.reposts} reposts"
        note = f"{p.note}\n\n" if p.note else ""
        blocks.append(f"## {head}\n\n{note}{p.text.strip()}\n\n{p.url}")
    return "\n\n".join(blocks)


def _usernames(users) -> dict[str, str]:
    """User id → username; an id X sends without one is left out, so `_post` falls back."""
    return {str(uid): name for u in users or [] if (uid := _field(u, "id")) and (name := _field(u, "username"))}


@_x_errors()
def search(
    query: str,
    n: int = DEFAULT_MAX_RESULTS,
    days: int = DEFAULT_DAYS,
    top: bool = False,
) -> Posts:
    """Search posts. `days<=7` uses the recent index; `days>7` switches to **full-archive**
    search (goes back years — costs credits per read). `top=True` sorts by relevancy (recent
    only). Scope with operators in `query`: `list:<id>` (a list), `from:<handle>` (one account)."""
    start = datetime.now(UTC) - timedelta(days=days)
    common = {
        "query": query,
        "max_results": _page_size(n, 10),
        "start_time": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "post_fields": POST_FIELDS,
    }
    if days > 7:  # recent index only covers ~7 days; go full-archive for anything older
        pages = _client().posts.search_all(**common)
    else:
        pages = _client().posts.search_recent(
            sort_order="relevancy" if top else "recency", **common
        )
    return _collect(pages, n)


def _collect(pages, n: int) -> Posts:
    """The first `n` posts from paginated responses. Only the authors shown are looked up."""
    raw = []
    for page in pages:
        raw += _field(page, "data") or []
        if len(raw) >= n:
            break
    names, looked_up = _authors(raw[:n])
    return Posts([_post(p, names) for p in raw[:n]], read=len(raw), users=looked_up)


def _cache() -> dict:
    if CACHE_FILE.is_file():
        try:
            return json.loads(CACHE_FILE.read_text())
        except (json.JSONDecodeError, OSError):
            return {}  # corrupt cache is not fatal — it just gets rebuilt
    return {}


def _page_size(n: int, floor: int) -> int:
    """X's max_results for `n` posts: the endpoint's floor up to 100 a page. X bills every post
    it returns, so asking below the floor says so instead of quietly paying for more."""
    if n < 1:
        raise config.KoError(f"asked X for {n} posts: it bills at least {floor} a request, so ask for 1 or more", "usage")
    if n < floor:
        print(f"note: X returns at least {floor} posts a request and bills each; showing {n}", file=sys.stderr)
    return max(floor, min(n, 100))


@contextmanager
def _cache_update() -> Iterator[dict]:
    """The cache as it is on disk now, saved after the block. Other ko processes, and an agent's other
    threads, wait their turn (a file lock), so never call X inside it."""
    CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(CACHE_FILE.with_suffix(".lock"), "w") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        cache = _cache()
        yield cache
        write_atomic(CACHE_FILE, json.dumps(cache, indent=1))


@_x_errors()
def _user_id(handle: str) -> str:
    import requests

    if uid := _cache().get("users", {}).get(handle):
        return uid
    try:
        resp = _client().users.get_by_username(username=handle)
    except requests.exceptions.HTTPError as e:
        if e.response is not None and e.response.status_code in (400, 404):
            raise config.KoError(f"no X user @{handle}", "not_found") from None
        raise
    data = _field(resp, "data")  # dict or object per SDK path; None for unknown/suspended
    if not data:
        raise config.KoError(f"no X user @{handle}", "not_found")
    uid = str(_field(data, "id"))
    with _cache_update() as cache:
        cache.setdefault("users", {})[handle] = uid
    return uid


@_x_errors()
def my_lists(handle: str | None = None) -> list[XList]:
    """All lists I own or follow. Refreshes the name→id cache as a side effect."""
    handle = handle or _default_handle()
    uid = _user_id(handle)
    found: dict[str, XList] = {}
    methods = (_client().users.get_owned_lists, _client().users.get_followed_lists)
    for i, method in enumerate(methods):
        try:
            for page in method(id=uid, list_fields=["description", "member_count"]):
                # the XDK types owned/followed list items as untyped `data`, so they arrive
                # as plain dicts — go through _field so attribute access doesn't crash
                for lst in _field(page, "data") or []:
                    lid = str(_field(lst, "id"))
                    found[lid] = XList(
                        id=lid,
                        name=_field(lst, "name") or "",
                        description=_field(lst, "description") or "",
                        member_count=int(_field(lst, "member_count") or 0),
                    )
        except Exception:
            # followed_lists (i==1) is tier-gated and 403s on lower tiers — degrade to the
            # owned lists we already have. But an owned_lists failure is a real error: surface it.
            if i == 0:
                raise
            continue
    with _cache_update() as cache:
        cache.setdefault("lists", {})[handle] = {lst.name.lower(): lst.id for lst in found.values()}
    return sorted(found.values(), key=lambda lst: lst.name.lower())


def _list_id(name: str, handle: str) -> str:
    cached = _cache().get("lists", {}).get(handle, {})
    if lid := cached.get(name.lower()):
        return lid
    lists = my_lists(handle)  # cache miss → refresh from the API
    for lst in lists:
        if lst.name.lower() == name.lower():
            return lst.id
    names = ", ".join(lst.name for lst in lists) or "(none found)"
    raise config.KoError(f"no X list named {name!r} for @{handle}. Your lists: {names}", "not_found")


_LIST_URL_RE = re.compile(r"/lists/(\d+)")


def _resolve_list(ref: str, handle: str) -> str:
    """A list reference → its id. Accepts a bare numeric id, an `x.com/i/lists/<id>` URL,
    or a list name (case-insensitive, resolved via your owned/followed lists). ID/URL work
    for ANY public list, not just ones you own or follow — no name lookup needed."""
    ref = ref.strip()
    if ref.isdigit():
        return ref
    if m := _LIST_URL_RE.search(ref):
        return m.group(1)
    return _list_id(ref, handle)


@_x_errors()
def list_posts(
    name: str, n: int = DEFAULT_LIST_N, handle: str | None = None
) -> Posts:
    """Recent posts from a list, newest first. `name` may be a list name (yours), a bare
    list id, or an `x.com/i/lists/<id>` URL — id/URL read any public list directly."""
    size = _page_size(n, 10)  # before the lookups below, which X bills too
    handle = handle or _default_handle()
    pages = _client().lists.get_posts(
        id=_resolve_list(name, handle),
        max_results=size,
        post_fields=POST_FIELDS,
    )
    return _collect(pages, n)


def _parse_handle(ref: str) -> str:
    """@name, bare name, or an x.com/<name> profile URL → the bare handle."""
    ref = ref.strip().lstrip("@")
    m = re.search(r"(?:twitter|x)\.com/([A-Za-z0-9_]+)", ref)
    return m.group(1) if m else ref


@_x_errors()
def user_posts(handle: str, n: int = DEFAULT_MAX_RESULTS) -> Posts:
    """Recent posts from one user's timeline (their tweets + retweets), newest first.
    `handle` may be @name, bare name, or an x.com/<name> profile URL."""
    size = _page_size(n, 5)  # before the handle lookup, which X bills too
    uid = _user_id(_parse_handle(handle))
    pages = _client().users.get_posts(
        id=uid,
        max_results=size,
        post_fields=POST_FIELDS,
    )
    return _collect(pages, n)
