"""Tests for ko.whatsapp (wacli wrapper) and `ko wa`. Synthetic data only; one live smoke test."""

from __future__ import annotations

import json
import shutil

import pytest
from typer.testing import CliRunner

from ko import cli, whatsapp
from ko.cli import app

GROUP = "111-222@g.us"
ALICE = "15550001@s.whatsapp.net"


def _msg(**kw) -> dict:
    base = {
        "MsgID": "M1", "ChatJID": GROUP, "ChatName": "Project Team", "SenderJID": ALICE,
        "SenderName": "Alice", "Timestamp": "2026-01-02T03:04:00Z", "FromMe": False, "Text": "hello",
        "MediaType": "", "MediaCaption": "", "Filename": "", "ReactionEmoji": "", "IsForwarded": False,
    }
    return base | kw


CHATS = [
    {"jid": GROUP, "kind": "group", "name": "Project Team", "last_message_ts": "2026-01-02T03:04:00Z",
     "unread_count": 3, "muted_until": 0},
    {"jid": "333-444@g.us", "kind": "group", "name": "Project Team Social", "last_message_ts": None,
     "unread_count": 0, "muted_until": -1},
]


@pytest.fixture
def fake(monkeypatch):
    """Replace the wacli call: records argv, answers from canned data."""
    calls: list[tuple] = []
    state = {"lock_held": True, "messages": [], "contacts": [], "people": [], "lids": {}}

    def run(*args, read_only=True, timeout=120):
        calls.append((args, read_only))
        if args[0] == "doctor":
            return {"authenticated": True, "lock_held": state["lock_held"], "linked_jid": "15550009@s.whatsapp.net", "store": {"last_sync_at": "2020-01-01T00:00:00Z"}}
        if args[:2] == ("chats", "list"):
            q = args[args.index("--query") + 1].lower() if "--query" in args else ""
            return [c for c in CHATS if q in c["name"].lower()]
        if args[:2] == ("contacts", "search"):
            return state["contacts"]
        if args[:2] == ("contacts", "resolve"):
            return [{"lid": a, "phone": state["lids"].get(a, ""), "resolved": a in state["lids"]} for a in args[2:]]
        if args[:2] == ("groups", "info"):
            return {"Participants": state["people"]}
        if args[0] == "messages":
            return {"messages": state["messages"]}
        if args[0] == "sync":
            return {"messages_stored": 2}
        if args[0] == "send":
            return {"sent": True, "id": "X"}
        raise AssertionError(args)

    monkeypatch.setattr(whatsapp, "_run", run)
    monkeypatch.setattr(whatsapp.config, "cal_tz", lambda: "Australia/Sydney")
    return calls, state


def test_resolve_exact_name_beats_partial(fake):
    assert whatsapp.resolve_chat("project team").jid == GROUP


def test_resolve_ambiguous_raises_with_list(fake):
    with pytest.raises(whatsapp.WaError) as e:
        whatsapp.resolve_chat("project")
    assert e.value.code == "usage" and "Project Team Social" in e.value.msg


def test_resolve_jid_and_phone_pass_through(fake):
    calls, _ = fake
    assert whatsapp.resolve_chat(GROUP) == GROUP
    assert whatsapp.resolve_chat("+61 400 000 000") == "61400000000@s.whatsapp.net"
    assert whatsapp.resolve_chat("0400 000 000") == "61400000000@s.whatsapp.net"  # local → AU
    assert not calls  # no lookup needed


def test_read_is_oldest_first_and_drops_protocol_rows(fake):
    calls, state = fake
    state["messages"] = [  # wacli: newest first
        _msg(MsgID="M3", Timestamp="2026-01-02T05:00:00Z", Text="third"),
        _msg(MsgID="P", Text="", diagnostic={"kind": "protocol"}),
        _msg(MsgID="M2", Timestamp="2026-01-02T04:00:00Z", Text="", MediaType="document", Filename="a.pdf"),
        _msg(MsgID="M1", Text="first"),
    ]
    msgs = whatsapp.read("project team", n=2)
    assert [m.id for m in msgs] == ["M2", "M3"]
    assert msgs[0].when == "2026-01-02 15:00"  # UTC → Sydney (AEDT)
    args = calls[-1][0]
    assert args[args.index("--chat") + 1] == GROUP and calls[-1][1] is True  # read-only


def test_read_drops_removed_reactions_and_keeps_undelivered_messages(fake):
    _, state = fake
    state["messages"] = [
        _msg(MsgID="GONE", Text="", ReactionToID="M1"),
        _msg(MsgID="WAIT", Text="", diagnostic={"kind": "unhandled_payload", "detail": "placeholderMessage"}),
        _msg(MsgID="LOST", Text="", ReactionToID="M0", ReactionEmoji="👍", DisplayText="Reacted 👍 to message"),
        _msg(MsgID="YES", Text="", ReactionToID="M1", ReactionEmoji="👍", DisplayText="Reacted 👍 to ship it\ntoday?"),
    ]
    assert [m.id for m in whatsapp.read("project team")] == ["YES", "LOST", "WAIT"]
    out = CliRunner().invoke(app, ["wa", "read", "project team"]).stdout.splitlines()
    assert out[0].endswith("Alice: ↩ “ship it today?” reacted 👍")
    assert out[1].endswith("Alice: reacted 👍")
    assert out[2].endswith("Alice: [no content here]")


@pytest.mark.parametrize(("failure", "says", "code"), [
    *((f"download failed with status code {n}", "deleted this file", "not_found") for n in (403, 404, 410)),
    ("download failed with status code 500", "status code 500", "error"),
])
def test_an_expired_file_says_so(monkeypatch, failure, says, code):
    def run(*args, **kw):
        raise whatsapp.WaError(failure)

    monkeypatch.setattr(whatsapp, "_run", run)
    with pytest.raises(whatsapp.WaError, match=says) as e:
        whatsapp.download(GROUP, "M1", "/tmp/")
    assert e.value.code == code


def test_search_shows_the_newest_matches(fake):
    calls, state = fake
    state["messages"] = [  # wacli: most relevant first
        _msg(MsgID="OLD", Timestamp="2026-01-01T00:00:00Z"),
        _msg(MsgID="NEW", Timestamp="2026-01-03T00:00:09Z"),
        _msg(MsgID="MID", Timestamp="2026-01-03T00:00:01Z"),
    ]
    assert [m.id for m in whatsapp.search("hello", n=2)] == ["NEW", "MID"]
    args = next(c[0] for c in calls if c[0][:2] == ("messages", "search"))
    assert int(args[args.index("--limit") + 1]) > 100_000  # all of them, or the newest can be missing


def test_read_from_sender_resolves_contact(fake):
    calls, state = fake
    state["contacts"] = [{"jid": ALICE, "name": "Alice Smith"}]
    state["messages"] = [_msg(MsgID="mine", FromMe=True), _msg(MsgID="hers")]
    assert [m.id for m in whatsapp.read(sender="alice")] == ["hers"]  # not your replies to her
    args = calls[-1][0]
    assert "--chat" not in args and args[args.index("--sender") + 1] == ALICE


def test_since_parsing(monkeypatch):
    monkeypatch.setattr(whatsapp.config, "cal_tz", lambda: "Australia/Sydney")
    assert whatsapp.after("2026-01-01") == "2025-12-31T13:00:00Z"  # local midnight, in UTC
    assert whatsapp.after("7d").endswith("Z")
    with pytest.raises(whatsapp.WaError):
        whatsapp.after("soon")


def test_freshen_skips_while_follow_runs_else_syncs(fake):
    calls, state = fake
    assert whatsapp.freshen() is None
    assert not [c for c in calls if c[0][0] == "sync"]
    state["lock_held"] = False  # stale (2020) and no follow process
    assert whatsapp.freshen() == "synced: 2 new"
    assert calls[-1][0][:2] == ("sync", "--once") and calls[-1][1] is False


def test_freshen_falls_back_to_archive_when_sync_fails(fake, monkeypatch):
    _, state = fake
    state["lock_held"] = False

    def boom():
        raise whatsapp.WaError("network down")

    monkeypatch.setattr(whatsapp, "_sync_once", boom)
    assert "reading the local archive" in whatsapp.freshen()


def test_send_file_with_caption(fake, monkeypatch):
    calls, _ = fake
    monkeypatch.setenv("KO_WA_SEND", "1")
    whatsapp.send(GROUP, "look", file="/tmp/a.jpg")
    assert calls[-1][0] == ("send", "file", "--to", GROUP, "--file", "/tmp/a.jpg", "--caption", "look")


def test_send_refuses_without_opt_in(fake, monkeypatch):
    monkeypatch.delenv("KO_WA_SEND", raising=False)
    monkeypatch.setattr(whatsapp, "send_allowed", lambda: False)
    with pytest.raises(whatsapp.WaError):
        whatsapp.send(GROUP, "hi")


def test_send_syncs_first_without_follow(fake, monkeypatch):
    calls, state = fake
    monkeypatch.setenv("KO_WA_SEND", "1")
    state["lock_held"] = False
    whatsapp.send(GROUP, "hi")
    ops = [c[0][0] for c in calls if c[0][0] != "doctor"]
    assert ops == ["sync", "send"]  # wacli #580: before 0.30 a bare send lost the offline backlog
    assert calls[-1][1] is False


def test_send_delegates_to_running_follow(fake, monkeypatch):
    calls, _ = fake
    monkeypatch.setenv("KO_WA_SEND", "1")
    whatsapp.send(GROUP, "hi")
    assert [c[0][0] for c in calls if c[0][0] != "doctor"] == ["send"]


def test_cli_send_needs_yes_without_tty(fake, monkeypatch):
    monkeypatch.setenv("KO_WA_SEND", "1")
    r = CliRunner().invoke(app, ["wa", "send", "project team", "hi"])
    assert r.exit_code == 2


def test_cli_read_prints_get_hint(fake):
    _, state = fake
    state["messages"] = [_msg(MsgID="M2", Text="", MediaType="image")]
    r = CliRunner().invoke(app, ["wa", "read", "project team"])
    assert r.exit_code == 0 and f"ko wa get {GROUP} M2" in r.output


def test_route_bare_and_chat_shortcut():
    assert cli._route(["wa"]) == ["wa", "chats"]
    assert cli._route(["wa", "--json"]) == ["wa", "chats", "--json"]
    assert cli._route(["wa", "everx", "-n", "5"]) == ["wa", "read", "everx", "-n", "5"]
    assert cli._route(["wa", "--from", "alice"]) == ["wa", "read", "--from", "alice"]
    assert cli._route(["wa", "search", "x"]) == ["wa", "search", "x"]


def _team(state) -> None:
    """Five in the group: KO, two Als, Bo with no saved name, and Cy known only by a private id."""
    rows = [(9000001, 15550001, "Al Khan"), (9000002, 15550002, "Al Shah"), (9000003, 15550003, ""),
            (9000004, None, "Cy O'Neil"), (9000009, 15550009, "Kay")]
    for lid, phone, name in rows:
        jid = f"{lid}@lid"
        pn = f"{phone}@s.whatsapp.net" if phone else ""
        state["people"].append({"JID": jid, "LID": jid, "PhoneNumber": pn, "IsAdmin": lid == 9000001, "DisplayName": ""})
        state["contacts"].append({"jid": pn or jid, "name": name or str(phone), "alias": ""})
        if pn:
            state["lids"][jid] = pn


def test_who_lists_tags_and_keeps_numbers_back(fake):
    _team(fake[1])
    r = CliRunner().invoke(app, ["wa", "who", "project team"])
    assert r.stdout.splitlines() == ["@Al Khan\tadmin", "@Al Shah\t", "@Cy O'Neil\t", "@Kay\tme"]
    assert "1 more with no saved name" in r.stderr and "1555" not in r.output
    r = CliRunner().invoke(app, ["wa", "who", "project team", "--phones"])
    assert "@15550003\t\t15550003" in r.stdout and "@Cy O'Neil\t\t" in r.stdout
    rows = json.loads(CliRunner().invoke(app, ["wa", "who", "project team", "--json"]).stdout)
    assert "1555" not in str(rows) and {"tag": "", "name": "", "admin": False, "me": False} in rows
    rows = json.loads(CliRunner().invoke(app, ["wa", "who", "project team", "--json", "--phones"]).stdout)
    assert {"tag": "@15550003", "name": "", "admin": False, "me": False, "phone": "15550003"} in rows
    assert CliRunner().invoke(app, ["wa", "who", ALICE]).exit_code == 2  # one person, not a group


def test_every_tag_who_lists_works(fake):
    _, state = fake
    names = ["🌟Sam Lee", "3M Rep", "(Site) Dan", "Bo_b", "Dee (Site)", "Cy", "J.R. Fox", ""]
    for n, name in enumerate(names):
        jid = f"800000{n}@lid"
        state["people"].append({"JID": jid, "LID": jid, "PhoneNumber": f"6146600000{n}@s.whatsapp.net"})
        state["contacts"].append({"jid": f"6146600000{n}@s.whatsapp.net", "name": name})
    for p in whatsapp.people(GROUP):
        said = f"@{p.name or p.number}"
        for text in (said, f"👋{said}, hi", f"_{said}_", f"{said}{said}"):
            body, who = whatsapp.tag(GROUP, text)
            assert who == [p] and body == text.replace(said, "@" + p.jid.split("@")[0])


@pytest.mark.parametrize(("text", "sent", "ids"), [
    ("@Al Khan can you look?", "@9000001 can you look?", ["9000001"]),
    ("hi @shah, and @cy: ok", "hi @9000002, and @9000004: ok", ["9000002", "9000004"]),  # one word is enough when it's clear
    ("@Cy O'Neil's turn", "@9000004's turn", ["9000004"]),  # known only by a private id
    ("(@+15550003) @9000003", "(@9000003) @9000003", ["9000003"]),  # no saved name: by number; tagged once
    ("@+1 555 0003 ok", "@9000003 ok", ["9000003"]),
    ("thanks—@Cy @cy, Please look @5pm, a@b.com", "thanks—@9000004 @9000004, Please look @5pm, a@b.com", ["9000004"]),
])
def test_tag_turns_names_into_ids(fake, text, sent, ids):
    _team(fake[1])
    body, who = whatsapp.tag(GROUP, text)
    assert (body, [p.jid for p in who]) == (sent, [f"{i}@lid" for i in ids])


@pytest.mark.parametrize(("text", "says"), [
    ("@Al hello", "could be 2 people: @Al Khan, @Al Shah"),
    ("@Zed hello", "nobody in this group is called @Zed. Here: @Al Khan"),
    ("@Shah Jones hello", "did you mean @Al Shah"),  # someone else's surname: don't tag Al Shah
    ("@Shah  Jones hello", "did you mean @Al Shah"),
    ("@Kay Jones hello", 'did you mean @Kay? If so, put a comma after the name: "@Kay, Jones"'),  # saved by one word
    ("👋@🌟Zed", "nobody in this group is called @🌟Zed"),
    ("@19995550000 hello", "nobody in this group has the number"),
    ("@+1 999 555 0000 hello", "nobody in this group has the number"),
])
def test_an_unclear_tag_stops_the_send(fake, monkeypatch, text, says):
    calls, state = fake
    _team(state)
    monkeypatch.setenv("KO_WA_SEND", "1")
    r = CliRunner().invoke(app, ["wa", "send", "project team", text, "--yes"])
    assert r.exit_code != 0 and says in r.stderr
    assert not [c for c in calls if c[0][0] in ("send", "sync")]


def test_send_tags_and_shows_who_first(fake, monkeypatch):
    calls, state = fake
    _team(state)
    monkeypatch.setenv("KO_WA_SEND", "1")
    send = ["wa", "send", "project team", "@Al Khan and @Cy, done"]
    r = CliRunner().invoke(app, send)
    assert r.exit_code == 2 and "tagging Al Khan, Cy O'Neil" in r.stderr and calls[-1][0][0] != "send"
    assert CliRunner().invoke(app, [*send, "--yes"]).exit_code == 0
    assert calls[-1][0] == ("send", "text", "--to", GROUP, "--message", "@9000001 and @9000004, done",
                            "--mention", "9000001@lid", "--mention", "9000004@lid")


def test_send_leaves_other_ats_alone(fake, monkeypatch):
    calls, _ = fake
    monkeypatch.setenv("KO_WA_SEND", "1")
    plain = "a@b.com, https://x.com/@me, x.com/@me, 3 @ $5"
    for argv in (["project team", plain], ["project team", "@types/node", "--no-tags"], [ALICE, "@Al hi"]):
        assert CliRunner().invoke(app, ["wa", "send", *argv, "--yes"]).exit_code == 0
        assert calls[-1][0][-1] == argv[1]
    assert not [c for c in calls if c[0][0] == "groups"]


def test_a_caption_cannot_tag(fake, monkeypatch, tmp_path):
    calls, state = fake
    _team(state)
    monkeypatch.setenv("KO_WA_SEND", "1")
    (tmp_path / "a.pdf").write_text("x")
    r = CliRunner().invoke(app, ["wa", "send", "project team", "@Al Khan", "--file", str(tmp_path / "a.pdf"), "--yes"])
    assert r.exit_code == 2 and "caption can't tag" in r.stderr
    assert not [c for c in calls if c[0][0] == "send"]


def test_read_shows_names_for_tags(fake):
    _, state = fake
    _team(state)
    state["messages"] = [
        _msg(MsgID="B", Text="ok", quoted_text="@9000001 @15550009 ship?"),
        _msg(MsgID="A", Text="@9000001 @9000004 @9000009 @8888888 call 9000001"),
    ]
    a, b = whatsapp.read("project team")
    assert a.text == "@Al Khan @Cy O'Neil @me @8888888 call 9000001"  # unknown ids and plain numbers stay
    assert b.reply_to == "@Al Khan @me ship?"


@pytest.mark.skipif(not shutil.which("wacli"), reason="wacli not installed")
def test_live_doctor_smoke():
    s = whatsapp.status()
    assert "authenticated" in s


def test_digit_chat_name_is_a_name_not_a_number(fake):
    with pytest.raises(whatsapp.WaError):  # looked up as a name (no match), not passed as a phone
        whatsapp.resolve_chat("2024")


def test_audio_placeholder_dropped():
    m = whatsapp._message(_msg(Text="[Audio]", MediaType="audio"))
    assert m.text == "" and m.media == "audio"


class _P:
    def __init__(self, out="", err="", rc=0):
        self.stdout, self.stderr, self.returncode = out, err, rc


def _patch_proc(monkeypatch, proc):
    monkeypatch.setattr(whatsapp.shutil, "which", lambda _: "/usr/bin/wacli")
    monkeypatch.setattr(whatsapp.subprocess, "run", lambda *a, **k: proc)


def test_run_reads_stdout_envelope(monkeypatch):
    _patch_proc(monkeypatch, _P(out='{"success":true,"data":[1],"error":null}'))
    assert whatsapp._run("chats", "list") == [1]


def test_run_reads_error_envelope_from_stderr(monkeypatch):
    _patch_proc(monkeypatch, _P(err='note\n{"success":false,"data":null,"error":"not authenticated; run `wacli auth`"}', rc=1))
    with pytest.raises(whatsapp.WaError) as e:
        whatsapp._run("sync", "--once")
    assert e.value.code == "auth" and e.value.fix == "wacli auth"


def test_run_garbage_output(monkeypatch):
    _patch_proc(monkeypatch, _P(out="panic", err="boom", rc=2))
    with pytest.raises(whatsapp.WaError, match="failed"):
        whatsapp._run("doctor")


def test_run_missing_binary(monkeypatch):
    monkeypatch.setattr(whatsapp.shutil, "which", lambda _: None)
    with pytest.raises(whatsapp.ConfigError, match="brew install"):
        whatsapp._run("doctor")


def test_sync_after_setting(monkeypatch):
    monkeypatch.setenv("KO_WA_SYNC_AFTER", "5")
    assert whatsapp.sync_after().total_seconds() == 300
    monkeypatch.setenv("KO_WA_SYNC_AFTER", "soon")
    with pytest.raises(whatsapp.ConfigError):
        whatsapp.sync_after()


def test_reply_quote_is_one_line():
    m = whatsapp._message(_msg(quoted_text="line one\nline two"))
    assert m.reply_to == "line one line two"


def test_transcribe_caches_next_to_file(tmp_path, monkeypatch):
    from ko import llm

    clip = tmp_path / "note.oga"
    clip.write_bytes(b"OggS")
    seen = []
    monkeypatch.setattr(llm, "run", lambda prompt, model=None, attachments=None: seen.append(attachments) or " hello ")
    assert whatsapp.transcribe(str(clip)) == "hello"
    assert seen[0][0].media_type == "audio/ogg"
    assert whatsapp.transcribe(str(clip)) == "hello" and len(seen) == 1  # second call reads the cache


def test_transcribe_refuses_non_audio(tmp_path):
    doc = tmp_path / "a.pdf"
    doc.write_bytes(b"%PDF")
    with pytest.raises(whatsapp.WaError):
        whatsapp.transcribe(str(doc))


def test_read_merges_several_chats(fake):
    calls, state = fake
    state["messages"] = [_msg(MsgID="B", Timestamp="2026-01-02T05:00:00Z"), _msg(MsgID="A")]
    msgs = whatsapp.read([GROUP, "15550002"], n=3)
    chats = [c[0][c[0].index("--chat") + 1] for c in calls if c[0][0] == "messages"]
    assert chats == [GROUP, "15550002@s.whatsapp.net"]
    assert [m.id for m in msgs] == ["A", "B", "B"]  # merged by time, latest 3


def test_route_several_chats():
    assert cli._route(["wa", "mes", "alice"]) == ["wa", "read", "mes", "alice"]
