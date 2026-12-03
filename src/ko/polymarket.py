"""Polymarket odds via its public Gamma API (gamma-api.polymarket.com). No auth, no key, read-only.

Polymarket because it has the biggest markets and the best public odds; global Polymarket, not
Polymarket US, which is mostly sports (2026-12-03: an "RBA interest rate" search there returned
tennis). Not the official SDK (`polymarket-client`): it pulls Ethereum and websocket libraries
for trading, and reading odds is a handful of GETs.

Five primitives:
- `top` — what's trading now: active events by 24h volume
- `search` — keyword search over active events (keywords, not questions: "when are aus
  elections" finds nothing useful, "australia election" finds the market)
- `tags` — topic tags matching a word (Polymarket's own tag search misses tags, e.g.
  `australia`, so ko matches over the full list, cached a day)
- `topic` — every active event carrying all the given tags, biggest first
- `event` — one event with all its markets

A market's probability is its displayed price (Gamma's `outcomePrices`): 0.32 = 32% implied.
A price Gamma doesn't give stays None, never 0.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field

from ko import dirs

GAMMA = "https://gamma-api.polymarket.com"
SITE = "https://polymarket.com/event"
DEFAULT_N = 10
PAGE = 100  # Gamma's page size; pages over 50 come gzip-only, which httpx asks for by default
MAX_TOPIC_PAGES = 20  # 2,000 events under the first tag before `topic` stops and says so
TAGS_TTL = 24 * 3600  # the full tag list (~7,600 tags, 1.2 MB) is cached a day


@dataclass
class Market:
    label: str  # the candidate/bucket within an event (groupItemTitle), else the question
    question: str
    outcomes: list[tuple[str, float | None]]  # (outcome, price 0-1); None = no price given
    volume: float
    closed: bool

    @property
    def yes(self) -> float | None:
        """P(yes) for a Yes/No market; None for any other shape."""
        names = [o for o, _ in self.outcomes]
        return self.outcomes[0][1] if names == ["Yes", "No"] else None


@dataclass
class Event:
    slug: str
    title: str
    end_date: str | None
    volume: float
    volume_24h: float
    tags: list[str] = field(default_factory=list)
    markets: list[Market] = field(default_factory=list)
    neg_risk: bool = False  # the markets are one race's candidates: exactly one resolves Yes

    @property
    def url(self) -> str:
        return f"{SITE}/{self.slug}"

    @property
    def open_markets(self) -> list[Market]:
        """Markets still trading. A race's candidates most likely first; any other event's
        busiest first, so a game's main line comes before hundreds of player props."""
        live = [m for m in self.markets if not m.closed]
        if self.neg_risk:
            return sorted(live, key=lambda m: -(m.yes or 0.0))
        return sorted(live, key=lambda m: -m.volume)


@dataclass
class Tag:
    slug: str
    label: str


class TopicCapped(RuntimeError):
    """`topic` read MAX_TOPIC_PAGES of the first tag without reaching the end."""


def _get(path: str, params: dict | None = None):
    import httpx2 as httpx

    resp = httpx.get(f"{GAMMA}/{path}", params=params, timeout=30)
    if resp.status_code == 404:
        raise LookupError(f"Polymarket: nothing at {path}")
    try:
        resp.raise_for_status()
    except httpx.HTTPStatusError:
        raise RuntimeError(f"Polymarket API error {resp.status_code}: {resp.text[:200]}") from None
    return resp.json()


def _shaped(path: str, params: dict | None, kind: type):
    """`_get`, checked for the JSON shape the endpoint promises: Gamma has answered 200 with an
    error object. RuntimeError, not TypeError: it's upstream data, and _die_from treats
    TypeError as our bug."""
    body = _get(path, params)
    if not isinstance(body, kind):
        raise RuntimeError(  # noqa: TRY004 — see the docstring
            f"Polymarket {path} came back as {type(body).__name__}, not {kind.__name__}: {str(body)[:200]}"
        )
    return body


def _num(v) -> float:
    try:
        return float(v or 0)
    except TypeError, ValueError:
        return 0.0


def _jsonlist(v) -> list:
    """Gamma sends `outcomes` and `outcomePrices` as JSON-encoded strings."""
    if isinstance(v, list):
        return v
    try:
        return json.loads(v) if v else []
    except ValueError:
        return []


def _price(p) -> float | None:
    try:
        return float(p)
    except TypeError, ValueError:
        return None


def _market(d: dict) -> Market:
    names = _jsonlist(d.get("outcomes"))
    prices = _jsonlist(d.get("outcomePrices"))
    outcomes = [(str(n), _price(prices[i]) if i < len(prices) else None) for i, n in enumerate(names)]
    question = d.get("question") or ""
    return Market(
        label=d.get("groupItemTitle") or question,
        question=question,
        outcomes=outcomes,
        volume=_num(d.get("volume")),
        closed=bool(d.get("closed")) or d.get("active") is False,
    )


def _event(d: dict) -> Event:
    return Event(
        slug=d.get("slug") or "",
        title=(d.get("title") or "").strip(),
        end_date=d.get("endDate"),
        volume=_num(d.get("volume")),
        volume_24h=_num(d.get("volume24hr")),
        tags=[t.get("slug", "") for t in d.get("tags") or []],
        markets=[_market(m) for m in d.get("markets") or []],
        neg_risk=bool(d.get("negRisk")),
    )


def _active(params: dict | None = None) -> dict:
    return {"active": "true", "closed": "false", **(params or {})}


def top(n: int = DEFAULT_N) -> list[Event]:
    """Active events by 24-hour volume: what's trading now."""
    rows = _shaped("events", _active({"limit": n, "order": "volume24hr", "ascending": "false"}), list)
    return [_event(d) for d in rows]


def search(query: str, n: int = DEFAULT_N) -> list[Event]:
    """Active events matching keywords, in Polymarket's relevance order."""
    d = _shaped("public-search", {"q": query, "events_status": "active", "limit_per_type": n}, dict)
    return [_event(e) for e in d.get("events") or []][:n]


def _tag_page(i: int) -> list[dict]:
    return _shaped("tags", {"limit": PAGE, "offset": i * PAGE}, list)


def _all_tags() -> list[dict]:
    """Every tag, from the day's cache or fetched 16 pages at a time (~7 s)."""
    from concurrent.futures import ThreadPoolExecutor

    path = dirs.cache_dir() / "polymarket" / "tags.json"
    if path.exists() and time.time() - path.stat().st_mtime < TAGS_TTL:
        return json.loads(path.read_text())
    rows: list[dict] = []
    first = 0
    with ThreadPoolExecutor(8) as pool:
        while True:
            pages = list(pool.map(_tag_page, range(first, first + 16)))
            for page in pages:
                rows += page
            if any(len(page) < PAGE for page in pages):
                break
            first += 16
    dirs.write_atomic(path, json.dumps([{"slug": r.get("slug"), "label": r.get("label")} for r in rows]))
    return rows


def tags(word: str, n: int = 30) -> list[Tag]:
    """Tags whose slug or label contains `word`: an exact match first, then the shortest.
    The list holds every tag, including ones with no open markets now."""
    w = word.strip().lower()
    hits = {
        r["slug"]: Tag(r["slug"], r.get("label") or "")
        for r in _all_tags()
        if r.get("slug") and (w in r["slug"].lower() or w in (r.get("label") or "").lower())
    }
    return sorted(hits.values(), key=lambda t: (t.slug != w, len(t.slug), t.slug))[:n]


def topic(tag_slugs: list[str], n: int = DEFAULT_N) -> list[Event]:
    """Active events carrying every tag, by total volume. The first tag is fetched (so put the
    narrowest first); the rest filter. Raises TopicCapped rather than return a partial list."""
    first, *rest = [t.strip().lower() for t in tag_slugs]
    events: list[Event] = []
    for page in range(MAX_TOPIC_PAGES):
        params = _active({"tag_slug": first, "limit": PAGE, "offset": page * PAGE, "order": "volume", "ascending": "false"})
        rows = _shaped("events", params, list)
        events += [_event(d) for d in rows]
        if len(rows) < PAGE:
            break
    else:
        raise TopicCapped(
            f"tag '{first}' has over {MAX_TOPIC_PAGES * PAGE} active events; put a narrower tag first"
        )
    hits = [e for e in events if all(t in e.tags for t in rest)]
    return sorted(hits, key=lambda e: -e.volume)[:n]


def _slug(ref: str) -> str:
    """An event slug from a slug or a polymarket.com URL (`/event/<slug>[/<market>]`)."""
    ref = ref.strip().split("?")[0].rstrip("/")
    if "/event/" in ref:
        return ref.split("/event/", 1)[1].split("/")[0]
    if "/" in ref:
        raise LookupError(f"not a Polymarket event: {ref} (want polymarket.com/event/<slug> or the slug)")
    return ref


def event(ref: str) -> Event:
    """One event, every market in it, by slug or polymarket.com URL."""
    return _event(_shaped(f"events/slug/{_slug(ref)}", None, dict))
