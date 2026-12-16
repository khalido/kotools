"""Tests for ko.whatsapp (wacli wrapper) and `ko wa`. Synthetic data only; one live smoke test."""

from __future__ import annotations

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
    state = {"lock_held": True, "messages": [], "contacts": []}

    def run(*args, read_only=True, timeout=120):
        calls.append((args, read_only))
        if args[0] == "doctor":
            return {"authenticated": True, "lock_held": state["lock_held"], "store": {"last_sync_at": "2020-01-01T00:00:00Z"}}
        if args[:2] == ("chats", "list"):
            q = args[args.index("--query") + 1].lower() if "--query" in args else ""
            return [c for c in CHATS if q in c["name"].lower()]
        if args[:2] == ("contacts", "search"):
            return state["contacts"]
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
    assert ops == ["sync", "send"]  # wacli #580: a bare send loses the offline backlog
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
