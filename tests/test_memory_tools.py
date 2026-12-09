"""Offline tests for agents/_memory.py — per-agent markdown memory workspaces."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic_ai import ModelRetry

from ko.agents import _memory


@pytest.fixture
def dirs(monkeypatch, tmp_path: Path) -> Path:
    monkeypatch.setenv("KO_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("KO_CONFIG_DIR", str(tmp_path / "config"))
    (tmp_path / "config").mkdir()
    return tmp_path


def _tool(ts, name):
    """Fish a plain tool function back out of a FunctionToolset."""
    return ts.tools[name].function


# --- containment: agent's own dir, .md only ---


def test_note_escape_blocked(dirs) -> None:
    # the plain-name guard fires before containment ever needs to — same protection, earlier
    with pytest.raises(ModelRetry, match="plain name"):
        _memory._resolve_note("repo", "../research/memory.md")


def test_non_md_blocked(dirs) -> None:
    with pytest.raises(ModelRetry, match="markdown only"):
        _memory._resolve_note("repo", "script.py")


def test_agents_have_separate_dirs(dirs) -> None:
    assert _memory.memory_dir("repo") != _memory.memory_dir("research")


# --- tools: append, protected anchor, edit uniqueness ---


def test_append_and_read_roundtrip(dirs) -> None:
    ts = _memory.memory_toolset("repo")
    _tool(ts, "append_memory")("- learned a thing")
    _tool(ts, "append_memory")("- learned another")
    text = _tool(ts, "read_note")()
    assert text.splitlines() == ["- learned a thing", "- learned another"]


def test_write_note_refuses_memory_md(dirs) -> None:
    ts = _memory.memory_toolset("repo")
    with pytest.raises(ModelRetry, match="can't be overwritten"):
        _tool(ts, "write_note")("memory.md", "clobbered")


def test_write_note_creates_other_files(dirs) -> None:
    ts = _memory.memory_toolset("repo")
    _tool(ts, "write_note")("svelte-notes.md", "# svelte\nstuff")
    assert "svelte" in _tool(ts, "read_note")("svelte-notes.md")


def test_edit_note_uniqueness_guard(dirs) -> None:
    ts = _memory.memory_toolset("repo")
    _tool(ts, "append_memory")("- alpha seen 2026-07-01\n- alpha seen 2026-07-02")
    with pytest.raises(ModelRetry, match="occurs 2 times"):
        _tool(ts, "edit_note")("alpha seen", "beta")
    with pytest.raises(ModelRetry, match="not found"):
        _tool(ts, "edit_note")("gamma", "beta")
    _tool(ts, "edit_note")("alpha seen 2026-07-01", "alpha seen 2026-07-03")
    assert "2026-07-03" in _tool(ts, "read_note")()


def test_edit_note_empty_new_string_deletes(dirs) -> None:
    ts = _memory.memory_toolset("repo")
    _tool(ts, "append_memory")("- stale entry")
    _tool(ts, "edit_note")("- stale entry", "")
    assert "stale" not in _tool(ts, "read_note")()


# --- pin-aware head truncation ---


def test_head_under_budget_untouched(dirs) -> None:
    assert _memory._head("a\nb", budget=10) == "a\nb"


def test_head_keeps_pin_and_newest_tail(dirs) -> None:
    pinned = ["foundation 1", _memory.PIN_MARKER]
    tail = [f"entry {i}" for i in range(20)]
    out = _memory._head("\n".join(pinned + tail), budget=10)
    lines = out.splitlines()
    assert lines[0] == "foundation 1"  # pin always survives
    assert lines[-1] == "entry 19"  # newest tail kept
    assert "entry 0" not in out  # oldest tail dropped
    assert "older lines truncated" in out


# --- injection block ---


def test_instructions_block_lists_other_notes(dirs) -> None:
    ts = _memory.memory_toolset("repo")
    _tool(ts, "append_memory")("- remembered")
    _tool(ts, "write_note")("extras.md", "x")
    block = _memory.instructions_block("repo")
    assert "- remembered" in block
    assert "extras.md" in block and "read_note" in block


def test_instructions_block_includes_shared(dirs) -> None:
    _memory.shared_file().write_text("Ko prefers tight summaries.")
    block = _memory.instructions_block("research")
    assert "Shared memory" in block and "tight summaries" in block
    assert "(empty — you have not saved anything yet)" in block


# --- Fable-review fix pass: case bypass, subdirs, symlinks, keep=0 branch ---


def test_write_note_anchor_case_insensitive(dirs) -> None:
    ts = _memory.memory_toolset("repo")
    _tool(ts, "append_memory")("- precious")
    with pytest.raises(ModelRetry, match="can't be overwritten"):
        _tool(ts, "write_note")(
            "MEMORY.MD", "clobbered"
        )  # APFS: same file as memory.md
    assert "precious" in _tool(ts, "read_note")()


def test_subdir_names_rejected_cleanly(dirs) -> None:
    with pytest.raises(ModelRetry, match="plain name"):
        _memory._resolve_note("repo", "sub/notes.md")
    with pytest.raises(ModelRetry, match="plain name"):
        _memory._resolve_note("repo", "/etc/x.md")


def test_symlink_escape_blocked(dirs, tmp_path) -> None:
    outside = tmp_path / "outside.md"
    outside.write_text("secret")
    (_memory.memory_dir("repo") / "sneaky.md").symlink_to(outside)
    with pytest.raises(ModelRetry, match="outside"):
        _memory._resolve_note("repo", "sneaky.md")


def test_head_budget_smaller_than_pin(dirs) -> None:
    pinned = [f"pin {i}" for i in range(8)] + [_memory.PIN_MARKER]
    tail = [f"entry {i}" for i in range(5)]
    out = _memory._head("\n".join(pinned + tail), budget=3)
    assert "pin 0" in out and _memory.PIN_MARKER in out  # all pins survive
    assert "entry" not in out.replace("older lines", "")  # whole tail dropped
    assert "…5 older lines truncated" in out


def test_head_pin_on_last_line_no_noise_marker(dirs) -> None:
    lines = [f"pin {i}" for i in range(250)] + [_memory.PIN_MARKER]
    out = _memory._head("\n".join(lines), budget=200)
    assert "truncated" not in out  # nothing droppable — no [+0] noise


def test_memory_dir_rejects_path_tricks(dirs) -> None:
    with pytest.raises(ValueError):
        _memory.memory_dir("../escape")


# --- the default agent assembles everything (offline shape check) ---


def test_ai_agent_has_all_toolsets(dirs) -> None:
    from ko.agents import ai

    names = set()
    for ts in ai.agent.toolsets:
        names.update(getattr(getattr(ts, "wrapped", ts), "tools", {}).keys())  # gated() wraps
    # one representative tool per toolset, plus memory
    for expected in (
        "exa_search",
        "papers_search",
        "hn_top",
        "tv_lookup",
        "grep",
        "append_memory",
    ):
        assert expected in names, f"missing {expected}"
    assert ai._LIMITS.request_limit == 30


def test_ai_loads_a_bundle_on_demand_and_keeps_it_on_resume(dirs, monkeypatch) -> None:
    """The research/code/watch how-tos stay out of the prompt until the model loads one;
    a resumed session keeps what it loaded (pydantic-ai rebuilds it from the history)."""
    from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart
    from pydantic_ai.models.function import FunctionModel

    from ko.agents import ai

    monkeypatch.setattr(ai, "refs_overview_head", lambda: "MAP-SENTINEL")
    seen = []

    def fn(messages, info):
        seen.append(repr(messages))
        if len(seen) == 1:
            return ModelResponse(parts=[ToolCallPart("load_capability", {"id": "code"})])
        return ModelResponse(parts=[TextPart("done")])

    first = ai.agent.run_sync("how does x work", model=FunctionModel(fn))
    assert "- code:" in seen[0] and "MAP-SENTINEL" not in seen[0]  # listed, not loaded
    assert "MAP-SENTINEL" in seen[1]  # read at load time
    ai.agent.run_sync("and y?", model=FunctionModel(fn), message_history=first.all_messages())
    assert "MAP-SENTINEL" in seen[2]


# --- shared agent preamble (_shared.preamble) ---


def test_preamble_has_date_framing_and_brevity(monkeypatch):
    from datetime import datetime

    from ko.agents import _shared

    monkeypatch.setattr(_shared.config, "get", lambda *a, **k: "Australia/Sydney")
    p = _shared.preamble()
    assert str(datetime.now().year) in p  # date is computed, not hardcoded
    assert "ko agent" in p  # what kind of agent they are
    assert "concise" in p  # brevity guidance
    assert "cite" in p


def test_preamble_falls_back_on_bad_timezone(monkeypatch):
    from ko.agents import _shared

    monkeypatch.setattr(_shared.config, "get", lambda *a, **k: "Not/AZone")
    p = _shared.preamble()  # must not raise — bad tz degrades to naive local date
    assert p.startswith("Today is ")


def test_ai_injects_the_preamble():
    """ko ai registers _shared.preamble as a dynamic instruction (pydantic-ai 2.36+ wraps
    entries in SourcedInstruction, callables inside .instruction)."""
    from ko.agents import ai

    names = [getattr(getattr(i, "instruction", i), "__name__", "") for i in ai.agent._instructions]
    assert "_context" in names


def test_a_huge_tool_result_is_spilled_not_resent(tmp_path, monkeypatch) -> None:
    """A whole paper (200k chars) reaches the model as a preview + handle, and the next
    request carries that, not the paper; read_tool_result reads the rest back."""
    from pydantic_ai import Agent
    from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart
    from pydantic_ai.models.function import FunctionModel
    from pydantic_ai_harness.tool_output_limits import LocalFileOverflowStore

    from ko.agents import ai

    monkeypatch.setattr(ai.output_limits, "_store", LocalFileOverflowStore(base_dir=tmp_path))
    sizes, tools = [], []

    def fn(messages, info):
        sizes.append(len(repr(messages)))
        tools.append({t.name for t in info.function_tools})
        if len(sizes) == 1:
            return ModelResponse(parts=[ToolCallPart("paper", {})])
        return ModelResponse(parts=[TextPart("done")])

    agent = Agent(FunctionModel(fn), capabilities=[ai.output_limits])

    @agent.tool_plain
    def paper() -> str:
        """A whole paper."""
        return "word " * 40_000

    agent.run_sync("read it")
    assert sizes[1] - sizes[0] < 30_000  # the 200k payload didn't ride along
    assert "read_tool_result" in tools[1]
    assert any(tmp_path.rglob("*"))  # the full text is on disk
