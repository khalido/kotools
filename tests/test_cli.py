"""Offline tests for cli.py's shared agent-friendliness helpers.

These encode the contract agents rely on: under --json, stdout stays valid JSON (or empty)
and human-readable notes/errors go to stderr.
"""

from __future__ import annotations

import json

import pytest
import typer

from ko import _cli_shared, cli, cli_ai


def test_die_plain_text_to_stderr(capsys):
    with pytest.raises(typer.Exit) as exc:
        cli._die("boom")
    assert exc.value.exit_code == 1
    out = capsys.readouterr()
    assert out.out == ""  # nothing on stdout — a downstream `| jq` sees clean input
    assert out.err.strip() == "boom"


def test_die_json_error_object_to_stderr(capsys):
    with pytest.raises(typer.Exit):
        cli._die("nope", as_json=True, code="auth")
    out = capsys.readouterr()
    assert out.out == ""
    assert json.loads(out.err) == {"error": "nope", "code": "auth"}


def test_tsv_cell_sanitizes_tabs_and_newlines():
    # a multi-line / tabbed sheet cell must not split the TSV row
    assert cli._tsv_cell("line1\nline2") == "line1\\nline2"
    assert cli._tsv_cell("a\tb") == "a\\tb"
    assert cli._tsv_cell("win\r\nrow") == "win\\nrow"  # CRLF normalized
    assert cli._tsv_cell("plain") == "plain"
    assert cli._tsv_cell(None) == ""
    assert cli._tsv_cell(0) == "0"  # falsy-but-real value preserved
    # the sanitized cell contains no raw tab/newline, so `\t`.join stays one line
    row = "\t".join(cli._tsv_cell(c) for c in ["x\ty", "a\nb", "z"])
    assert "\n" not in row and row.count("\t") == 2


def test_route_trailing_help_becomes_flag():
    assert cli._route(["help"]) == ["--help"]
    assert cli._route(["exa", "help"]) == ["exa", "--help"]  # group level
    # nested groups too — matching only args[-2] against top-level names missed these
    assert cli._route(["gmail", "draft", "help"]) == ["gmail", "draft", "--help"]
    assert cli._route(["agent", "sessions", "help"]) == ["agent", "sessions", "--help"]
    assert cli._route(["exa", "search", "--help"]) == [
        "exa",
        "search",
        "--help",
    ]  # already a flag


def test_route_trailing_help_after_leaf_stays_literal():
    """After a leaf command `help` is an ordinary argument, so it can be searched for.
    The rewrite used to fire at any depth, which made the word unreachable at every
    spelling — quoting didn't help, since _route sees the same argv either way."""
    assert cli._route(["hn", "search", "help"]) == ["hn", "search", "help"]
    assert cli._route(["exa", "search", "help"]) == ["exa", "search", "help"]
    # a query word that happens to name a group must not resurrect the rewrite: the
    # check matches the whole prefix against real group paths, not just the last token
    assert cli._route(["hn", "search", "agent", "help"]) == [
        "hn",
        "search",
        "agent",
        "help",
    ]


def test_group_paths_covers_nested_and_root():
    paths = cli._group_paths()
    assert () in paths  # bare `ko help`
    assert ("gmail",) in paths and ("gmail", "draft") in paths
    assert ("agent", "sessions") in paths
    assert ("doctor",) not in paths  # a leaf command, not a group


def test_reject_group_flags_is_live(capsys):
    """A bare-group flag passed before a subcommand must be a loud usage error.

    Guards the *mechanism*, not just the policy: the first version of this check compared
    `ctx.get_parameter_source(...)` against `click.core.ParameterSource.COMMANDLINE`, but
    Typer vendors its own click, so that enum member is a different class object and `==`
    was silently always False — a dead check that read as correct. Comparing by name is
    what makes it fire, and this test fails if anyone reverts to identity comparison.
    """

    class _Ctx:
        command_path = "ko gmail"
        invoked_subcommand = "search"

        def get_parameter_source(self, name):
            # mimics typer._click's enum: right name, foreign class
            return type("ParameterSource", (), {"name": "COMMANDLINE"})()

    with pytest.raises(typer.Exit) as exc:
        _cli_shared._reject_group_flags(_Ctx(), as_json="--json")
    assert exc.value.exit_code == 2  # usage
    err = capsys.readouterr().err
    assert json.loads(err)["code"] == "usage"  # --json asked for -> JSON error object


def test_reject_group_flags_raises_on_unknown_param():
    """A typo'd/renamed param name must be loud, not a silently dead guard: click's
    get_parameter_source returns None for a name it doesn't know, which would otherwise
    read as 'not passed on the command line' and restore the accept-and-ignore bug."""

    class _Ctx:
        command_path = "ko gmail"
        invoked_subcommand = "search"

        def get_parameter_source(self, name):
            return None  # click doesn't know this parameter

    with pytest.raises(RuntimeError, match="no parameter"):
        _cli_shared._reject_group_flags(_Ctx(), typoed="--json")


def test_reject_group_flags_allows_defaults():
    """Flags left at their default must pass through untouched."""

    class _Ctx:
        command_path = "ko cal"
        invoked_subcommand = "find"

        def get_parameter_source(self, name):
            return type("ParameterSource", (), {"name": "DEFAULT"})()

    _cli_shared._reject_group_flags(_Ctx(), as_json="--json", days="--days")  # no raise


def test_route_url_to_fetch():
    assert cli._route(["https://x.io/a"]) == ["fetch", "https://x.io/a"]
    assert cli._route(["http://x.io"]) == ["fetch", "http://x.io"]


def test_route_file_to_doc(tmp_path):
    f = tmp_path / "paper.pdf"
    f.write_text("x")
    assert cli._route([str(f)]) == ["doc", str(f)]


def test_route_x_and_tt_shortcuts():
    assert cli._route(["x", "ai"]) == ["x", "list", "ai"]
    assert cli._route(["x", "search", "rust"]) == [
        "x",
        "search",
        "rust",
    ]  # real subcommand
    assert cli._route(["tt", "Shopping"]) == ["tt", "items", "Shopping"]
    assert cli._route(["tt", "lists"]) == ["tt", "lists"]


def test_route_publish_up_default():
    assert cli._route(["publish"]) == ["publish", "up"]
    assert cli._route(["publish", "./site"]) == ["publish", "up", "./site"]
    assert cli._route(["publish", "list"]) == [
        "publish",
        "list",
    ]  # subcommand left alone
    assert cli._route(["publish", "--help"]) == ["publish", "--help"]


def test_route_contacts_query_default():
    assert cli._route(["contacts", "alice"]) == ["contacts", "search", "alice"]
    assert cli._route(["contacts", "-a", "sfl", "alice"]) == ["contacts", "-a", "sfl", "search", "alice"]
    assert cli._route(["contacts", "--other", "alice"]) == ["contacts", "search", "--other", "alice"]
    assert cli._route(["contacts", "--json", "alice"]) == ["contacts", "search", "--json", "alice"]
    assert cli._route(["contacts", "-a", "sfl", "--json", "alice"]) == [
        "contacts", "-a", "sfl", "search", "--json", "alice"
    ]
    assert cli._route(["contacts", "-n", "5", "alice"]) == ["contacts", "search", "-n", "5", "alice"]
    assert cli._route(["contacts", "--", "ls"]) == ["contacts", "search", "--", "ls"]
    assert cli._route(["contacts", "--json", "ls"]) == ["contacts", "--json", "ls"]  # never search for "ls"
    assert cli._route(["contacts", "ls"]) == ["contacts", "ls"]
    assert cli._route(["contacts", "-a", "sfl", "ls"]) == ["contacts", "-a", "sfl", "ls"]
    assert cli._route(["contacts", "--help"]) == ["contacts", "--help"]
    assert cli._route(["contacts", "help"]) == ["contacts", "--help"]
    assert cli._route(["nb", "help"]) == ["nb", "--help"]
    assert cli._route(["notebook", "help"]) == ["notebook", "--help"]


def test_route_models_query_default():
    assert cli._route(["models"]) == ["models"]
    assert cli._route(["models", "--refresh"]) == ["models", "--refresh"]
    assert cli._route(["models", "glm"]) == ["models", "info", "glm"]
    assert cli._route(["models", "glm", "kimi"]) == ["models", "info", "glm", "kimi"]
    assert cli._route(["models", "--json", "glm"]) == ["models", "info", "--json", "glm"]
    assert cli._route(["models", "info", "glm"]) == ["models", "info", "glm"]
    assert cli._route(["models", "help"]) == ["models", "--help"]


def test_route_hn_and_hf_shortcuts():
    assert cli._route(["hn"]) == ["hn", "top"]
    assert cli._route(["hn", "--now"]) == ["hn", "top", "--now"]
    assert cli._route(["hn", "-n", "20", "--json"]) == ["hn", "top", "-n", "20", "--json"]
    assert cli._route(["hn", "50195959"]) == ["hn", "item", "50195959"]
    assert cli._route(["hn", "--json", "50195959"]) == ["hn", "item", "--json", "50195959"]
    assert cli._route(["hn", "--depth", "1", "50195959"]) == ["hn", "item", "--depth", "1", "50195959"]
    assert cli._route(["hn", "https://news.ycombinator.com/item?id=50195959"]) == [
        "hn", "item", "https://news.ycombinator.com/item?id=50195959"
    ]
    assert cli._route(["hn", "search", "rust"]) == ["hn", "search", "rust"]
    assert cli._route(["hn", "serch"]) == ["hn", "serch"]  # typo never misrouted
    assert cli._route(["hn", "help"]) == ["hn", "--help"]
    assert cli._route(["hn", "--help"]) == ["hn", "--help"]

    assert cli._route(["hf"]) == ["hf", "top"]
    assert cli._route(["hf", "--week", "this"]) == ["hf", "top", "--week", "this"]
    assert cli._route(["hf", "-n", "5", "--json"]) == ["hf", "top", "-n", "5", "--json"]
    assert cli._route(["hf", "2602.08025"]) == ["hf", "info", "2602.08025"]
    assert cli._route(["hf", "--json", "2602.08025"]) == ["hf", "info", "--json", "2602.08025"]
    assert cli._route(["hf", "https://arxiv.org/abs/2602.08025v2"]) == [
        "hf", "info", "https://arxiv.org/abs/2602.08025v2"
    ]
    assert cli._route(["hf", "2026.12071"]) == ["hf", "info", "2026.12071"]  # valid 4.5 arxiv id shape
    assert cli._route(["hf", "foo2501.12345bar"]) == ["hf", "foo2501.12345bar"]  # bounded: garbage doesn't route
    assert cli._route(["hf", "models", "qwen"]) == ["hf", "models", "qwen"]
    assert cli._route(["hf", "serch"]) == ["hf", "serch"]
    assert cli._route(["hf", "help"]) == ["hf", "--help"]

    assert cli._route(["tt", "--json"]) == ["tt", "lists", "--json"]
    assert cli._route(["tt", "--json", "Shopping"]) == ["tt", "items", "--json", "Shopping"]
    assert cli._route(["x", "--json", "ai"]) == ["x", "list", "--json", "ai"]
    assert cli._route(["pkg", "rich", "typer"]) == ["pkg", "info", "rich", "typer"]
    assert cli._route(["pkg", "info", "rich"]) == ["pkg", "info", "rich"]
    assert cli._route(["pkg", "--help"]) == ["pkg", "--help"]
    assert cli._route(["models", "--json"]) == ["models", "--json"]


def test_die_from_does_not_misclassify_key_or_index_errors(capsys):
    for exc in (KeyError("publishedAt"), IndexError("list index out of range")):
        with pytest.raises(typer.Exit) as ei:
            _cli_shared._die_from(exc, as_json=True)
        assert ei.value.exit_code == 1
        assert json.loads(capsys.readouterr().err)["code"] == "error"
    with pytest.raises(typer.Exit):
        _cli_shared._die_from(LookupError("not found"), as_json=True)
    assert json.loads(capsys.readouterr().err)["code"] == "not_found"


def test_die_from_maps_httpx2_errors_to_network_and_upstream(capsys):
    import httpx2 as httpx

    req = httpx.Request("GET", "https://example.com")
    with pytest.raises(typer.Exit):
        _cli_shared._die_from(httpx.ConnectTimeout("timed out", request=req), as_json=True)
    assert json.loads(capsys.readouterr().err)["code"] == "network"
    with pytest.raises(typer.Exit):
        _cli_shared._die_from(
            httpx.HTTPStatusError("502", request=req, response=httpx.Response(502, request=req)),
            as_json=True,
        )
    assert json.loads(capsys.readouterr().err)["code"] == "upstream"


def test_llm_help_preserves_bracket_schema_example():
    from typer.testing import CliRunner

    r = CliRunner().invoke(cli.app, ["llm", "--help"])
    assert r.exit_code == 0
    flat = " ".join(r.stdout.split())
    assert "[title, speaker]" in flat
    assert "[str|int|float|bool]" in flat


def test_decide_missing_file_with_json_emits_json_error():
    from typer.testing import CliRunner

    r = CliRunner().invoke(cli.app, ["decide", "q?", "-f", "/tmp/definitely_missing_ko_file.txt", "--json"])
    assert r.exit_code == 2
    assert json.loads(r.stderr)["code"] == "usage"


def test_llm_missing_schema_file_says_cannot_read():
    from typer.testing import CliRunner

    r = CliRunner().invoke(cli.app, ["llm", "hi", "--schema", "/tmp/definitely_missing_schema.json"])
    assert r.exit_code == 2
    assert "cannot read file" in r.stderr and "not valid JSON" not in r.stderr


def test_route_known_command_and_flags_untouched():
    assert cli._route(["exa", "search", "rust"]) == ["exa", "search", "rust"]
    assert cli._route(["--version"]) == ["--version"]
    assert cli._route([]) == []


def test_cmd_label_never_captures_arg_values():
    # the privacy contract: only a group + a *validated* subcommand, never an arg value
    assert cli._cmd_label(["exa", "search", "rust"]) == "exa search"
    assert cli._cmd_label(["exa", "notacmd", "rust"]) == "exa"  # bogus sub not echoed
    assert (
        cli._cmd_label(["fetch", "https://secret.example/x"]) == "fetch"
    )  # url not captured
    assert cli._cmd_label(["x", "ai"]) == "x"  # list name not captured
    assert cli._cmd_label(["doctor"]) == "doctor"
    assert cli._cmd_label([]) == "(root)"
    assert cli._cmd_label(["--json"]) == "(root)"  # flags stripped


def test_redact_server_masks_secrets():
    # `ko mcp servers --json` prints env-expanded config; auth-bearing values must be masked
    cfg = {
        "url": "https://api.example.com/mcp",
        "headers": {"Authorization": "Bearer sk-live-abc123", "X-Trace": "keep-me"},
        "env": {"API_KEY": "secret-xyz", "REGION": "us"},
    }
    red = cli_ai._redact_server(cfg)
    assert red["headers"]["Authorization"] == "***"
    assert red["headers"]["X-Trace"] == "keep-me"  # non-secret header untouched
    assert red["env"]["API_KEY"] == "***"
    assert red["env"]["REGION"] == "us"
    assert red["url"] == cfg["url"]  # url passes through
    assert (
        cfg["headers"]["Authorization"] == "Bearer sk-live-abc123"
    )  # original not mutated


def test_die_usage_code_exits_2(capsys):
    # AGENTS.md: usage errors are exit 2, runtime errors exit 1
    with pytest.raises(typer.Exit) as exc:
        cli._die("bad flag", code="usage")
    assert exc.value.exit_code == 2


def test_die_explicit_exit_code_wins(capsys):
    with pytest.raises(typer.Exit) as exc:
        cli._die("boom", code="usage", exit_code=1)
    assert exc.value.exit_code == 1


def test_no_results_plain_note_to_stderr_exit0(capsys):
    with pytest.raises(typer.Exit) as exc:
        cli._no_results("No results for 'x'.", as_json=False)
    assert exc.value.exit_code == 0  # empty is not an error
    out = capsys.readouterr()
    assert out.out == ""  # no stdout in text mode
    assert out.err.strip() == "No results for 'x'."


def test_die_puts_code_and_message_on_the_log_event(capsys):
    from ko import logs

    logs.reset()
    with pytest.raises(typer.Exit):
        cli._die("no sheet named Budget", code="not_found", fix="ko gsheets ls")
    assert logs.get("error") == "not_found"
    assert logs.get("error_msg") == "no sheet named Budget"
    assert logs.get("fix") == "ko gsheets ls"
    logs.reset()
    with pytest.raises(typer.Exit):
        cli._die("something broke")
    assert logs.get("error") == "error"  # default code
    logs.reset()


def test_crash_site_names_the_innermost_ko_frame():
    try:
        cli._cmd_label(None)  # TypeError raised inside cli.py
    except TypeError as e:
        site = cli._crash_site(e)
    assert site.startswith("cli.py:") and site.endswith("in _cmd_label")


def test_fmt_day_humanizes_and_drops_time():
    assert cli._fmt_day("2018-06-22T03:54:39.000Z") == "22 Jun 2018"
    assert cli._fmt_day("2016-02-22") == "22 Feb 2016"
    assert cli._fmt_day(None) == ""
    assert cli._fmt_day("garbage") == "garbage"[:10]  # falls back to the date slice


def test_no_results_emits_empty_array_under_json(capsys):
    with pytest.raises(typer.Exit) as exc:
        cli._no_results("No results for 'x'.", as_json=True)
    assert exc.value.exit_code == 0
    out = capsys.readouterr()
    assert json.loads(out.out) == []  # valid empty JSON keeps the pipe alive
    assert out.err.strip() == "No results for 'x'."  # note still on stderr


def test_publish_list_json_mixes_dataclasses_and_cf_rows(monkeypatch, tmp_path, capsys):
    """`ko publish list --json` must emit valid JSON when the registry has rows —
    regression: dataclass rows were double-asdict'ed through _emit_json."""
    monkeypatch.setenv("KO_STATE_DIR", str(tmp_path))
    from ko import publish

    folder = tmp_path / "site"
    folder.mkdir()
    publish._record(folder, "site", "https://site.example.com")
    monkeypatch.setattr(publish, "account_workers", lambda: ["site", "elsewhere"])
    monkeypatch.setattr(
        publish, "worker_domains", lambda: {"elsewhere": "elsewhere.example.com"}
    )
    cli_ai.publish_list(cf=True, as_json=True)
    out = capsys.readouterr()
    rows = json.loads(out.out)
    assert [r["name"] for r in rows] == ["site", "elsewhere"]
    assert (
        rows[1]["url"] == "https://elsewhere.example.com"
    )  # cf-only row, domain resolved


def test_count_flags_accept_both_n_forms():
    """Agents guess either `-n` or `--n`; every count flag takes both (gmail keeps --max too).
    `cal --days` stays a window, not a count."""
    import typer as _typer

    from ko.cli import app

    root = _typer.main.get_command(app)

    def opts_for(path: list[str]) -> set[str]:
        cmd = root
        for part in path:
            cmd = cmd.commands[part]
        return {o for p in cmd.params for o in p.opts}

    for path in (["hn", "top"], ["papers", "search"], ["logs"], ["exa", "search"]):
        o = opts_for(path)
        assert {"-n", "--n"} <= o, (path, o)
    gmail = opts_for(["gmail"])
    assert {"-n", "--n", "--max"} <= gmail  # --max kept as a back-compat alias
    assert {"-d", "--days"} <= opts_for(["cal"])  # a window, deliberately not -n


def test_bare_tt_and_todo_alias_dispatch_to_lists():
    """House style: a bare group does the useful thing. `ko tt` / `ko todo` -> lists;
    `ko todo Shopping` -> items Shopping."""
    assert cli._route(["tt"]) == ["tt", "lists"]
    assert cli._route(["todo"]) == ["todo", "lists"]
    assert cli._route(["todo", "Shopping"]) == ["todo", "items", "Shopping"]
    assert cli._route(["tt", "lists"]) == ["tt", "lists"]  # explicit subcommand untouched
    assert cli._route(["tt", "--help"]) == ["tt", "--help"]


def test_web_convention_aliases_share_one_callback():
    """`ko websearch`/`ko webfetch` are the ecosystem spelling (Claude Code's WebSearch/
    WebFetch, the API's web_search/web_fetch) for commands whose primary names are
    vendor/verb-first. Aliases, not copies — one implementation, two spellings."""
    by_name = {c.name: c.callback for c in cli.app.registered_commands}
    assert by_name["websearch"] is not None
    assert by_name["webfetch"] is by_name["fetch"]
    # exa search stays the primary spelling inside the group, sharing websearch's callback
    exa_search = {c.name: c.callback for c in cli.cli_web.exa_app.registered_commands}["search"]
    assert by_name["websearch"] is exa_search


def test_route_leaves_the_web_aliases_alone(tmp_path):
    """A file named `webfetch` in cwd must not shadow the command (known names win)."""
    assert cli._route(["webfetch", "https://x.com"]) == ["webfetch", "https://x.com"]
    assert cli._route(["websearch", "some query"]) == ["websearch", "some query"]


def test_startup_skips_heavy_imports():
    """Every `ko` command imports ko.cli. HTTP clients, Google's auth transport and the arxiv
    SDK load on first use, not here (~80 ms per command). A module-level import in a module
    whose constant feeds a flag default brings them back; this names it."""
    import subprocess
    import sys

    heavy = ["httpx2", "requests", "httplib2", "arxiv", "googleapiclient.discovery",
             "google.auth.transport.requests", "google_auth_oauthlib", "pydantic_ai", "opentelemetry"]
    code = f"import sys, ko.cli; print(' '.join(m for m in {heavy!r} if m in sys.modules))"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == ""


def test_main_missing_key_is_one_clean_line(monkeypatch, tmp_path, capsys):
    """An unset key that escapes a command's own net still exits 1 with one line, no
    traceback (AGENTS.md), and `--json` gets `{error, code: config}`."""
    import json

    from ko import cli, config

    monkeypatch.setenv("KO_STATE_DIR", str(tmp_path))

    def boom():
        raise config.MissingKeyError("EXA_API_KEY is not set")

    monkeypatch.setattr(cli, "app", boom)
    monkeypatch.setattr(cli, "_route", lambda argv: argv)  # it reads the real app's groups
    monkeypatch.setattr(cli, "_cmd_label", lambda argv: "exa search")
    for argv, check in (
        (["ko", "exa", "search", "x"], lambda err: err.strip() == "EXA_API_KEY is not set"),
        (["ko", "exa", "search", "x", "--json"],
         lambda err: json.loads(err) == {"error": "EXA_API_KEY is not set", "code": "config"}),
    ):
        monkeypatch.setattr("sys.argv", argv)
        with pytest.raises(SystemExit) as exc:
            cli.main()
        assert exc.value.code == 1
        captured = capsys.readouterr()
        assert captured.out == ""  # stdout stays clean for a pipe
        assert check(captured.err)


def test_doctor_json_shape(monkeypatch):
    """`ko doctor --json` offline: one object with every section, each tool row has a status."""
    import json

    from typer.testing import CliRunner

    from ko import cli_doctor
    from ko.cli import app

    monkeypatch.setattr(cli_doctor, "_online", lambda: False)  # no catalog refresh, balances or lookups
    r = CliRunner().invoke(app, ["doctor", "--json"])
    assert r.exit_code == 0, r.output
    data = json.loads(r.stdout)
    assert set(data) == {"tools", "settings", "dirs", "models", "config_error", "enabled_commands", "online"}
    assert data["online"] is False
    assert data["tools"] and all(t["tool"] and t["status"] for t in data["tools"])
    assert {s["name"] for s in data["settings"]} >= {"llm model", "google account"}


def test_doctor_json_skips_the_human_only_live_work(monkeypatch):
    """Online `--json` still refreshes the model catalog, but never does the account lookups,
    refs walk or credit calls whose output only the human report shows."""
    import json

    from typer.testing import CliRunner

    from ko import cli_doctor, cli_google, models
    from ko.cli import app

    def boom(*a, **k):
        raise AssertionError("human-only work ran under --json")

    monkeypatch.setattr(cli_doctor, "_online", lambda: True)
    monkeypatch.setattr(models, "refresh_catalogs", lambda: None)
    for name in ("_balance_lines", "_refs_line"):
        monkeypatch.setattr(cli_doctor, name, boom)
    monkeypatch.setattr(cli_google, "account_lines", boom)
    r = CliRunner().invoke(app, ["doctor", "--json"])
    assert r.exit_code == 0, r.output
    assert json.loads(r.stdout)["online"] is True


@pytest.mark.parametrize("args", [["--help"], ["prompt"]])
def test_closed_stdout_exits_0_and_skips_error_log(tmp_path, args):
    """`ko --help | head` (Rich) and `ko prompt | head` (Typer/Click): closed pipe exits 0,
    writes nothing to stderr, and doesn't log a false failure."""
    import os
    import subprocess
    import sys

    env = {
        **os.environ,
        "KO_STATE_DIR": str(tmp_path / "state"),
        "KO_CONFIG_DIR": str(tmp_path / "cfg"),
        "KO_CACHE_DIR": str(tmp_path / "cache"),
    }
    # Close the read end before launching so the very first stdout write hits EPIPE
    # deterministically (small outputs like `ko prompt` otherwise fit in the pipe buffer).
    r_fd, w_fd = os.pipe()
    os.close(r_fd)
    try:
        p = subprocess.Popen(
            [sys.executable, "-m", "ko.cli", *args],
            stdout=w_fd,
            stderr=subprocess.PIPE,
            env=env,
        )
    finally:
        os.close(w_fd)
    assert p.stderr is not None
    err = p.stderr.read().decode()
    assert p.wait() == 0
    assert err == ""
    log_file = tmp_path / "state" / "logs" / "ko.jsonl"
    assert not log_file.exists() or log_file.read_text().strip() == ""


def test_fetch_import_emits_no_urllib3_socks_warning():
    """Importing ko.fetch must not leak trafilatura's urllib3 SOCKS DependencyWarning to stderr."""
    import subprocess
    import sys

    r = subprocess.run(
        [sys.executable, "-c", "import ko.fetch"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert r.returncode == 0
    assert "SOCKS support in urllib3" not in r.stderr


def test_die_from_wrapped_broken_pipe_stays_exit_1_and_logs(monkeypatch, tmp_path):
    """A socket/upload BrokenPipeError caught by `_die_from` must NOT be masked as exit 0."""
    import sys

    monkeypatch.setenv("KO_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("KO_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("KO_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(sys, "argv", ["ko", "fake"])

    class _FakeApp:
        registered_groups = []
        registered_commands = []

        def __call__(self):
            try:
                try:
                    raise BrokenPipeError(32, "socket closed during upload")
                except BrokenPipeError as cause:
                    raise RuntimeError("upload failed") from cause
            except Exception as err:
                try:
                    cli._die_from(err)
                except typer.Exit as ex:
                    # Mirrors Click's `sys.exit(e.exit_code)` inside `except Exit`: preserves __context__.
                    raise SystemExit(ex.exit_code)

    monkeypatch.setattr(cli, "app", _FakeApp())
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 1
    from ko import logs

    events = logs.recent(5)
    assert len(events) == 1 and events[0]["exit_code"] == 1 and events[0]["error"] == "error"


def test_all_registered_typer_apps_use_net_typer():
    """Guardrail: every Typer app/sub-app in ko must be a `_NetTyper` (including `_GoogleTyper`)."""
    from ko._cli_shared import _NetTyper

    def walk(t):
        assert isinstance(t, _NetTyper), f"{t} is a bare Typer, not _NetTyper"
        for grp in t.registered_groups:
            if grp.typer_instance is not None:
                walk(grp.typer_instance)

    walk(cli.app)


def test_net_typer_catches_ko_error_and_wraps_aliases_once():
    """`_NetTyper` propagates KoError code/fix in both modes and doesn't double-wrap aliases."""
    from typer.testing import CliRunner

    from ko import config
    from ko._cli_shared import _NetTyper

    sub = _NetTyper()
    calls = 0

    @sub.command("a")
    @sub.command("b")
    def boom(as_json: bool = typer.Option(False, "--json")):
        nonlocal calls
        calls += 1
        raise config.KoError("token expired", code="auth", fix="ko google auth work")

    r_txt = CliRunner().invoke(sub, ["a"])
    assert r_txt.exit_code == 1
    assert "token expired — run `ko google auth work`" in r_txt.stderr

    r_json = CliRunner().invoke(sub, ["b", "--json"])
    assert r_json.exit_code == 1
    assert json.loads(r_json.stderr) == {
        "error": "token expired",
        "code": "auth",
        "fix": "ko google auth work",
    }
    assert calls == 2
    assert getattr(boom, "_ko_netted", False) is True


def test_doc_and_gsheets_alias_emit_json_errors(tmp_path):
    """Regression: usage errors in `ko doc` and `ko gsheets alias` honour `--json`."""
    from typer.testing import CliRunner

    f = tmp_path / "a.pdf"
    f.write_bytes(b"%PDF-1.4\n")
    for argv in (
        ["doc", str(f), "--describe", "--json"],
        ["doc", str(f), "--deep", "--json"],
        ["gsheets", "alias", "no_such_alias_xyz", "--json"],
    ):
        r = CliRunner().invoke(cli.app, argv)
        assert r.exit_code == 2, (argv, r.output)
        assert r.stdout == ""
        err = json.loads(r.stderr)
        assert err["code"] == "usage" and err["error"]


def test_jsonable_honours_as_json_hook_recursively():
    from dataclasses import dataclass

    from ko._cli_shared import _jsonable

    @dataclass
    class _Item:
        x: int

        def as_json(self) -> dict:
            return {"x": self.x, "doubled": self.x * 2}

    assert _jsonable({"items": [_Item(3)]}) == {"items": [{"x": 3, "doubled": 6}]}


def test_cli_import_keeps_domain_modules_lazy():
    """Guardrail: importing `ko.cli` must not eagerly load domain modules or heavy SDKs."""
    import subprocess
    import sys

    code = (
        "import json, sys, ko.cli; "
        "eager = sorted(k for k, m in sys.modules.items() "
        "if k.startswith('ko.') and type(m).__name__ != '_LazyModule'); "
        "print(json.dumps(eager))"
    )
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    eager = set(json.loads(r.stdout))
    allowed = {
        "ko._cli_shared",
        "ko.cli",
        "ko.cli_ai",
        "ko.cli_doctor",
        "ko.cli_google",
        "ko.cli_web",
        "ko.config",
        "ko.dirs",
    }
    assert eager <= allowed, f"unexpected eager imports on `import ko.cli`: {sorted(eager - allowed)}"


HEAVY = ("googleapiclient", "google.auth", "google_auth_oauthlib", "google.genai", "openai", "pydantic_ai",
         "liteparse", "exa_py", "weasyprint", "xdk")


@pytest.mark.parametrize("argv", [["--help"], ["hn", "--help"], ["fetch", "--help"], ["flight", "--help"]])
def test_commands_load_no_heavy_sdk_until_used(argv):
    """Guardrail: a `ko` run, and the modules `ko hn`/`ko fetch` import, load none of the heavy SDKs.
    chota calls ko many times an hour on a Pi; Google's errors module cost every command 21 ms and
    liteparse every `ko fetch` 47 ms until 2026-12-10. A real run would need the network, so this
    runs `--help` through main() and imports the command modules."""
    import subprocess
    import sys

    code = (
        "import json, sys\n"
        f"sys.argv = ['ko', *{argv!r}]\n"
        "import ko.fetch, ko.hn, ko.google_auth, ko.doc, ko.flight\n"
        "from ko.cli import main\n"
        "try:\n    main()\nexcept SystemExit:\n    pass\n"
        f"print(json.dumps(sorted(h for h in {HEAVY!r} if h in sys.modules)), file=sys.stderr)\n"
    )
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    loaded = json.loads(r.stderr.strip().splitlines()[-1])
    assert loaded == [], f"`ko {' '.join(argv)}` loaded {loaded}"


def test_root_commands_have_panel_and_one_line_short_help():
    """Guardrail: every visible top-level entry in `ko --help` has a panel and crisp 1-line summary."""
    for item in [*cli.app.registered_commands, *cli.app.registered_groups]:
        if item.hidden:
            continue
        label = item.name or getattr(item.callback, "__name__", "?")
        assert item.rich_help_panel, f"top-level `{label}` is missing rich_help_panel"
        assert item.short_help, f"top-level `{label}` is missing short_help"
        assert "\n" not in item.short_help and len(item.short_help) <= 95, (
            f"top-level `{label}` short_help should stay one short line: {item.short_help!r}"
        )


def test_cli_literal_defaults_match_module_constants():
    """Guardrail: literal CLI option defaults (used to keep imports lazy) match their module constants."""
    import inspect

    from ko import arxiv, book, cli_web, exa, hf, hn, papers, polymarket, refs, tmdb, x

    def opt_default(fn, param: str):
        return inspect.signature(fn).parameters[param].default.default

    assert cli.REFS_JOBS == refs.DEFAULT_JOBS
    assert opt_default(cli_web.arxiv_search, "n") == arxiv.DEFAULT_MAX_RESULTS
    assert opt_default(cli_web.exa_search, "n") == exa.DEFAULT_MAX_RESULTS
    assert opt_default(cli_web.hf_top, "n") == hf.DEFAULT_TOP_N
    assert opt_default(cli_web.hf_search, "n") == hf.DEFAULT_SEARCH_N
    assert opt_default(cli_web.hf_models, "n") == hf.DEFAULT_SEARCH_N
    assert opt_default(cli_web.papers_search, "n") == papers.DEFAULT_N
    assert opt_default(cli_web.papers_cites, "n") == papers.DEFAULT_N
    assert opt_default(cli_web.papers_refs, "n") == papers.DEFAULT_N
    assert opt_default(cli_web.papers_similar, "n") == papers.DEFAULT_SIMILAR_N
    assert opt_default(cli_web.hn_top, "n") == hn.DEFAULT_TOP_N
    assert opt_default(cli_web.hn_search, "n") == hn.DEFAULT_SEARCH_N
    assert opt_default(cli_web.hn_item, "n") == hn.DEFAULT_MAX_COMMENTS
    assert opt_default(cli_web.x_search, "n") == x.DEFAULT_MAX_RESULTS
    assert opt_default(cli_web.x_search, "days") == x.DEFAULT_DAYS
    assert opt_default(cli_web.x_list, "n") == x.DEFAULT_LIST_N
    assert opt_default(cli_web.x_user, "n") == x.DEFAULT_MAX_RESULTS
    assert opt_default(cli_web.tv, "country") == tmdb.DEFAULT_COUNTRY
    assert opt_default(cli_web.movie, "country") == tmdb.DEFAULT_COUNTRY
    assert opt_default(cli_web.book, "n") == book.DEFAULT_REVIEWS
    assert opt_default(cli_web.polymarket_top, "n") == polymarket.DEFAULT_N


def test_route_arxiv_bare_id_and_url():
    assert cli._route(["arxiv", "2501.11120"]) == ["arxiv", "info", "2501.11120"]
    assert cli._route(["arxiv", "--json", "https://arxiv.org/abs/2501.11120v2"]) == [
        "arxiv",
        "info",
        "--json",
        "https://arxiv.org/abs/2501.11120v2",
    ]
    assert cli._route(["arxiv", "search", "pm2.5"]) == ["arxiv", "search", "pm2.5"]
    assert cli._route(["arxiv", "--help"]) == ["arxiv", "--help"]


def test_quick_fixes_refs_shorthand_hf_prefix_and_embedding_models(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from ko import hf, models, refs

    assert refs.normalize_url("sveltejs/kit") == "https://github.com/sveltejs/kit"
    assert refs.repo_name("sveltejs/kit") == "kit"

    # Bad URL must fail BEFORE creating refs_dir
    target = tmp_path / "never_created"
    monkeypatch.setenv("KO_REFS_DIR", str(target))
    r = CliRunner().invoke(cli.app, ["refs", "add", "bad:"])
    assert r.exit_code == 2 and not target.exists()

    # hf accepts arxiv: prefix and hf.co URLs
    assert hf.is_paper_ref("arxiv:2501.11120") is True
    assert hf.paper_id("https://hf.co/papers/2501.11120") == "2501.11120"

    # models.match prefers language models but falls back to embedding models when none match
    cat = [
        {"id": "google/gemini-4-argon", "name": "Gemini 4 Argon", "type": "language", "released": 200},
        {"id": "google/gemini-embedding-001", "name": "Gemini Embedding", "type": "embedding", "released": 300},
    ]
    assert models.match("gemini", cat)[0]["id"] == "google/gemini-4-argon"
    assert models.match("gemini embedding", cat)[0]["id"] == "google/gemini-embedding-001"
