"""WhatsApp via wacli (https://wacli.sh): ko is a linked device; wacli syncs to its own SQLite.

wacli's CLI + JSON envelope is the contract (its schema "can evolve between releases"), so every
call shells out to `wacli --json`. Reads always pass `--read-only`; only `sync`, `send` and `people`
(wacli saves the group info it fetches) drop it.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from . import config
from .config import ConfigError, KoError

INSTALL = "brew install openclaw/tap/wacli"
SYNC_AFTER_MIN = 15  # default; reads with an older archive sync first (~8s)


class WaError(KoError):
    """A wacli failure, carrying ko's error code (auth / not_found / usage / error)."""


@dataclass
class Chat:
    jid: str
    name: str
    kind: str  # dm | group | broadcast | newsletter | unknown
    last: str  # local "YYYY-MM-DD HH:MM", '' if never
    unread: int
    muted: bool
    pinned: bool


@dataclass
class Message:
    id: str
    chat_jid: str
    chat: str
    sender_jid: str
    sender: str
    when: str  # local "YYYY-MM-DD HH:MM"
    from_me: bool
    text: str  # message text or media caption; '' for bare media
    media: str  # image | video | audio | document | sticker | gif | ''
    filename: str
    reply_to: str  # the text it answers or reacts to (cut), '' if neither
    reaction: str  # emoji if this row is a reaction
    forwarded: bool


@dataclass
class Person:
    """Someone in a group. `name` is '' when no contact name is saved here."""
    name: str
    admin: bool
    me: bool
    phone: str  # digits, '' when WhatsApp only gives a private id (LID)
    jid: str  # what a tag points at

    @property
    def number(self) -> str:
        """The digits that tag someone with no name: their phone, else their private id."""
        return self.phone or _user(self.jid)


# --- the one way to call wacli ---


def _run(*args: str, read_only: bool = True, timeout: int = 120):
    """`wacli --json [--read-only] <args>` → the envelope's `data`. Raises WaError on failure."""
    if not shutil.which("wacli"):
        raise ConfigError(f"ko wa needs wacli, which isn't installed — {INSTALL}, then `wacli auth`")
    cmd = ["wacli", "--json", *(["--read-only"] if read_only else []), *args]
    try:
        p = subprocess.run(cmd, check=False, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise WaError(f"wacli {' '.join(args[:2])} timed out after {timeout}s") from None
    env = None
    for out in (p.stdout, p.stderr.strip().splitlines()[-1] if p.stderr.strip() else ""):
        try:  # the envelope is on stdout, except for flag-parse errors, which wacli puts on stderr
            env = json.loads(out)
            break
        except ValueError:
            continue
    if not isinstance(env, dict):
        tail = (p.stderr or p.stdout).strip()[-300:]
        raise WaError(f"wacli {' '.join(args[:2])} failed ({p.returncode}): {tail}")
    if not env.get("success"):
        raise _classify(str(env.get("error") or f"wacli {args[0]} failed"))
    return env.get("data")


def _classify(msg: str) -> WaError:
    low = msg.lower()
    if any(s in low for s in ("not authenticated", "not logged in", "logged out", "revoked", "wacli auth")):
        return WaError(msg, code="auth", fix="wacli auth")
    if "no local exact name match" in low or "not found" in low:
        return WaError(msg, code="not_found")
    if "locked" in low:
        return WaError(msg + " — another wacli command holds the store; retry in a moment")
    return WaError(msg)


# --- conversions ---


def _tz() -> ZoneInfo:
    return ZoneInfo(config.cal_tz())


def _local(ts: str | None) -> str:
    """wacli's UTC RFC3339 → local 'YYYY-MM-DD HH:MM'; '' for missing/zero times."""
    if not ts or ts.startswith("0001-"):
        return ""
    return datetime.fromisoformat(ts).astimezone(_tz()).strftime("%Y-%m-%d %H:%M")


_SINCE = re.compile(r"^(\d+)([hdw])$")


def after(since: str) -> str:
    """`--since` value → wacli's `--after` (UTC RFC3339): '7d' / '24h' / '2w' back from now, or a
    date / datetime read in the local timezone."""
    m = _SINCE.match(since.strip().lower())
    if m:
        n, unit = int(m[1]), m[2]
        delta = {"h": timedelta(hours=n), "d": timedelta(days=n), "w": timedelta(weeks=n)}[unit]
        return (datetime.now(UTC) - delta).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        dt = datetime.fromisoformat(since)
    except ValueError:
        raise WaError(f"--since {since!r}: want 24h, 7d, 2w or a date (YYYY-MM-DD)", code="usage") from None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=_tz())
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _chat(d: dict) -> Chat:
    return Chat(
        jid=d["jid"],
        name=d.get("name") or d["jid"],
        kind=d.get("kind", ""),
        last=_local(d.get("last_message_ts")),
        unread=int(d.get("unread_count") or 0),
        muted=(d.get("muted_until") or 0) != 0,
        pinned=bool(d.get("pinned")),
    )


def _message(d: dict) -> Message:
    # a reaction's target is only in wacli's display text: "Reacted 👍 to <text>"
    target = re.match(r"Reacted \S+ to (.*)", d.get("DisplayText") or "", re.DOTALL) if d.get("ReactionEmoji") else None
    if target and target[1] == "message":  # wacli's stand-in when it doesn't have the target
        target = None
    quoted = " ".join((target[1] if target else d.get("quoted_text") or "").split())  # one line, however it was written
    return Message(
        id=d["MsgID"],
        chat_jid=d["ChatJID"],
        chat=d.get("ChatName") or d["ChatJID"],
        sender_jid=d.get("SenderJID") or "",
        sender="me" if d.get("FromMe") else (d.get("SenderName") or d.get("SenderJID") or ""),
        when=_local(d.get("Timestamp")),
        from_me=bool(d.get("FromMe")),
        text=_text(d),
        media=d.get("MediaType") or "",
        filename=d.get("Filename") or "",
        reply_to=quoted[:80] + ("…" if len(quoted) > 80 else ""),
        reaction=d.get("ReactionEmoji") or "",
        forwarded=bool(d.get("IsForwarded")),
    )


def _text(d: dict) -> str:
    """Text or caption; wacli's "[Audio]"-style placeholders on bare media become ''."""
    text = d.get("Text") or d.get("MediaCaption") or ""
    if d.get("MediaType") and re.fullmatch(r"\[\w+\]", text.strip()):
        return ""
    return text


def _is_noise(d: dict) -> bool:
    """WhatsApp's own protocol rows (key shares, history notices) and removed reactions: no text, no
    media. A placeholder is kept: it's a real message WhatsApp hasn't delivered to this device yet."""
    if d.get("Text") or d.get("MediaType"):
        return False
    diagnostic = d.get("diagnostic") or {}
    removed_reaction = bool(d.get("ReactionToID")) and not d.get("ReactionEmoji")
    return removed_reaction or (bool(diagnostic) and diagnostic.get("detail") != "placeholderMessage")


def _messages(rows: list[dict]) -> list[Message]:
    return [_message(r) for r in _name_tags([r for r in rows if not _is_noise(r)])]


_TAG_ID = re.compile(r"(?<![^\W\d_])@(\d{7,})(?![^\W_])")  # how WhatsApp stores a tag: a private id (LID), or a phone number


def _name_tags(rows: list[dict]) -> list[dict]:
    """Rows with each tag's digits swapped for the name saved here (`@me` for KO); digits nobody
    can name stay as they are."""
    fields = ("Text", "MediaCaption", "quoted_text", "DisplayText")
    ids = sorted({i for r in rows for f in fields for i in _TAG_ID.findall(r.get(f) or "")})
    if not ids:
        return rows
    known = {}
    for start in range(0, len(ids), 200):  # a command line only holds so many
        for d in _run("contacts", "resolve", *(f"{i}@lid" for i in ids[start : start + 200])) or []:
            if d.get("resolved"):
                known[_user(d["lid"])] = _user(d["phone"])
    saved, me = _contact_names(), _user(status().get("linked_jid"))
    names = {}
    for i in ids:
        phone = known.get(i, i)
        names[i] = "me" if phone == me else saved.get(phone) or saved.get(i) or i
    return [r | {f: _TAG_ID.sub(lambda m: f"@{names[m[1]]}", r[f]) for f in fields if r.get(f)} for r in rows]


# --- reads ---


def status() -> dict:
    """wacli doctor: authenticated, lock holder (a running `sync --follow`), counts, last sync."""
    return _run("doctor")


def _ago(td: timedelta) -> str:
    mins = td.total_seconds() / 60
    return f"{mins:.0f}m" if mins < 120 else f"{mins / 60:.0f}h" if mins < 2880 else f"{mins / 1440:.0f}d"


def sync_after() -> timedelta:
    """How stale the archive may get before a read syncs: `[whatsapp] sync_after` minutes in
    config.toml (or KO_WA_SYNC_AFTER), default 15. wacli's own `last_sync_at` is the state."""
    raw = config.setting("KO_WA_SYNC_AFTER", "whatsapp", "sync_after", SYNC_AFTER_MIN)
    try:
        return timedelta(minutes=float(raw))
    except (TypeError, ValueError):
        raise ConfigError(f"[whatsapp] sync_after = {raw!r}: want minutes, e.g. 15") from None


def freshen() -> str | None:
    """Make the archive current before a read; returns a note for stderr, or None. A running
    `wacli sync --follow` (it holds the store lock) keeps it live already; otherwise a sync
    older than sync_after() triggers a short one. A failed sync leaves the read to the archive."""
    s = status()
    if not s.get("authenticated") or s.get("session_revoked"):
        raise WaError("wacli isn't linked to WhatsApp", code="auth", fix="wacli auth")
    if s.get("lock_held"):
        return None
    last = (s.get("store") or {}).get("last_sync_at")
    age = datetime.now(UTC) - datetime.fromisoformat(last) if last else None
    if age is not None and age <= sync_after():
        return None
    try:
        stored = _sync_once()
    except WaError as e:
        if e.code == "auth":
            raise
        since = f"last sync {_ago(age)} ago" if age else "never synced"
        return f"couldn't sync ({e.msg[:120]}) — reading the local archive, {since}"
    return f"synced: {stored} new" if stored else None


def chats(n: int = 20, query: str | None = None, unread: bool = False) -> list[Chat]:
    """Chats as WhatsApp orders them: pinned first, then newest; `query` matches part of the
    name; `unread` keeps unread ones only."""
    args = ["chats", "list", "--limit", str(n)]
    if query:
        args += ["--query", query]
    if unread:
        args.append("--unread")
    return [_chat(c) for c in _run(*args) or []]


_JID = re.compile(r"^(\d{7,15}|[\d\-]+@(s\.whatsapp\.net|g\.us|lid|newsletter|broadcast))$")
HOME_CC = "61"  # a local number (leading 0) is Australian


def _as_jid(name: str) -> str | None:
    """A phone number or JID as a JID ('0466…' → '61466…@s.whatsapp.net'); None for a name."""
    raw = re.sub(r"[\s()+-]", "", name) if "@" not in name else name.strip()
    if not _JID.match(raw):
        return None
    if "@" in raw:
        return raw
    if raw.startswith("0") and not raw.startswith("00"):
        raw = HOME_CC + raw[1:]
    return f"{raw.removeprefix('00')}@s.whatsapp.net"


def resolve_chat(name: str) -> Chat | str:
    """A chat by part of its name (case-insensitive). An exact name match wins over partial ones;
    several partial matches raise with the list, so nothing acts on a guess. A JID or phone
    number passes straight through as a JID (a str)."""
    if jid := _as_jid(name):
        return jid
    found = chats(n=50, query=name)
    exact = [c for c in found if c.name.lower() == name.strip().lower()]
    if len(exact) == 1 or len(found) == 1:
        return (exact or found)[0]
    if not found:
        raise WaError(f"no chat matching {name!r} — `ko wa chats {name}` lists close ones", code="not_found")
    names = "; ".join(f"{c.name} ({c.jid})" for c in found[:10])
    count = f"{len(found)}+" if len(found) == 50 else str(len(found))
    raise WaError(f"{name!r} matches {count} chats: {names} — use a longer name or the JID", code="usage")


def resolve_contact(name: str) -> str:
    """A sender's JID from part of their contact name or a phone number. Ambiguity raises."""
    if jid := _as_jid(name):
        return jid
    found = _run("contacts", "search", "--limit", "20", "--", name) or []
    exact = [c for c in found if (c.get("name") or "").lower() == name.strip().lower()]
    if len(exact) == 1 or len(found) == 1:
        return (exact or found)[0]["jid"]
    if not found:
        raise WaError(f"no contact matching {name!r}", code="not_found")
    names = "; ".join(f"{c.get('name') or '?'} ({c['jid']})" for c in found[:10])
    raise WaError(f"{name!r} matches {len(found)} contacts: {names} — use a longer name or the number", code="usage")


# --- a group's people, and tagging them ---


def _user(jid: str | None) -> str:
    """'6140…:3@s.whatsapp.net' → '6140…': the part of a JID a tag spells out."""
    return (jid or "").split("@")[0].split(":")[0]


def _contact_names() -> dict[str, str]:
    """Every name saved here, by phone digits or LID. A "name" with no letters is just the number again."""
    rows = _run("contacts", "search", "--limit", "100000", "--", "@") or []  # every JID has an @
    named = {_user(c["jid"]): " ".join((c.get("alias") or c.get("name") or "").split()) for c in rows}
    return {k: v for k, v in named.items() if any(ch.isalpha() for ch in v)}


def people(group: Chat | str) -> list[Person]:
    """A group's people, named ones first, by name. Asks WhatsApp (about 2s); names come from saved contacts."""
    jid = _jid(group)
    if not jid.endswith("@g.us"):
        raise WaError("only a group has a list of people", code="usage")
    saved, me = _contact_names(), _user(status().get("linked_jid"))
    found = []
    for p in (_run("groups", "info", "--jid", jid, read_only=False) or {}).get("Participants") or []:
        phone, lid = _user(p.get("PhoneNumber")), _user(p.get("LID"))
        if not phone and p["JID"].endswith("@s.whatsapp.net"):
            phone = _user(p["JID"])
        name = saved.get(phone) or saved.get(lid) or " ".join((p.get("DisplayName") or "").split())
        admin = bool(p.get("IsAdmin") or p.get("IsSuperAdmin"))
        found.append(Person(name=name, admin=admin, me=bool(me) and phone == me, phone=phone, jid=p["JID"]))
    return sorted(found, key=lambda p: (not p.name, p.name.lower()))


# A link or an email address (left alone), or group 1: an '@' with something straight after it
_AT = re.compile(r"\bhttps?://\S+|[\w-]+(?:\.[\w-]+)+/\S*|[\w.%+-]*[^\W_]@[\w-]+(?:\.\w+)+|(@)(?=\S)")
_WORD = r"[^\W_]+(?:['’-][^\W_]+)*"  # '_' ends a name: _@Al_ is italics


def has_tags(to: Chat | str, text: str) -> bool:
    """Might `text` tag someone? Only groups have tags."""
    return _jid(to).endswith("@g.us") and any(m[1] for m in _AT.finditer(text))


def tag(group: Chat | str, text: str) -> tuple[str, list[Person]]:
    """`text` with each @Name as WhatsApp wants it (`@<id>`), and who that tags. A name is the full
    saved name, one word of it that only one person here has, or a phone number. Anything else raises
    with the choices, so a tag never goes out as plain text or to a guess. Links, email addresses,
    '@ 5', '@5pm' and '@$5' aren't tags."""
    members = people(group)
    out, at, tagged = [], 0, []
    while m := _AT.search(text, at):
        found = _who(members, text, m.end()) if m[1] else None
        if not found:
            out.append(text[at : m.end()])
            at = m.end()
            continue
        person, end = found
        out += [text[at : m.start()], f"@{_user(person.jid)}"]
        at = end
        if person not in tagged:
            tagged.append(person)
    return "".join(out) + text[at:], tagged


def _numbers(p: Person) -> list[str]:
    """The digits that name someone: phone, the same as dialled at home (04…), private id."""
    home = ["0" + p.phone.removeprefix(HOME_CC)] if p.phone.startswith(HOME_CC) else []
    return [n for n in (p.phone, *home, _user(p.jid)) if n]


def _who(members: list[Person], text: str, start: int) -> tuple[Person, int] | None:
    """The member that text[start:] names, and where the name ends; None if it isn't a name."""
    rest = text[start:]
    whole = [p for p in members if p.name and re.match(re.escape(p.name) + r"(?![^\W_])", rest, re.IGNORECASE)]
    if whole:  # "Al Khan" beats "Al"
        size = max(len(p.name) for p in whole)
        hits, said, end = [p for p in whole if len(p.name) == size], rest[:size], start + size
    else:
        for p in members:
            for n in _numbers(p):
                if number := re.match(r"\+?" + "[ ()-]*".join(n) + r"(?!\d)", rest):
                    return p, start + number.end()
        number = re.match(r"\+?\d[\d ()-]*", rest)
        if number and len(re.sub(r"\D", "", number[0])) >= 7:
            raise WaError(f"nobody in this group has the number @{number[0].strip()}. {_PLAIN}", code="not_found")
        if re.match(r"[\d$£€.,;:!?)]", rest):
            return None
        word = re.match(_WORD, rest) or re.match(r"\S+", rest)
        said, end = word[0], start + word.end()
        hits = [p for p in members if said.lower() in re.findall(_WORD, p.name.lower())]
    after = re.match(r" +([^\W\d_]\w+)", text[end:])
    if len(hits) == 1 and " " not in said and after and after[1][0].isupper():  # "@Al Khan" isn't "Al Shah", or "Al"
        name = hits[0].name
        raise WaError(f"@{said} {after[1]}: did you mean @{name}? If so, put a comma after the name: \"@{name}, {after[1]}\"", code="usage")
    if len(hits) == 1:
        return hits[0], end
    if hits:
        same = len({p.name.lower() for p in hits}) == 1
        how = "tag by number (`ko wa who <group> --phones`)" if same else "write one whole name"
        raise WaError(f"@{said} could be {len(hits)} people: {', '.join(f'@{p.name}' for p in hits)}; {how}", code="usage")
    names = [f"@{p.name}" for p in members if p.name and not p.me]
    listed = ", ".join(names[:20]) + (f" and {len(names) - 20} more" if len(names) > 20 else "")
    raise WaError(f"nobody in this group is called @{said}. Here: {listed or 'nobody with a saved name'}. {_PLAIN}", code="not_found")


_PLAIN = "To send the @ as plain text, use --no-tags"


def check_caption(file: object, tags: list[Person] | None) -> None:
    """Raise if a file's caption tags someone, which wacli can't do; shared by `send` and the CLI."""
    if file and tags:
        raise WaError("a file's caption can't tag anyone: send the file, then the tag as its own message (or --no-tags)", code="usage")


def _jid(chat: Chat | str) -> str:
    return chat.jid if isinstance(chat, Chat) else chat


def _chat_list(chats: str | list[str] | None) -> list[str]:
    return [chats] if isinstance(chats, str) else list(chats or [])


def read(
    chats: str | list[str] | None = None, n: int = 30, since: str | None = None, sender: str | None = None
) -> list[Message]:
    """The last `n` messages, oldest first (a transcript): one or more chats merged into one
    timeline, one sender across all chats, or both. WhatsApp's own protocol rows are left out."""
    names = _chat_list(chats)
    if not names and not sender:
        raise WaError("read needs a chat, --from, or both", code="usage")
    merged: list[Message] = []
    for chat in names or [None]:
        args = ["messages", "list", "--limit", str(n + 20)]  # headroom for dropped protocol rows
        if chat:
            args += ["--chat", _jid(resolve_chat(chat))]
        if sender:
            args += ["--sender", resolve_contact(sender)]
        if since:
            args += ["--after", after(since)]
        rows = (_run(*args) or {}).get("messages") or []
        if sender:  # wacli's --sender also matches your own messages in a chat with that person
            rows = [r for r in rows if not r.get("FromMe")]
        merged += reversed(_messages(rows)[:n])
    return sorted(merged, key=lambda m: m.when)[-n:]  # stable: each chat keeps its own order


def search(
    query: str,
    chats: str | list[str] | None = None,
    n: int = 20,
    since: str | None = None,
    sender: str | None = None,
) -> list[Message]:
    """Full-text search of the local archive, newest first: all chats, or only the given ones.
    Protocol rows left out."""
    rows: list[dict] = []
    for chat in _chat_list(chats) or [None]:
        args = ["messages", "search", "--limit", "1000000"]  # every match: wacli ranks by relevance, not date
        if chat:
            args += ["--chat", _jid(resolve_chat(chat))]
        if sender:
            args += ["--from", resolve_contact(sender)]
        if since:
            args += ["--after", after(since)]
        rows += (_run(*args, "--", query) or {}).get("messages") or []
    rows = [r for r in rows if not _is_noise(r)]
    return _messages(sorted(rows, key=lambda r: r["Timestamp"], reverse=True)[:n])


# wacli's --retry-on-phone can't help: phones re-upload under an unknown key (wacli #462)
_EXPIRED = re.compile(r"status code (403|404|410)\b")


def download(chat: str, msg_id: str, output: str | None = None) -> str:
    """Download one message's media into `output` (default: ko's cache, `wa/`), reusing wacli's
    copy when it has one, else fetching from WhatsApp's servers; returns the local path."""
    from . import dirs

    if output is None:
        dest = dirs.cache_dir() / "wa"
        dest.mkdir(parents=True, exist_ok=True)
        output = f"{dest}/"
    args = ["media", "download", "--chat", _jid(resolve_chat(chat)), "--id", msg_id, "--output", output]
    try:
        data = _run(*args, timeout=300) or {}
    except WaError as e:
        if not _EXPIRED.search(e.msg):
            raise
        raise WaError(
            "WhatsApp has deleted this file from its servers (it keeps them for a few weeks) and it was never "
            "downloaded here; it may still open on the phone", code="not_found",
        ) from None
    path = data.get("path")
    if not path:
        raise WaError(f"wacli media download returned no path: {json.dumps(data)[:200]}")
    return path


TRANSCRIBE_MODEL = "google/gemini-3.8-flash"  # ~10s, ~$0.005 a voice note (2026-12-09)
TRANSCRIBE_PROMPT = (
    "Transcribe this voice note. If it's in Urdu (or mixes Urdu and English), translate it to natural "
    "English and keep English as spoken. Minor cleanups only: drop fillers and false starts, fix "
    "punctuation. Keep names, numbers, codes and product names exactly; write [unclear] rather than "
    "guess. Output only the text."
)


def transcribe(path: str) -> str:
    """A voice note (any audio, OGG included) as clean English text; Urdu translated. Cached next
    to the file as `<file>.txt`, since a voice note never changes. Model: `[whatsapp]
    transcribe_model` in config.toml, default TRANSCRIBE_MODEL."""
    import mimetypes
    from pathlib import Path

    from pydantic_ai import BinaryContent

    from . import llm

    src = Path(path)
    cached = src.with_name(src.name + ".txt")
    if cached.exists():
        return cached.read_text(encoding="utf-8").strip()
    media = mimetypes.guess_type(src.name)[0] or "audio/ogg"
    if not media.startswith("audio/"):
        raise WaError(f"{src.name} isn't audio ({media}) — only voice notes and audio transcribe", code="usage")
    model = config.setting("KO_WA_TRANSCRIBE_MODEL", "whatsapp", "transcribe_model", TRANSCRIBE_MODEL)
    clip = BinaryContent(data=src.read_bytes(), media_type=media, identifier=src.name)
    text = llm.run(TRANSCRIBE_PROMPT, model=model, attachments=[clip]).strip()
    from . import dirs

    dirs.write_atomic(cached, text + "\n")
    return text


# --- writes ---


def _sync_once() -> int:
    """`wacli sync --once`, exiting after 2s idle (~8s total); returns messages stored."""
    data = _run("sync", "--once", "--idle-exit", "2s", read_only=False, timeout=300) or {}
    return int(data.get("messages_stored") or 0)


def sync() -> str:
    """One short sync now; a no-op while a `wacli sync --follow` keeps the archive live."""
    s = status()
    if s.get("lock_held"):
        return f"a wacli sync is already running (pid {s.get('lock_owner_pid')}) — the archive is live"
    return f"synced: {_sync_once()} new message(s) stored"


SEND_DISABLED = "sending is disabled: set `[whatsapp] allow_send = true` in config.toml or KO_WA_SEND=1"


def require_send() -> None:
    """Raise unless sending is enabled — the one gate, shared by `send` and the CLI."""
    if not send_allowed():
        raise WaError(SEND_DISABLED, code="config")


def send_allowed() -> bool:
    """Is sending enabled? `[whatsapp] allow_send = true` in config.toml or KO_WA_SEND=1."""
    val = config.setting("KO_WA_SEND", "whatsapp", "allow_send", None)
    return val is not None and str(val).strip().lower() in ("1", "true", "yes", "on")


def send(
    to: Chat | str, text: str = "", *, file: str | None = None, reply_to: str | None = None, tags: list[Person] | None = None
) -> dict:
    """Send `text` (or `file`, with `text` as its caption) to a resolved chat (a Chat or a JID).
    `tags` are the people `tag()` found in `text`; wacli can't tag in a caption.
    Refuses unless send_allowed(), so no caller skips the gate; the CLI adds the confirm. Without
    a running `sync --follow`, syncs first: before wacli 0.30 a bare send lost the offline backlog
    (wacli issue #580)."""
    require_send()
    if not text.strip() and not file:
        raise WaError("empty message", code="usage")
    check_caption(file, tags)
    s = status()
    if not s.get("lock_held"):
        _sync_once()
    jid = _jid(to)
    if file:
        args = ["send", "file", "--to", jid, "--file", file, *(["--caption", text] if text.strip() else [])]
    else:
        args = ["send", "text", "--to", jid, "--message", text]
        for p in tags or []:
            args += ["--mention", p.jid]
    if jid == s.get("linked_jid"):
        args.append("--allow-self")  # a note to yourself
    if reply_to:
        args += ["--reply-to", reply_to]
    return _run(*args, read_only=False, timeout=600) or {}


# --- messages to KO (the linked account's own "Message yourself" chat) ---


def my_jid() -> str:
    """The linked account's own JID (from `wacli doctor`)."""
    jid = status().get("linked_jid")
    if not jid:
        raise WaError("wacli isn't linked to WhatsApp", code="auth", fix="wacli auth")
    return jid


def _project() -> str:
    """The current project: the git repo's folder name, else the working folder's name."""
    import os
    from pathlib import Path

    p = subprocess.run(["git", "rev-parse", "--show-toplevel"], check=False, capture_output=True, text=True)
    root = Path(p.stdout.strip()) if p.returncode == 0 and p.stdout.strip() else Path.cwd()
    return "" if root == Path.home() else root.name or os.sep


def header(title: str | None = None) -> str:
    """'🤖 *everx* · claude-code — title': which project and agent a message to KO is from."""
    from .logs import caller

    who = re.sub(r"_\d.*$", "", caller().get("caller") or "ko")  # 'claude-code_2-1-339_agent' → 'claude-code'
    project = _project()
    head = f"🤖 *{project}* · {who}" if project else f"🤖 {who}"
    return f"{head} — {title}" if title else head


def send_me(text: str = "", *, file: str | None = None, title: str | None = None) -> dict:
    """Message KO (the linked account's own chat), headed with the project and agent. Needs no
    `allow_send`: it can only reach KO."""
    if not text.strip() and not file:
        raise WaError("empty message", code="usage")
    s = status()
    if not s.get("lock_held"):
        _sync_once()  # wacli #580, as in send()
    jid = my_jid()
    body = f"{header(title)}\n{text}".rstrip()
    if file:
        args = ["send", "file", "--to", jid, "--file", file, "--caption", body]
    else:
        args = ["send", "text", "--to", jid, "--message", body]
    return _run(*args, "--allow-self", read_only=False, timeout=600) or {}
