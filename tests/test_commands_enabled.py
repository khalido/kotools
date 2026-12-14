"""`[commands] enabled` allowlist: config owner, CLI pruning, ko ai tool gating, help output."""

from __future__ import annotations

import os
import subprocess
import sys

import pytest
import typer
from pydantic_ai.tools import ToolDefinition

from ko import config
from ko.agents import _toolsets
from ko.cli import _prune_commands, app


def _with_config(monkeypatch, tmp_path, toml: str):
    (tmp_path / "config.toml").write_text(toml)
    monkeypatch.setenv("KO_CONFIG_DIR", str(tmp_path))
    config._data.cache_clear()


@pytest.fixture(autouse=True)
def _fresh_config():
    config._data.cache_clear()
    yield
    config._data.cache_clear()


# --- config owner ---


def test_no_section_enables_everything(monkeypatch, tmp_path):
    _with_config(monkeypatch, tmp_path, "[llm]\n")
    assert config.enabled_commands() is None
    assert config.command_enabled("gmail")


def test_allowlist_adds_always_on(monkeypatch, tmp_path):
    _with_config(monkeypatch, tmp_path, '[commands]\nenabled = ["hn", "fetch"]\n')
    assert config.enabled_commands() == {"hn", "fetch", "doctor", "logs"}
    assert config.command_enabled("hn") and config.command_enabled("doctor")
    assert not config.command_enabled("gmail")


def test_allowlist_must_be_a_list_of_names(monkeypatch, tmp_path):
    _with_config(monkeypatch, tmp_path, '[commands]\nenabled = "hn"\n')
    with pytest.raises(config.ConfigError, match="list of command names"):
        config.enabled_commands()


# --- CLI pruning, on a throwaway app (the real one is module-global) ---


def _toy() -> typer.Typer:
    root = typer.Typer()
    sub = typer.Typer()
    root.add_typer(sub, name="polymarket")
    root.add_typer(sub, name="odds", hidden=True)
    root.add_typer(typer.Typer(), name="gmail")

    def fetch():
        pass

    root.command("fetch")(fetch)
    root.command("webfetch", hidden=True)(fetch)
    root.command("doctor")(lambda: None)
    return root


def _names(root: typer.Typer) -> set[str]:
    return {c.name for c in root.registered_commands} | {g.name for g in root.registered_groups}


def test_prune_none_keeps_everything():
    root = _toy()
    _prune_commands(root, None)
    assert _names(root) == {"polymarket", "odds", "gmail", "fetch", "webfetch", "doctor"}


def test_prune_keeps_listed_and_their_aliases():
    root = _toy()
    _prune_commands(root, frozenset({"fetch", "polymarket", "doctor"}))
    assert _names(root) == {"fetch", "webfetch", "polymarket", "odds", "doctor"}


def test_prune_rejects_an_alias_in_place_of_its_command():
    with pytest.raises(config.ConfigError, match="odds → polymarket"):
        _prune_commands(_toy(), frozenset({"odds"}))


def test_empty_allowlist_keeps_only_always_on(monkeypatch, tmp_path):
    _with_config(monkeypatch, tmp_path, "[commands]\nenabled = []\n")
    root = _toy()
    _prune_commands(root, config.enabled_commands())
    assert _names(root) == {"doctor"}  # the toy has no `logs`


def test_prune_unknown_name_is_an_error():
    root = _toy()
    with pytest.raises(config.ConfigError, match="unknown command.*gmial.*Valid:"):
        _prune_commands(root, frozenset({"gmial"}))
    assert "gmail" in _names(root)  # nothing pruned on error


def test_every_allowlist_example_name_is_a_real_command():
    known = {c.name for c in app.registered_commands} | {g.name for g in app.registered_groups}
    assert {"hn", "hf", "arxiv", "papers", "fetch", "sum", "yt", "pkg"} | config.ALWAYS_ON <= known


# --- ko ai tools follow the same list ---


def test_every_gated_tool_maps_to_a_real_command():
    known = {c.name for c in app.registered_commands} | {g.name for g in app.registered_groups}
    for ts in (_toolsets.web, _toolsets.papers, _toolsets.news, _toolsets.ai_models, _toolsets.packages, _toolsets.tmdb):
        for name in ts.tools:
            assert _toolsets.TOOL_COMMAND.get(name) in known, f"{name}: add it to TOOL_COMMAND"


def test_gated_drops_tools_of_disabled_commands(monkeypatch, tmp_path):
    _with_config(monkeypatch, tmp_path, '[commands]\nenabled = ["hn"]\n')
    keep = _toolsets.gated(_toolsets.news).filter_func
    drop = _toolsets.gated(_toolsets.web).filter_func
    assert keep(None, ToolDefinition(name="hn_top"))
    assert not drop(None, ToolDefinition(name="exa_search"))


# --- real `ko --help` in a subprocess (pruning mutates the global app) ---


def _ko(tmp_path, toml: str | None, *args: str) -> subprocess.CompletedProcess:
    if toml is not None:
        (tmp_path / "config.toml").write_text(toml)
    env = {**os.environ, "KO_CONFIG_DIR": str(tmp_path), "KO_STATE_DIR": str(tmp_path / "state"), "COLUMNS": "200"}
    code = "import sys; from ko.cli import main; sys.argv[0] = 'ko'; main()"
    return subprocess.run([sys.executable, "-c", code, *args], capture_output=True, text=True, env=env, check=False)


def test_help_without_allowlist_lists_everything(tmp_path):
    out = _ko(tmp_path, None, "--help")
    assert out.returncode == 0
    assert "gmail" in out.stdout and "hn" in out.stdout


def test_help_with_allowlist_lists_only_those(tmp_path):
    toml = '[commands]\nenabled = ["hn", "fetch"]\n'
    out = _ko(tmp_path, toml, "--help")
    assert out.returncode == 0, out.stderr
    for name in ("hn", "fetch", "doctor", "logs"):
        assert f" {name} " in out.stdout
    for name in ("gmail", "tt", "drive", "exa", "ai"):
        assert f" {name} " not in out.stdout
    gone = _ko(tmp_path, toml, "gmail")  # turned off, not unknown: an agent mustn't take it for a typo
    assert gone.returncode == 1 and "ko gmail is turned off on this machine" in gone.stderr
    assert "lists doctor, fetch, hn, logs" in gone.stderr
    assert _ko(tmp_path, toml, "nosuch").returncode == 2  # a real typo is still Typer's


def test_unknown_allowlist_name_fails_at_startup(tmp_path):
    out = _ko(tmp_path, '[commands]\nenabled = ["hn", "gmial"]\n', "hn", "--help")
    assert out.returncode == 1
    assert "unknown command(s) gmial" in out.stderr


def test_a_real_run_offers_only_enabled_tools(monkeypatch, tmp_path):
    from pydantic_ai import Agent
    from pydantic_ai.messages import ModelResponse, TextPart
    from pydantic_ai.models.function import FunctionModel

    _with_config(monkeypatch, tmp_path, '[commands]\nenabled = ["hn"]\n')
    offered: set[str] = set()

    def model(messages, info):
        offered.update(t.name for t in info.function_tools)
        return ModelResponse(parts=[TextPart("done")])

    agent = Agent(FunctionModel(model), toolsets=[_toolsets.gated(_toolsets.web), _toolsets.gated(_toolsets.news)])
    agent.run_sync("hi")
    assert "hn_top" in offered and "exa_search" not in offered and "fetch_url" not in offered


def test_old_only_key_fails_loud(tmp_path, monkeypatch):
    (tmp_path / "config.toml").write_text('[commands]\nonly = ["hn"]\n')
    monkeypatch.setenv("KO_CONFIG_DIR", str(tmp_path))
    config._data.cache_clear()
    with pytest.raises(config.ConfigError, match="now \\[commands\\] enabled"):
        config.enabled_commands()
    config._data.cache_clear()
