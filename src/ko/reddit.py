"""Reddit read-only client over the official app-only OAuth API (`oauth.reddit.com`).

Uses HTTP Basic `client_credentials` with `REDDIT_CLIENT_ID` + `REDDIT_CLIENT_SECRET`
(a personal "script" app at https://www.reddit.com/prefs/apps — NOT a Devvit app).
Read-only, no user login, ~100 req/min free tier. Always requests `raw_json=1` so
Markdown/HTML entities are returned unescaped.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from importlib.metadata import PackageNotFoundError, version

import httpx2 as httpx

from . import config

TOKEN_URL = "https://www.reddit.com/api/v1/access_token"
API_BASE = "https://oauth.reddit.com"

SORTS = ("relevance", "top", "new", "comments")
COMMENT_SORTS = ("top", "best", "new", "controversial", "old", "qa")

_REDDIT_HOSTS = frozenset(
    {"reddit.com", "www.reddit.com", "old.reddit.com", "new.reddit.com", "np.reddit.com", "m.reddit.com", "i.reddit.com"}
)
_THREAD_PATH_RE = re.compile(r"^/(?:r/(?P<sub>[^/]+)/)?comments/(?P<id>[a-z0-9]+)(?:/|$)", re.IGNORECASE)
_SHARE_PATH_RE = re.compile(r"^/r/[^/]+/s/", re.IGNORECASE)
_BARE_ID_RE = re.compile(r"^[a-z0-9]{5,10}$", re.IGNORECASE)

# In-process bearer token cache: {(client_id, client_secret): (token, expires_at_monotonic)}
_TOKEN_CACHE: dict[tuple[str, str], tuple[str, float]] = {}


class RedditError(config.KoError):
    """Reddit API / config / lookup error carrying an AGENTS.md code."""


@dataclass
class Post:
    id: str
    title: str
    subreddit: str
    author: str
    score: int
    num_comments: int
    created_utc: float
    date: str
    url: str
    link_url: str = ""
    selftext: str = ""
    flair: str = ""


@dataclass
class Comment:
    id: str
    author: str
    score: int
    date: str
    body: str
    depth: int = 0
    replies: list[Comment] = field(default_factory=list)


@dataclass
class Thread:
    post: Post
    comments: list[Comment]


def _pkg_version() -> str:
    try:
        return version("kotools")
    except PackageNotFoundError:
        return "0.1"


def user_agent() -> str:
    """Reddit requires a descriptive, non-generic User-Agent (never default python-httpx)."""
    custom = config.setting("REDDIT_USER_AGENT", "reddit", "user_agent", "").strip()
    return custom or f"python:kotools:{_pkg_version()} (read-only CLI)"


def _creds() -> tuple[str, str]:
    cid = config.setting("REDDIT_CLIENT_ID", "keys", "REDDIT_CLIENT_ID", "").strip()
    secret = config.setting("REDDIT_CLIENT_SECRET", "keys", "REDDIT_CLIENT_SECRET", "").strip()
    return cid, secret


def is_configured() -> bool:
    cid, secret = _creds()
    return bool(cid and secret)


def _require_creds() -> tuple[str, str]:
    cid, secret = _creds()
    missing = [name for name, val in (("REDDIT_CLIENT_ID", cid), ("REDDIT_CLIENT_SECRET", secret)) if not val]
    if missing:
        raise RedditError(
            f"missing {' and '.join(missing)} — create a 'script' app at "
            "https://www.reddit.com/prefs/apps and set both in env or ~/.config/ko/config.toml [keys]",
            code="config",
        )
    return cid, secret


def _get_token(force_refresh: bool = False) -> str:
    cid, secret = _require_creds()
    key = (cid, secret)
    now = time.monotonic()
    if not force_refresh and (cached := _TOKEN_CACHE.get(key)) and cached[1] > now:
        return cached[0]
    try:
        resp = httpx.post(
            TOKEN_URL,
            auth=(cid, secret),
            data={"grant_type": "client_credentials"},
            headers={"User-Agent": user_agent()},
            timeout=15,
        )
    except httpx.HTTPError as e:
        raise RedditError(f"Reddit token request failed: {e}", code="network") from e
    if resp.status_code in (401, 403):
        raise RedditError(
            f"Reddit OAuth rejected credentials (HTTP {resp.status_code}) — check "
            "REDDIT_CLIENT_ID / REDDIT_CLIENT_SECRET (must be a script app, not Devvit)",
            code="auth",
        )
    if resp.status_code == 429:
        retry = resp.headers.get("retry-after")
        hint = f" (retry after {retry}s)" if retry else ""
        raise RedditError(f"Reddit rate-limited token request (HTTP 429){hint}", code="upstream")
    if resp.status_code >= 400:
        raise RedditError(f"Reddit token error (HTTP {resp.status_code}): {resp.text[:160]}", code="upstream")
    try:
        data = resp.json()
    except ValueError as e:
        raise RedditError("Reddit returned invalid JSON for OAuth token", code="upstream") from e
    token = data.get("access_token")
    if not token:
        err = data.get("error") or "missing access_token"
        raise RedditError(f"Reddit OAuth error: {err}", code="auth")
    ttl = max(60, int(data.get("expires_in") or 3600) - 60)
    _TOKEN_CACHE[key] = (token, now + ttl)
    return token


def _api_get(path: str, params: dict | None = None) -> object:
    query = {"raw_json": "1", **(params or {})}
    url = f"{API_BASE}{path}"
    for attempt in range(2):
        token = _get_token(force_refresh=attempt > 0)
        try:
            resp = httpx.get(
                url,
                params=query,
                headers={"Authorization": f"bearer {token}", "User-Agent": user_agent()},
                timeout=20,
                follow_redirects=True,
            )
        except httpx.HTTPError as e:
            raise RedditError(f"Reddit request failed: {e}", code="network") from e
        if resp.status_code == 401 and attempt == 0:
            _TOKEN_CACHE.clear()
            continue
        if resp.status_code in (401, 403):
            raise RedditError(f"Reddit denied access (HTTP {resp.status_code}) for {path}", code="auth")
        if resp.status_code == 404:
            raise RedditError(f"Reddit resource not found: {path}", code="not_found")
        if resp.status_code == 429:
            retry = resp.headers.get("retry-after")
            hint = f" (retry after {retry}s)" if retry else ""
            raise RedditError(f"Reddit rate limit hit (HTTP 429){hint}", code="upstream")
        if resp.status_code >= 400:
            raise RedditError(f"Reddit API error (HTTP {resp.status_code}) on {path}", code="upstream")
        try:
            return resp.json()
        except ValueError as e:
            raise RedditError(f"Reddit returned non-JSON for {path}", code="upstream") from e
    raise RedditError("Reddit authentication failed after retry", code="auth")


def parse_thread_url(url: str) -> tuple[str | None, str] | None:
    """Parse a Reddit thread URL into `(subreddit_or_None, post_id)`, or None if not a thread URL.

    Handles `reddit.com/r/<sub>/comments/<id>`, `old.reddit.com/comments/<id>`, and `redd.it/<id>`.
    Returns None for `/r/<sub>/s/<code>` share links (which don't carry the post id).
    """
    try:
        u = httpx.URL(url if "://" in url else f"https://{url}")
    except httpx.InvalidURL:
        return None
    host = u.host.lower()
    if host == "redd.it":
        seg = u.path.strip("/").split("/")[0] if u.path.strip("/") else ""
        return (None, seg) if _BARE_ID_RE.match(seg) else None
    if host not in _REDDIT_HOSTS:
        return None
    if _SHARE_PATH_RE.match(u.path):
        return None
    if m := _THREAD_PATH_RE.match(u.path):
        return (m.group("sub"), m.group("id"))
    return None


def parse_thread_ref(ref: str) -> tuple[str | None, str]:
    """Accept a Reddit thread URL, `redd.it/<id>`, or bare post id; raise RedditError(usage) otherwise."""
    raw = ref.strip()
    if not raw:
        raise RedditError("thread URL or post id cannot be empty", code="usage")
    if parsed := parse_thread_url(raw):
        return parsed
    if _BARE_ID_RE.match(raw):
        return (None, raw)
    if "/s/" in raw and "reddit.com" in raw.lower():
        raise RedditError(
            "Reddit /s/ share links don't contain the post id — open or expand it to a /comments/<id> URL first",
            code="usage",
        )
    raise RedditError(f"not a Reddit thread URL or post id: {ref!r}", code="usage")


def _fmt_date(utc_ts: float) -> str:
    if not utc_ts:
        return ""
    return datetime.fromtimestamp(float(utc_ts), tz=UTC).strftime("%Y-%m-%d")


def _parse_post(d: dict) -> Post:
    permalink = (d.get("permalink") or "").strip()
    canonical = f"https://www.reddit.com{permalink}" if permalink.startswith("/") else (d.get("url") or "")
    raw_url = (d.get("url") or "").strip()
    is_self = bool(d.get("is_self")) or raw_url == canonical or not raw_url
    created = float(d.get("created_utc") or 0)
    return Post(
        id=str(d.get("id") or ""),
        title=(d.get("title") or "").strip(),
        subreddit=(d.get("subreddit") or "").strip(),
        author=(d.get("author") or "[deleted]").strip(),
        score=int(d.get("score") or 0),
        num_comments=int(d.get("num_comments") or 0),
        created_utc=created,
        date=_fmt_date(created),
        url=canonical,
        link_url="" if is_self else raw_url,
        selftext=(d.get("selftext") or "").strip(),
        flair=(d.get("link_flair_text") or "").strip(),
    )


def _time_bucket(window_days: float | None) -> str:
    if window_days is None:
        return "all"
    if window_days <= 1:
        return "day"
    if window_days <= 7:
        return "week"
    if window_days <= 31:
        return "month"
    if window_days <= 366:
        return "year"
    return "all"


def search(
    query: str,
    *,
    sub: str | None = None,
    sort: str = "relevance",
    days: int | None = None,
    months: int | None = None,
    n: int = 15,
) -> list[Post]:
    """Search Reddit posts across all subreddits or inside `sub`.

    `days` / `months` map to Reddit's coarse `t=` bucket AND filter client-side on
    `created_utc` so windows like `--months 6` or `--days 14` are accurate.
    """
    q = query.strip()
    if not q:
        raise RedditError("search query cannot be empty", code="usage")
    if sort not in SORTS:
        raise RedditError(f"invalid --sort {sort!r}; choose one of: {', '.join(SORTS)}", code="usage")
    if days is not None and months is not None:
        raise RedditError("pass either --days or --months, not both", code="usage")
    if days is not None and days <= 0:
        raise RedditError("--days must be a positive integer", code="usage")
    if months is not None and months <= 0:
        raise RedditError("--months must be a positive integer", code="usage")
    if n <= 0:
        return []

    window_days: float | None = days if days is not None else (months * 30.5 if months is not None else None)
    cutoff = (time.time() - window_days * 86400) if window_days is not None else None
    fetch_limit = min(100, max(n * 3, 50)) if cutoff is not None else min(100, n)

    clean_sub = sub.strip().removeprefix("r/").strip("/") if sub else None
    path = f"/r/{clean_sub}/search" if clean_sub else "/search"
    params: dict[str, object] = {
        "q": q,
        "sort": sort,
        "t": _time_bucket(window_days),
        "limit": fetch_limit,
        "type": "link",
    }
    if clean_sub:
        params["restrict_sr"] = "1"

    payload = _api_get(path, params)
    children = ((payload or {}).get("data") or {}).get("children") or [] if isinstance(payload, dict) else []
    posts: list[Post] = []
    for child in children:
        if child.get("kind") != "t3":
            continue
        p = _parse_post(child.get("data") or {})
        if cutoff is not None and p.created_utc and p.created_utc < cutoff:
            continue
        posts.append(p)
        if len(posts) >= n:
            break
    return posts


def _parse_comments(children: list[dict], *, depth: int = 0, max_depth: int = 6) -> list[Comment]:
    if depth > max_depth:
        return []
    out: list[Comment] = []
    for child in children:
        if child.get("kind") != "t1":
            continue  # skip "more" continuation stubs
        d = child.get("data") or {}
        body = (d.get("body") or "").strip()
        author = (d.get("author") or "[deleted]").strip()
        raw_replies = d.get("replies")
        reply_children = (
            ((raw_replies.get("data") or {}).get("children") or []) if isinstance(raw_replies, dict) else []
        )
        replies = _parse_comments(reply_children, depth=depth + 1, max_depth=max_depth)
        if body in ("", "[deleted]", "[removed]") and not replies:
            continue
        out.append(
            Comment(
                id=str(d.get("id") or ""),
                author=author,
                score=int(d.get("score") or 0),
                date=_fmt_date(float(d.get("created_utc") or 0)),
                body=body,
                depth=depth,
                replies=replies,
            )
        )
    return out


def thread(
    ref: str,
    *,
    sort: str = "top",
    limit: int = 50,
    depth: int = 6,
) -> Thread:
    """Fetch a Reddit post and its comment tree by URL, `redd.it/<id>`, or bare post id."""
    if sort not in COMMENT_SORTS:
        raise RedditError(
            f"invalid --sort {sort!r}; choose one of: {', '.join(COMMENT_SORTS)}", code="usage"
        )
    expected_sub, post_id = parse_thread_ref(ref)
    payload = _api_get(f"/comments/{post_id}", {"sort": sort, "limit": limit, "depth": depth})
    if not isinstance(payload, list) or not payload:
        raise RedditError(f"unexpected Reddit response for thread {post_id}", code="upstream")
    post_children = ((payload[0].get("data") or {}).get("children") or []) if isinstance(payload[0], dict) else []
    if not post_children:
        raise RedditError(f"Reddit thread {post_id} not found", code="not_found")
    post = _parse_post(post_children[0].get("data") or {})
    if expected_sub and post.subreddit and post.subreddit.lower() != expected_sub.lower():
        raise RedditError(
            f"reddit thread {post_id} is in r/{post.subreddit}, not r/{expected_sub} — check the URL",
            code="not_found",
        )
    comment_children = (
        ((payload[1].get("data") or {}).get("children") or [])
        if len(payload) > 1 and isinstance(payload[1], dict)
        else []
    )
    comments = _parse_comments(comment_children, depth=0, max_depth=depth)
    return Thread(post=post, comments=comments)


def render_thread_md(t: Thread, *, max_comments: int = 60) -> str:
    """Render a Thread as clean, indented Markdown suitable for both terminal reading and `ko fetch`."""
    p = t.post
    lines = [
        f"# {p.title or f'Reddit thread {p.id}'}",
        "",
        f"r/{p.subreddit} · u/{p.author} · {p.score} pts · {p.num_comments} comments · {p.date}",
    ]
    if p.url:
        lines.append(f"Thread: {p.url}")
    if p.link_url:
        lines.append(f"Link: {p.link_url}")
    if p.selftext:
        lines.extend(["", p.selftext])

    if t.comments and max_comments > 0:
        lines.extend(["", "## Comments", ""])
        emitted = 0

        def walk(cs: list[Comment]) -> None:
            nonlocal emitted
            for c in cs:
                if emitted >= max_comments:
                    return
                emitted += 1
                indent = "  " * c.depth
                lines.append(f"{indent}- **u/{c.author}** ({c.score} pts, {c.date}):")
                for bline in c.body.splitlines():
                    lines.append(f"{indent}  {bline}" if bline.strip() else "")
                lines.append("")
                if c.replies:
                    walk(c.replies)

        walk(t.comments)
        if emitted >= max_comments:
            lines.append(f"*(showing first {max_comments} comments; raise `-n` for more)*")

    return "\n".join(lines).rstrip() + "\n"
