"""X (Twitter) via the official XDK (X API v2). Needs X_BEARER_TOKEN.

Primitives: `get` — one post by its link or id, with what it quotes or replies to (also how
`ko fetch` reads a post link: the website only serves a JavaScript notice); `search` over recent posts (the API's recent index covers ~the last
7 days); `list_posts` — an X list, addressed by name (one of mine; `ko x ai` = my
AI list), a bare list id, or an `x.com/i/lists/<id>` URL (id/URL read any public
list directly, no owned/followed lookup); `user_posts` — one user's timeline by
@handle / bare handle / profile URL; and `my_lists` — my lists with descriptions +
member counts. Param names mirror the SDK (`max_results`, `start_time`,
`sort_order`) so agent-written code composes with X's docs.

Name→id lookups (my user id, list ids) are cached in ko's state dir
(~/.local/state/ko) — rate limits on the lower tiers are tight, don't spend
calls on lookups.
Home timeline and **your likes** are NOT here: those endpoints need OAuth
user-context (a UserToken), not the app-only bearer — adding them means an OAuth
login flow. Search (incl. full-archive), list + user timelines, and owned lists all
work app-only. To scope a search: `list:<id>` (a list) / `from:<handle>` operators.

💸 Cost (as of 2026-02, X's default is **pay-per-use** — prepaid credits bought in the
X Developer Console, charged per API call):
  - $0.005 per post read and $0.010 per user read, billed on everything returned. The same
    thing read again the same UTC day is free. `cost()` is the one estimate. `ko x post` takes
    names from the links, unchecked, so one post ≈ $0.005, with a quoted post ≈ $0.01.
    `ko fetch` has X confirm each name: ≈ $0.015, and ≈ $0.03 with a quoted post.
  - $0.001 per *owned* read (your own lists/followers) → `ko x lists` ≈ **a cent**.
  - Cap 2M post reads/month (above that = Enterprise). Legacy Basic ($200/mo) / Pro
    ($5k/mo) remain for prior subscribers only. So mind big `--n` and tight loops.
  Pricing: https://docs.x.com/x-api/getting-started/pricing

⚠️ Tier note: search + list timelines + user timelines + owned_lists read fine on a
working bearer (verified). `followed_lists` is gated separately and can 403 while
everything else works — `my_lists` skips it rather than failing.
"""

from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from typing import TYPE_CHECKING

from . import config
from .dirs import state_file, write_atomic

if TYPE_CHECKING:
    from xdk import Client

DEFAULT_MAX_RESULTS = 10
DEFAULT_DAYS = 7  # recent-search index only goes back ~7 days
DEFAULT_LIST_N = 20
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
    user_read: bool = True  # False when no user was looked up (billed) for the name
    note: str = ""  # what `get` couldn't show: a quoted or replied-to post X didn't return

    @property
    def url(self) -> str:
        return f"https://x.com/{self.author}/status/{self.id}"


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
    return Client(bearer_token=token)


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


def _post(p, users: dict[str, str]) -> Post:
    metrics = _field(p, "public_metrics") or {}
    if hasattr(metrics, "model_dump"):  # pydantic model or plain dict, per SDK path
        metrics = metrics.model_dump()
    created = _field(p, "created_at")
    if isinstance(created, str):
        created = datetime.fromisoformat(created)
    note = _either(p, "note_tweet", "note_post")
    full_text = (_field(note, "text", "") if note else "") or _field(p, "text", "")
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
        created_at=created or datetime.now(UTC),
        likes=int(metrics.get("like_count") or 0),
        reposts=int(metrics.get("repost_count") or metrics.get("retweet_count") or 0),
    )


# the id ends at `/ ? #` or the end, so `/status/1abc` isn't post 1
_POST_RE = re.compile(
    r"^(?:https?://)?(?:www\.|mobile\.|m\.)?(?:twitter|x)\.com/(?:i/web|i|(\w+))/status(?:es)?/(\d+)(?=[/?#]|$)",
    re.IGNORECASE,
)


def post_id(ref: str) -> str | None:
    """A post link (`x.com/<handle>/status/<id>`) or a bare post id → the id, else None."""
    ref = ref.strip()
    if ref.isdigit():
        return ref
    m = _POST_RE.match(ref)
    return m.group(2) if m else None


def cost(posts: list[Post]) -> float:
    """Dollars for reading these posts: each post, plus each author X was asked for, once."""
    return len(posts) * 0.005 + len({p.author for p in posts if p.user_read}) * 0.010


def get(ref: str, *, check_names: bool = False) -> list[Post]:
    """One post, then the posts it quotes or replies to (one level). Each post is billed.

    Author names come from links where possible, else a lookup (billed). A link's handle can be
    wrong: X opens `x.com/<anyone>/status/<id>` whoever wrote the post. `check_names` ignores
    links and looks up every name X didn't send itself; use it for a link KO didn't choose."""
    import requests

    pid = post_id(ref)
    if not pid:
        raise config.KoError(f"not an X post link or id: {ref!r}", "usage")
    try:
        resp = _client().posts.get_by_id(
            pid,
            post_fields=[*POST_FIELDS, "referenced_tweets"],
            expansions=["referenced_tweets.id"],
        )
        data = _field(resp, "data")
        if not data:  # deleted, protected or suspended: a 200 with `errors` and no data
            why = "; ".join(_field(e, "detail", "") for e in _field(resp, "errors") or [])
            raise LookupError(f"X returned no post {pid}" + (f": {why}" if why else ""))
        includes = _field(resp, "includes")
        others = {str(_field(p, "id")): p for p in _either(includes, "posts", "tweets") or []}
        refs, missing_posts = [], []
        for r in _either(data, "referenced_tweets", "referenced_posts") or []:
            kind, rid = _field(r, "type", ""), str(_field(r, "id"))
            if rid in others:
                refs.append((kind, others[rid]))
            else:  # deleted or protected: say so, or a reply reads as a post of its own
                missing_posts.append(_missing_note(kind, rid, _field(resp, "errors") or []))
        names = _usernames({"users": _entities(data, "mentions")})  # sent by X, so right
        if not check_names:
            names = _linked_names(ref, data, refs) | names
        authors = [str(_field(p, "author_id")) for p in [data, *(p for _, p in refs)]]
        looked_up = {}
        if missing := sorted(set(authors) - set(names)):
            looked_up = _usernames({"users": _field(_client().users.get_by_ids(ids=missing), "data")})
    except requests.exceptions.HTTPError as e:
        status = e.response.status_code if e.response is not None else 0
        raise config.KoError(f"X API error {status} reading post {pid}: {e}", "upstream") from None
    except requests.exceptions.RequestException as e:
        raise config.KoError(f"couldn't reach the X API: {e}", "network") from None

    out = []
    for relation, raw in [("", data), *refs]:
        post = _post(raw, names | looked_up)
        post.relation = relation
        post.user_read = str(_field(raw, "author_id")) in looked_up
        out.append(post)
    out[0].note = " ".join(missing_posts)
    return out


def _missing_note(kind: str, rid: str, errors: list) -> str:
    ids = ("resource_id", "value")
    why = next((_field(e, "detail") for e in errors if rid in [str(_field(e, k)) for k in ids]), None)
    label = _RELATIONS.get(kind, "Refers to ")
    return f"[{label}post {rid}, which X didn't return: {why or 'no reason given'}]"


def _linked_names(ref: str, data, refs: list) -> dict[str, str]:
    """Author id → username, unchecked, from the caller's link and the link to a quoted post."""
    names = {}
    if (m := _POST_RE.match(ref.strip())) and m.group(1):
        names[str(_field(data, "author_id"))] = m.group(1)
    for _, post in refs:
        for link in _entities(data, "urls"):
            found = _POST_RE.match(_field(link, "expanded_url") or "")
            if found and found.group(1) and found.group(2) == str(_field(post, "id")):
                names.setdefault(str(_field(post, "author_id")), found.group(1))
    return names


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


def _usernames(includes) -> dict[str, str]:
    """Author id → username; an id X sends without one is left out, so `_post` falls back."""
    return {str(_field(u, "id")): name for u in _field(includes, "users") or [] if (name := _field(u, "username"))}


def search(
    query: str,
    n: int = DEFAULT_MAX_RESULTS,
    days: int = DEFAULT_DAYS,
    top: bool = False,
) -> list[Post]:
    """Search posts. `days<=7` uses the recent index; `days>7` switches to **full-archive**
    search (goes back years — costs credits per read). `top=True` sorts by relevancy (recent
    only). Scope with operators in `query`: `list:<id>` (a list), `from:<handle>` (one account)."""
    start = datetime.now(UTC) - timedelta(days=days)
    common = {
        "query": query,
        "max_results": _page_size(n, 10),
        "start_time": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "post_fields": POST_FIELDS,
        "expansions": ["author_id"],
        "user_fields": ["username"],
    }
    if days > 7:  # recent index only covers ~7 days; go full-archive for anything older
        pages = _client().posts.search_all(**common)
    else:
        pages = _client().posts.search_recent(
            sort_order="relevancy" if top else "recency", **common
        )
    return _collect(pages, n)


def _collect(pages, n: int) -> list[Post]:
    """Drain paginated post responses into Posts, resolving authors per page."""
    out: list[Post] = []
    for page in pages:
        includes = _field(page, "includes")
        users = _usernames(includes)
        for p in _field(page, "data") or []:
            out.append(_post(p, users))
            if len(out) >= n:
                return out
    return out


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
    if n < floor:
        print(f"note: X returns at least {floor} posts a request and bills each; showing {n}", file=sys.stderr)
    return max(floor, min(n, 100))


def _cache_write(data: dict) -> None:
    write_atomic(CACHE_FILE, json.dumps(data, indent=1))


def _user_id(handle: str) -> str:
    import requests

    cache = _cache()
    if uid := cache.get("users", {}).get(handle):
        return uid
    try:
        resp = _client().users.get_by_username(username=handle)
    except requests.exceptions.HTTPError as e:
        status = e.response.status_code if e.response is not None else 0
        if status in (400, 404):
            raise RuntimeError(f"no X user @{handle}") from None
        raise RuntimeError(
            f"X API error {status} looking up @{handle}: {e}"
        ) from None
    data = _field(resp, "data")  # dict or object per SDK path; None for unknown/suspended
    if not data:
        raise RuntimeError(f"no X user @{handle}")
    uid = str(_field(data, "id"))
    cache.setdefault("users", {})[handle] = uid
    _cache_write(cache)
    return uid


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
    cache = _cache()
    cache.setdefault("lists", {})[handle] = {
        lst.name.lower(): lst.id for lst in found.values()
    }
    _cache_write(cache)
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
    raise RuntimeError(f"no X list named {name!r} for @{handle}. Your lists: {names}")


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


def list_posts(
    name: str, n: int = DEFAULT_LIST_N, handle: str | None = None
) -> list[Post]:
    """Recent posts from a list, newest first. `name` may be a list name (yours), a bare
    list id, or an `x.com/i/lists/<id>` URL — id/URL read any public list directly."""
    handle = handle or _default_handle()
    pages = _client().lists.get_posts(
        id=_resolve_list(name, handle),
        max_results=_page_size(n, 10),
        post_fields=POST_FIELDS,
        expansions=["author_id"],
        user_fields=["username"],
    )
    return _collect(pages, n)


def _parse_handle(ref: str) -> str:
    """@name, bare name, or an x.com/<name> profile URL → the bare handle."""
    ref = ref.strip().lstrip("@")
    m = re.search(r"(?:twitter|x)\.com/([A-Za-z0-9_]+)", ref)
    return m.group(1) if m else ref


def user_posts(handle: str, n: int = DEFAULT_MAX_RESULTS) -> list[Post]:
    """Recent posts from one user's timeline (their tweets + retweets), newest first.
    `handle` may be @name, bare name, or an x.com/<name> profile URL."""
    uid = _user_id(_parse_handle(handle))
    pages = _client().users.get_posts(
        id=uid,
        max_results=_page_size(n, 5),
        post_fields=POST_FIELDS,
        expansions=["author_id"],
        user_fields=["username"],
    )
    return _collect(pages, n)
