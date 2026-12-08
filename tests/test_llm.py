"""Offline tests for ko.llm — no model calls (plus one live smoke test, skipped without a key)."""

import json
import os

import pytest
from typer.testing import CliRunner

from ko import llm, models
from ko.cli import app

runner = CliRunner()


def test_default_model_env_override(monkeypatch):
    monkeypatch.setenv("KO_DEFAULT_MODEL", "openrouter:anthropic/claude-sonnet-4")
    assert llm.default_model() == "openrouter:anthropic/claude-sonnet-4"
    monkeypatch.delenv("KO_DEFAULT_MODEL")
    assert llm.default_model() == models.TIERS["basic"]


def test_available_models_filters_by_env_keys(monkeypatch):
    for var in set(models.PROVIDER_KEYS.values()):
        monkeypatch.delenv(var, raising=False)
    assert models.available_models() == []
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    names = models.available_models()
    assert names and all(m.startswith("google:") for m in names)
    assert models.available_models("google:gemini")  # prefix filtering works


def test_openrouter_cache_surfaces_only_with_key(monkeypatch, tmp_path):
    monkeypatch.setenv("KO_CACHE_DIR", str(tmp_path))
    for var in set(models.PROVIDER_KEYS.values()):
        monkeypatch.delenv(var, raising=False)
    assert models.cached_models("openrouter") == []  # no cache yet
    (tmp_path / "openrouter_models.json").write_text(
        '{"models": ["openrouter:anthropic/claude-sonnet-4", "openrouter:openai/gpt-5"]}'
    )
    assert len(models.cached_models("openrouter")) == 2
    # cached catalog is hidden until OPENROUTER_API_KEY is set
    assert not any(m.startswith("openrouter:") for m in models.available_models())
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    assert models.available_models("openrouter:") == [
        "openrouter:anthropic/claude-sonnet-4",
        "openrouter:openai/gpt-5",
    ]


def test_refresh_openrouter_noop_without_key(monkeypatch, tmp_path):
    monkeypatch.setenv("KO_CACHE_DIR", str(tmp_path))
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    assert models.refresh_catalog("openrouter") == []  # no key → no network, no cache
    assert not (tmp_path / "openrouter_models.json").exists()


def test_refresh_force_bypasses_ttl(monkeypatch, tmp_path):
    import httpx2 as httpx

    monkeypatch.setenv("KO_CACHE_DIR", str(tmp_path))
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    (tmp_path / "openrouter_models.json").write_text('{"models": ["openrouter:old/model"]}')

    calls = {"n": 0}

    class FakeResp:
        def json(self):
            return {"data": [{"id": "new/model"}]}

    def fake_get(url, timeout=0):
        calls["n"] += 1
        return FakeResp()

    monkeypatch.setattr(httpx, "get", fake_get)

    # fresh cache → no fetch without force
    assert models.refresh_catalog("openrouter") == ["openrouter:old/model"]
    assert calls["n"] == 0
    # force re-fetches despite a fresh cache
    assert models.refresh_catalog("openrouter", force=True) == ["openrouter:new/model"]
    assert calls["n"] == 1


def test_refresh_records_network_failure(monkeypatch, tmp_path):
    import httpx2 as httpx

    monkeypatch.setenv("KO_CACHE_DIR", str(tmp_path))
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    (tmp_path / "openrouter_models.json").write_text('{"models": ["openrouter:old/model"]}')

    def boom(url, timeout=0):
        raise httpx.ConnectError("no network")

    monkeypatch.setattr(httpx, "get", boom)
    # a forced refresh that can't reach OpenRouter serves the old cache and records the miss,
    # instead of looking identical to a success (the real item-3 defect: silent failure)
    assert models.refresh_catalog("openrouter", force=True) == ["openrouter:old/model"]
    assert models.last_refresh_hit_network is False


def test_cache_age_none_when_missing(monkeypatch, tmp_path):
    monkeypatch.setenv("KO_CACHE_DIR", str(tmp_path))
    assert models.catalog_age("openrouter") is None


def test_models_cli_warns_when_stale(monkeypatch, tmp_path):
    import os as _os
    import time as _time

    monkeypatch.setenv("KO_CACHE_DIR", str(tmp_path))
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    cache = tmp_path / "openrouter_models.json"
    cache.write_text('{"models": ["openrouter:x/y"]}')
    old = _time.time() - 10 * 86400  # 10 days ago — past the 7-day staleness threshold
    _os.utime(cache, (old, old))
    # within-TTL check would refetch a >TTL cache; keep it offline so it falls back to cache
    monkeypatch.setattr(models, "refresh_catalogs", lambda *a, **k: None)
    r = runner.invoke(app, ["models"])
    assert r.exit_code == 0
    assert "cached 10 days ago" in r.stderr
    assert "ko models --refresh" in r.stderr


# --- -f/--file: attach files/URLs as input (the opencode/simonw-llm convention) ---


@pytest.fixture
def fake_run(monkeypatch):
    calls = []

    def _run(prompt, stdin=None, model=None, system=None, schema=None, attachments=None, unwrap_items=False):
        calls.append(
            {
                "prompt": prompt,
                "stdin": stdin,
                "model": model,
                "schema": schema,
                "attachments": attachments,
                "unwrap_items": unwrap_items,
            }
        )
        return "OK"

    monkeypatch.setattr(llm, "run", _run)
    monkeypatch.setattr(llm, "last_cost", None)
    return calls


def test_llm_file_flag_prepends_content(fake_run, tmp_path):
    a = tmp_path / "a.md"
    a.write_text("ALPHA CONTENT")
    b = tmp_path / "b.md"
    b.write_text("BETA CONTENT")
    r = runner.invoke(app, ["llm", "-f", str(a), "-f", str(b), "compare"], input="PIPED")
    assert r.exit_code == 0
    stdin = fake_run[0]["stdin"]
    # fragments in flag order, piped stdin last — long inputs first, question last
    assert stdin.index("ALPHA") < stdin.index("BETA") < stdin.index("PIPED")
    assert f"file:{a.name}" in r.stderr  # dispatch line per attachment


def test_llm_file_flag_missing_file_is_fatal(fake_run, tmp_path):
    r = runner.invoke(app, ["llm", "-f", str(tmp_path / "nope.xyz"), "go"])
    assert r.exit_code != 0 and not fake_run  # no model call with half the context missing


def test_llm_image_attaches_as_binary(fake_run, tmp_path):
    from pydantic_ai import BinaryContent

    img = tmp_path / "chart.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\nfakebytes")
    txt = tmp_path / "notes.md"
    txt.write_text("TEXT CONTEXT")
    r = runner.invoke(app, ["llm", "-f", str(img), "-f", str(txt), "what does this say?"])
    assert r.exit_code == 0
    call = fake_run[0]
    # the image rides as a multimodal part, the .md stays on the text path
    assert len(call["attachments"]) == 1
    att = call["attachments"][0]
    assert isinstance(att, BinaryContent) and att.media_type == "image/png"
    assert "TEXT CONTEXT" in call["stdin"] and "PNG" not in call["stdin"]
    assert "image/png:chart.png" in r.stderr  # dispatch line shows what attached, as what


def test_llm_missing_image_is_fatal(fake_run, tmp_path):
    r = runner.invoke(app, ["llm", "-f", str(tmp_path / "nope.png"), "describe"])
    assert r.exit_code != 0 and not fake_run


# --- -x/--extract: first fenced code block only ---


def test_extract_first_fence(fake_run, monkeypatch):
    monkeypatch.setattr(
        llm, "run", lambda *a, **k: "Sure:\n```python\nprint(1)\n```\nAnd more prose."
    )
    r = runner.invoke(app, ["llm", "-x", "write it"])
    assert r.stdout == "print(1)\n"  # fence body only — pipe-clean


def test_extract_no_fence_passes_through(fake_run, monkeypatch):
    monkeypatch.setattr(llm, "run", lambda *a, **k: "just prose")
    r = runner.invoke(app, ["llm", "-x", "write it"])
    assert r.stdout == "just prose\n"


# --- --schema: JSON Schema constrained output --------------------------------


def test_load_schema_rejects_bad_json(tmp_path):
    f = tmp_path / "s.json"
    f.write_text("{not json")
    with pytest.raises(ValueError, match="not valid JSON"):
        llm.load_schema(f)


def test_load_schema_rejects_non_object_schema(tmp_path):
    f = tmp_path / "s.json"
    f.write_text('{"type": "string"}')  # a valid JSON object, but not an *object* schema
    with pytest.raises(ValueError):
        llm.load_schema(f)


def test_load_schema_accepts_object_schema(tmp_path):
    f = tmp_path / "s.json"
    schema = {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}
    f.write_text(json.dumps(schema))
    assert llm.load_schema(f) == schema


def test_cli_schema_bad_file_exits_2(tmp_path):
    f = tmp_path / "s.json"
    f.write_text('["a list is not an object schema"]')
    r = runner.invoke(app, ["llm", "--schema", str(f), "extract"])
    assert r.exit_code == 2  # usage error, before any model call


def test_parse_schema_dsl_single_and_multi_and_inline_json(tmp_path):
    obj, multi = llm.parse_schema("name, age int, score float, ok bool, bio: one-line summary")
    assert multi is False
    assert obj == {
        "type": "object",
        "properties": {
            "name": {"type": "string"},
            "age": {"type": "integer"},
            "score": {"type": "number"},
            "ok": {"type": "boolean"},
            "bio": {"type": "string", "description": "one-line summary"},
        },
        "required": ["name", "age", "score", "ok", "bio"],
    }

    wrapped, multi2 = llm.parse_schema("[title, mins int: talk length]")
    assert multi2 is True
    assert wrapped["properties"]["items"]["type"] == "array"
    assert wrapped["properties"]["items"]["items"]["properties"]["mins"] == {
        "type": "integer",
        "description": "talk length",
    }

    inline, multi3 = llm.parse_schema('{"type": "object", "properties": {"x": {"type": "string"}}}')
    assert multi3 is False and inline["properties"]["x"]["type"] == "string"

    # Multiline DSL keeps commas inside descriptions instead of splitting them into fields
    ml, multi4 = llm.parse_schema("title: talk title\nbio: name, role")
    assert multi4 is False
    assert list(ml["properties"]) == ["title", "bio"]
    assert ml["properties"]["bio"]["description"] == "name, role"

    # Missing .json path fails loud as a missing file, never parsed as a DSL field
    with pytest.raises(ValueError, match="cannot read file"):
        llm.parse_schema(str(tmp_path / "missing.json"))
    for bad in ("", "[]", "age number", "a, a", "bad-name int", "a b c"):
        with pytest.raises(ValueError):
            llm.parse_schema(bad)


def test_cli_schema_dsl_passes_unwrap_items(fake_run):
    r = runner.invoke(app, ["llm", "--schema", "[title, score int]", "extract"])
    assert r.exit_code == 0
    assert fake_run[0]["unwrap_items"] is True
    assert fake_run[0]["schema"]["properties"]["items"]["type"] == "array"


def test_llm_run_unwraps_items_array(monkeypatch):
    class _Res:
        output = {"items": [{"title": "Talk A", "score": 9}]}

        def all_messages(self):
            return []

    class _Agent:
        def __init__(self, *a, **k):
            pass

        def run_sync(self, *a, **k):
            return _Res()

    import pydantic_ai

    monkeypatch.setattr(pydantic_ai, "Agent", _Agent)
    schema, multi = llm.parse_schema("[title, score int]")
    out = llm.run("extract", model="test", schema=schema, unwrap_items=multi)
    assert out == '[{"title":"Talk A","score":9}]'


def test_decide_each_with_json_file_stays_untagged(monkeypatch, tmp_path):
    """Regression: `_inputs` must only add `<input source=...>` tags for `ko llm`, never `ko decide`."""
    rows_file = tmp_path / "rows.json"
    rows_file.write_text(json.dumps([{"id": 1, "text": "hello"}]))
    seen = []

    def fake_decide_each(question, items, **kw):
        seen.extend(items)
        return [
            llm.Decision(kind="yes_no", answer=0.9, probabilities={"yes": 0.9, "no": 0.1}, confidence=0.9, level=None, model="jev")
            for _ in items
        ]

    monkeypatch.setattr(llm, "decide_each", fake_decide_each)
    monkeypatch.setattr(llm, "last_cost", None)
    monkeypatch.setattr(llm, "last_fallbacks", [])
    r = runner.invoke(app, ["decide", "--each", "-f", str(rows_file), "--json", "is it a greeting?"])
    assert r.exit_code == 0, r.output
    data = json.loads(r.stdout)
    assert len(data) == 1 and data[0]["row"]["id"] == 1 and len(seen) == 1


def test_llm_source_tagged_inputs_and_directory_walking(fake_run, tmp_path, monkeypatch):
    a = tmp_path / "a.py"
    a.write_text("print('A')\n")
    sub = tmp_path / "pkg"
    sub.mkdir()
    (sub / "one.py").write_text("x = 1\n")
    (sub / ".hidden").write_text("secret\n")
    (sub / "__pycache__").mkdir()
    (sub / "__pycache__" / "one.pyc").write_bytes(b"\x00\xff\xfe")
    (sub / "bin.dat").write_bytes(b"\x80\x81\x82")

    r = runner.invoke(app, ["llm", "-f", str(a), "-f", str(sub), "review"], input="PIPED")
    assert r.exit_code == 0, r.output
    stdin = fake_run[0]["stdin"]
    assert '<input source="file:a.py">\nprint(\'A\')\n\n</input>' in stdin
    assert '<input source="dir:pkg (1 files, 1 skipped)">' in stdin
    assert '<file path="one.py">\nx = 1\n\n</file>' in stdin
    assert "secret" not in stdin
    assert '<input source="stdin">\nPIPED\n</input>' in stdin

    # `-f .` resolves to the folder's real name, not blank `dir: `
    monkeypatch.chdir(sub)
    r_dot = runner.invoke(app, ["llm", "-f", ".", "review"])
    assert r_dot.exit_code == 0, r_dot.output
    assert '<input source="dir:pkg (1 files, 1 skipped)">' in fake_run[-1]["stdin"]


def test_models_fuzzy_resolve_picks_newest_and_honors_aliases(monkeypatch, tmp_path, capsys):
    from ko import config

    monkeypatch.setenv("KO_CACHE_DIR", str(tmp_path))
    monkeypatch.setenv("VERCEL_AI_GATEWAY_API_KEY", "vck_test")
    entries = [
        {"id": "zai/glm-5.2", "name": "GLM 5.2", "type": "language", "released": 100},
        {"id": "zai/glm-5.3", "name": "GLM 5.3", "type": "language", "released": 200},
        {"id": "zai/glm-5.3-flash", "name": "GLM 5.3 Flash", "type": "language", "released": 190},
        {"id": "anthropic/claude-sonnet-5.5", "name": "Claude Sonnet 5.5", "type": "language", "released": 300},
    ]
    (tmp_path / "vercel_models.json").write_text(json.dumps({"models": [], "entries": entries}))
    monkeypatch.setattr(models, "refresh_catalog", lambda *a, **k: [])

    # Newest GLM wins; more specific query narrows it
    assert models.resolve_name("glm") == "vercel:zai/glm-5.3"
    assert "glm → zai/glm-5.3" in capsys.readouterr().err
    assert models.resolve_name("glm flash") == "vercel:zai/glm-5.3-flash"
    assert models.resolve_name("sonnet 5.5") == "vercel:anthropic/claude-sonnet-5.5"
    assert models.resolve_name("test") == "test"
    assert models.resolve_name("openrouter:x/y") == "openrouter:x/y"

    # Empty, punctuation-only, or unknown queries must fail loud (never match newest model)
    for bad in ("", "   ", "---", "definitely-not-a-model"):
        with pytest.raises(LookupError, match="no gateway model matches"):
            models.resolve_name(bad)

    # [llm.aliases] overrides fuzzy matching; 1-cycle and 2-cycle aliases both fail loud
    monkeypatch.setattr(
        config,
        "get",
        lambda sec, key=None: {"fast": "glm flash", "loop": "loop", "a": "b", "b": "a"}
        if (sec, key) == ("llm", "aliases")
        else None,
    )
    assert models.resolve_name("fast") == "vercel:zai/glm-5.3-flash"
    with pytest.raises(config.ConfigError, match="circular"):
        models.resolve_name("loop")
    with pytest.raises(config.ConfigError, match="circular"):
        models.resolve_name("a")


@pytest.mark.skipif(
    not os.environ.get("VERCEL_AI_GATEWAY_API_KEY"),
    reason="VERCEL_AI_GATEWAY_API_KEY not set; skipping live --schema smoke test",
)
def test_cli_schema_live_smoke(tmp_path):
    # tiny live call on the basic tier: a one-field object schema → valid JSON on stdout
    f = tmp_path / "s.json"
    f.write_text(
        json.dumps(
            {"type": "object", "properties": {"answer": {"type": "string"}}, "required": ["answer"]}
        )
    )
    r = runner.invoke(app, ["llm", "--schema", str(f), "Return the word hello in the answer field"])
    assert r.exit_code == 0
    obj = json.loads(r.stdout)  # stdout is valid JSON matching the schema
    assert "answer" in obj and isinstance(obj["answer"], str)


def test_extract_unclosed_fence_drops_the_opener(fake_run, monkeypatch):
    # A truncated reply leaves the fence unclosed — -x must not pipe the ```python opener.
    monkeypatch.setattr(llm, "run", lambda *a, **k: "Sure:\n```python\nprint(1)\n")
    r = runner.invoke(app, ["llm", "-x", "write it"])
    assert r.stdout == "print(1)\n"


def test_media_type_ignores_query_and_fragment_and_routes_svg_to_text():
    from ko.cli_ai import _media_type

    assert _media_type("photo.png#frag") == "image/png"
    assert _media_type("https://x.com/a.jpg?w=200") == "image/jpeg"
    assert _media_type("diagram.svg") is None  # SVG is text — the free text path takes it
    assert _media_type("report.pdf") is None  # PDFs deliberately stay on the text path


def test_llm_non_utf8_text_file_is_runtime_error_not_usage(fake_run, tmp_path):
    bad = tmp_path / "latin1.txt"
    bad.write_bytes("café".encode("latin-1"))
    r = runner.invoke(app, ["llm", "-f", str(bad), "go"])
    assert r.exit_code == 1 and not fake_run  # a read failure is 1; 2 is for usage errors
    assert "latin1.txt" in r.stderr  # the codec message alone doesn't name the file


def test_input_goes_before_the_prompt(monkeypatch):
    """simonw-llm's fragment convention, and what the -f help promises: documents first
    (stable prefix, cache-friendly), question last. This was documented-but-wrong once."""
    monkeypatch.setenv("VERCEL_AI_GATEWAY_API_KEY", "vck_test")  # resolve() checks it; no call is made
    seen = {}

    def _run_sync(user_prompt, **kw):
        seen["prompt"] = user_prompt
        raise SystemExit  # stop before any provider work

    class _Agent:
        def __init__(self, *a, **k):
            pass

        run_sync = staticmethod(_run_sync)

    import pydantic_ai

    monkeypatch.setattr(pydantic_ai, "Agent", _Agent)  # llm imports it lazily, inside run()
    monkeypatch.setattr(llm, "_default_agent", lambda: _Agent())
    with pytest.raises(SystemExit):
        llm.run("MY QUESTION", stdin="DOC TEXT")
    assert seen["prompt"].index("DOC TEXT") < seen["prompt"].index("MY QUESTION")
    assert seen["prompt"].startswith("<input>")


def test_llm_svg_reaches_the_model_as_text(fake_run, tmp_path):
    """Regression: routing .svg off the multimodal path must not drop it — liteparse returns
    '' for SVG, and an empty part is filtered out, so it would vanish before the call."""
    svg = tmp_path / "diagram.svg"
    svg.write_text('<svg xmlns="http://www.w3.org/2000/svg"><text>HELLO SVG</text></svg>')
    r = runner.invoke(app, ["llm", "-f", str(svg), "explain"])
    assert r.exit_code == 0
    call = fake_run[0]
    assert not call["attachments"] and "HELLO SVG" in call["stdin"]


def test_llm_media_url_serving_html_fails_loud(fake_run, monkeypatch):
    """A .png URL behind a login wall returns text/html — attaching that as an image sends
    the model garbage, so it must be an error, not a silent bad attachment."""
    import httpx2 as httpx

    class _Resp:
        headers = {"content-type": "text/html; charset=utf-8"}
        content = b"<html>login</html>"

        def raise_for_status(self):
            pass

    monkeypatch.setattr(httpx, "get", lambda *a, **k: _Resp())
    r = runner.invoke(app, ["llm", "-f", "https://x.com/chart.png", "describe"])
    assert r.exit_code != 0 and not fake_run
    assert "text/html" in r.stderr


def test_a_response_cut_short_raises_instead_of_passing_as_an_answer():
    """Gemini via OpenRouter returned half a page with finish_reason "error" and 0 usage; ko
    printed it and exited 0. Partial output must never pass as the answer."""
    import pytest
    from pydantic_ai.messages import ModelResponse, TextPart

    def resp(reason):
        return ModelResponse(
            parts=[TextPart("half a sente")], finish_reason=reason,
            provider_details={"downstream_provider": "Google"},
        )

    with pytest.raises(llm.TruncatedOutput, match=r"provider errored mid-answer \(upstream: Google\)"):
        llm.raise_if_cut_short([resp("error")], "openrouter:google/gemini-3-flash-preview")
    with pytest.raises(llm.TruncatedOutput, match="output-token limit"):
        llm.raise_if_cut_short([resp("length")], "m")
    llm.raise_if_cut_short([resp("stop")], "m")  # a finished answer passes


# --- decision models (`-m jev`, --choice, --score) ---


def test_parse_options_names_and_meanings():
    assert llm.parse_options("reply=needs an answer, read ,archive", kind="choice") == [
        ("reply", "needs an answer"), ("read", ""), ("archive", ""),
    ]


@pytest.mark.parametrize(
    ("spec", "kind"),
    [("a", "choice"), ("a,a", "choice"), ("a,,b", "choice"), (",".join("abcdefghijk"), "score")],
)
def test_parse_options_rejects_before_any_call(spec, kind):
    with pytest.raises(ValueError):
        llm.parse_options(spec, kind=kind)


def test_is_decision_model():
    assert llm.is_decision_model("jev")
    assert llm.is_decision_model("typesafe:jev-1.13")
    assert llm.is_decision_model("openai-decisions:gpt-6-luna")
    assert not llm.is_decision_model("openrouter:openai/gpt-6-luna")
    assert not llm.is_decision_model(None)


def test_jev_goes_through_openrouter_unless_typesafe_key(monkeypatch):
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    m = models.resolve("jev")
    assert m.model_name == "jev-latest"
    assert m.provider.base_url == "https://openrouter.ai/api"
    assert models.resolve("openrouter:x/y") == "openrouter:x/y"


def test_gateway_model_sends_host_order_only_for_listed_models(monkeypatch):
    monkeypatch.setenv("VERCEL_AI_GATEWAY_API_KEY", "vck_test")
    models._gateway_model.cache_clear()
    m = models.resolve("vercel:zai/glm-5.3-flash")
    gateway = m.settings["extra_body"]["providerOptions"]["gateway"]
    assert gateway == {"order": list(models.MODELS["zai/glm-5.3-flash"].hosts), "has": ["!quantization:fp4"]}
    assert m.provider.base_url == "https://ai-gateway.vercel.sh/v1"
    assert models.resolve("vercel:openai/gpt-6-luna").settings is None  # gateway defaults


def test_gateway_model_without_key_names_the_fix(monkeypatch):
    from ko.config import MissingKeyError

    monkeypatch.delenv("VERCEL_AI_GATEWAY_API_KEY", raising=False)
    models._gateway_model.cache_clear()
    with pytest.raises(MissingKeyError, match="vercel ai-gateway api-keys create"):
        models.resolve("vercel:zai/glm-5.3-flash")


def test_gateway_cost_estimate_from_cached_catalog(monkeypatch, tmp_path):
    from pydantic_ai.messages import ModelResponse, TextPart
    from pydantic_ai.usage import RequestUsage

    monkeypatch.setenv("KO_CACHE_DIR", str(tmp_path))
    (tmp_path / "vercel_models.json").write_text(
        '{"models": [], "prices": {"zai/glm-5.3-flash": {"input": "0.00000015", "output": "0.0000005"}}}'
    )
    resp = ModelResponse(
        parts=[TextPart("ok")],
        usage=RequestUsage(input_tokens=1_000_000, output_tokens=1_000_000),
        model_name="zai/glm-5.3-flash",
        provider_name="vercel",
    )
    c = llm.run_cost([resp])
    assert c.source == "estimate"
    assert c.usd == pytest.approx(0.65)
    assert "~$0.6500" in c.note


@pytest.mark.parametrize(
    ("args", "stdin", "msg"),
    [
        (["decide", "q"], "", "nothing to decide on"),
        (["decide", "q", "--choice", "a,b", "--score", "x,y"], "t", "pick one"),
        (["decide", "q", "--tags", "a", "--score", "x,y"], "t", "pick one"),
        (["decide", "q", "--score", "only"], "t", "2 to 10"),
        (["decide", "q", "--choice", "read=read it, take notes,skip"], "t", "single words"),
        (["llm", "-m", "jev", "q"], "t", "ko decide"),
    ],
)
def test_decision_usage_errors_cost_nothing(monkeypatch, args, stdin, msg):
    monkeypatch.setattr(llm, "decide", lambda *a, **k: pytest.fail("spent a call"))
    r = runner.invoke(app, args, input=stdin)
    assert r.exit_code == 2 and msg in r.output


class _FakeResult:
    """What decide() reads off an agent run: output, response.provider_details, model name."""

    def __init__(self, output, details):
        self.output = output
        self.response = type("R", (), {"provider_details": details, "model_name": "typesafe/jev-test"})()

    def all_messages(self):
        return []


@pytest.mark.parametrize(
    ("kwargs", "output", "details", "want"),
    [
        ({}, 0.97, {"confidence": {}, "probabilities": {}, "scores": {}}, ("yes_no", 0.97, {}, None, None)),
        (
            {"choice": [("read", ""), ("archive", "")]},
            "read",
            {"confidence": {"response": 0.77}, "probabilities": {"response": {"read": 0.88, "archive": 0.12}}},
            ("choice", "read", {"read": 0.88, "archive": 0.12}, 0.77, None),
        ),
        (
            {"score": [("skip", ""), ("skim", ""), ("read", "")]},
            {"level": 1},
            {"confidence": {"level": 0.75}, "probabilities": {"level": {"0": 0.1, "1": 0.8, "2": 0.1}}, "scores": {"level": 1.024}},
            ("score", 1.02, {"0": 0.1, "1": 0.8, "2": 0.1}, 0.75, "skim"),
        ),
        (
            {"tags": [("coding", ""), ("cooking", "")]},
            {"tags": ["coding"]},
            {"confidence": {"tags": 0.4}, "probabilities": {"tags": {"coding": 0.97, "cooking": 0.01}}},
            ("tags", ["coding"], {"coding": 0.97, "cooking": 0.01}, 0.4, None),
        ),
    ],
)
def test_decide_reads_provider_details(monkeypatch, kwargs, output, details, want):
    import pydantic_ai

    monkeypatch.setattr(pydantic_ai.Agent, "run_sync", lambda self, text: _FakeResult(output, details))
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    d = llm.decide("q?", "text", model="jev", **kwargs)
    assert (d.kind, d.answer, d.probabilities, d.confidence, d.level) == want
    assert d.model == "typesafe/jev-test"


def test_run_refuses_prose_from_a_decision_model():
    with pytest.raises(ValueError, match="ko decide"):
        llm.run("summarize", stdin="x", model="jev")


def test_judge_still_works_as_a_hidden_alias():
    r = runner.invoke(app, ["judge", "q"], input="")
    assert r.exit_code == 2 and "nothing to decide on" in r.output
    assert " decide " in runner.invoke(app, ["--help"]).output
    assert " judge " not in runner.invoke(app, ["--help"]).output


def test_judge_json_carries_everything(monkeypatch):
    d = llm.Decision("choice", "read", {"read": 0.88, "archive": 0.12}, 0.77, None, "typesafe/jev-test")
    monkeypatch.setattr(llm, "decide", lambda *a, **k: d)
    monkeypatch.setattr(llm, "last_cost", llm.RunCost("typesafe/jev-test", 1, 1))
    r = runner.invoke(app, ["decide", "q", "--choice", "read,archive", "--json"], input="text")
    assert r.exit_code == 0
    assert json.loads(r.stdout.splitlines()[0])["probabilities"] == {"read": 0.88, "archive": 0.12}


def test_spec_extra_body_keeps_the_host_order(monkeypatch):
    spec = models.ModelSpec("zai/glm-5.3-flash", "t", hosts=("baseten",), settings={"extra_body": {"reasoning": {"effort": "low"}}, "max_tokens": 9})
    monkeypatch.setitem(models.MODELS, spec.id, spec)
    monkeypatch.setenv("VERCEL_AI_GATEWAY_API_KEY", "vck_test")
    monkeypatch.setattr(models, "refresh_catalog", lambda *a, **k: [])
    m = models.resolve("vercel:zai/glm-5.3-flash")
    assert m.settings["extra_body"]["providerOptions"]["gateway"]["order"] == ["baseten"]
    assert m.settings["extra_body"]["reasoning"] == {"effort": "low"}
    assert m.settings["max_tokens"] == 9


def test_model_match_is_fuzzy_and_newest_first():
    catalog = [
        {"id": "anthropic/claude-sonnet-5", "name": "Claude Sonnet 5", "released": 1, "type": "language"},
        {"id": "anthropic/claude-sonnet-5.5", "name": "Claude Sonnet 5.5", "released": 2, "type": "language"},
        {"id": "anthropic/claude-opus-5.5", "name": "Claude Opus 5.5", "released": 3, "type": "language"},
        {"id": "x/sonnet-video", "name": "Sonnet Video", "released": 9, "type": "video"},
    ]
    assert [m["id"] for m in models.match("sonnet", catalog)] == ["anthropic/claude-sonnet-5.5", "anthropic/claude-sonnet-5"]
    assert [m["id"] for m in models.match("Sonnet 5-5", catalog)] == ["anthropic/claude-sonnet-5.5"]
    assert models.match("gemini", catalog) == []
    assert [m["id"] for m in models.match("sonnet 5", catalog)] == ["anthropic/claude-sonnet-5"]


def test_models_info_compare_reports_a_miss_and_keeps_the_rest(monkeypatch):
    def fake_info(q, years=1, threads=3, refresh=False):
        if q == "nope":
            raise LookupError("no gateway model matches 'nope'")
        host = models.Host("baseten", 0.1, 0.3, 250.0, 300.0, "fp8", 99.9)
        return models.ModelInfo(
            q, q, "2026-10-17", 1_048_576, 131_072, 0.1, 0.3, None, [], "", "", [host], [], []
        )

    monkeypatch.setattr(models, "info", fake_info)
    r = runner.invoke(app, ["models", "info", "a/one", "nope", "b/two"])
    assert r.exit_code == 0
    assert "[nope: no gateway model matches" in r.stderr
    assert "a/one" in r.stdout and "b/two" in r.stdout
    assert "1.05M" in r.stdout and "300 tok/s baseten" in r.stdout and "0.2 s baseten" in r.stdout

    r = runner.invoke(app, ["models", "info", "a/one", "nope", "--json"])
    rows = json.loads(r.stdout)
    assert [row.get("id") or row["code"] for row in rows] == ["a/one", "not_found"]

    r = runner.invoke(app, ["models", "info", "nope", "nope", "--json"])
    assert r.exit_code == 1


def test_spec_provider_options_keep_host_order(monkeypatch):
    monkeypatch.setenv("VERCEL_AI_GATEWAY_API_KEY", "fake")
    monkeypatch.setattr(models, "refresh_catalog", lambda *a, **k: [])
    spec = models.ModelSpec("x/y", "", hosts=("baseten",), settings={"extra_body": {"providerOptions": {"zai": {"a": 1}}}})
    monkeypatch.setitem(models.MODELS, "x/y", spec)
    po = models.resolve("vercel:x/y").settings["extra_body"]["providerOptions"]
    assert po["gateway"]["order"] == ["baseten"] and po["zai"] == {"a": 1}


def test_model_info_survives_hn_failure(monkeypatch):
    import httpx2 as httpx

    m = {"id": "x/y", "name": "Y 1", "released": 1, "type": "language", "pricing": {}}
    monkeypatch.setattr(models, "_live_catalog", lambda: [m])

    class R:
        def raise_for_status(self):
            return self

        def json(self):
            return {"data": {"endpoints": []}}

    monkeypatch.setattr(httpx, "get", lambda *a, **k: R())

    def down(*a, **k):
        raise httpx.ConnectError("algolia down")

    monkeypatch.setattr(models, "_hn_stories", down)
    i = models.info("y 1")
    assert i.id == "x/y" and i.threads == [] and i.unavailable == ["HN: algolia down"]


def test_decide_each_per_row_keeps_order_isolates_failures_and_sums_cost(monkeypatch):
    """Choice (and non-Jev models) ask once per row."""
    import pydantic_ai

    seen = []

    async def fake_run(self, text):
        seen.append(text)
        if "bad" in text:
            raise RuntimeError("Service temporarily unavailable")
        return _FakeResult("a", {})

    monkeypatch.setattr(pydantic_ai.Agent, "run", fake_run)
    monkeypatch.setattr(llm, "resolve", lambda m: "test")
    monkeypatch.setattr(llm, "run_cost", lambda msgs: llm.RunCost("jev-test", 10, 2, 0.001, "actual"))
    rows = [{"title": "a"}, {"title": "bad"}, "plain text row"]
    out = llm.decide_each("q?", rows, model="jev", choice=[("a", ""), ("b", "")])
    assert [type(r).__name__ for r in out] == ["Decision", "RuntimeError", "Decision"]
    assert '{"title": "a"}' in seen and "plain text row" in seen  # dicts as JSON, strings as is
    assert (llm.last_cost.input_tokens, llm.last_cost.usd) == (20, 0.002)


def _batch_fake(monkeypatch, fail=lambda text, calls: False, drop=lambda calls: False):
    """Agent.run that answers a PerRow batch (row_i = i / 100) or a single yes/no (0.5)."""
    import pydantic_ai

    calls = []

    async def fake_run(self, text):
        calls.append(text)
        if fail(text, calls):
            raise RuntimeError("Service temporarily unavailable")
        if text.startswith('{"items"'):
            n = len(json.loads(text)["items"])
            out = {f"row_{i}": i / 100 for i in range(n)}
            if drop(calls):
                out["row_0"] = None
            return _FakeResult(out, {"confidence": {"row_0": 0.9}})
        return _FakeResult(0.5, {})

    monkeypatch.setattr(pydantic_ai.Agent, "run", fake_run)
    monkeypatch.setattr(llm, "resolve", lambda m: "test")
    monkeypatch.setattr(llm, "run_cost", lambda msgs: llm.RunCost("jev-test", 10, 2, 0.001, "actual"))
    monkeypatch.setattr("asyncio.sleep", _no_sleep)  # the retry's 1 s wait
    return calls


async def _no_sleep(_):
    return None


def test_decide_each_batches_yes_no_on_jev(monkeypatch):
    calls = _batch_fake(monkeypatch)
    rows = [{"title": f"t{i}"} for i in range(llm.EACH_BATCH + 5)]
    out = llm.decide_each("q?", rows, model="jev")
    assert len(calls) == 2  # 20 + 5 rows, one request each
    assert [d.answer for d in out] == [i / 100 for i in range(llm.EACH_BATCH)] + [i / 100 for i in range(5)]
    assert out[0].confidence == 0.9 and out[1].confidence is None and out[0].kind == "yes_no"
    assert json.loads(calls[0])["items"][0] == {"title": "t0"}
    assert llm.last_cost.input_tokens == 20


def test_decide_each_retries_a_batch_then_falls_back_per_row(monkeypatch):
    # first batch request fails, the retry works: one row-per-call never happens
    calls = _batch_fake(monkeypatch, fail=lambda text, calls: len(calls) == 1)
    out = llm.decide_each("q?", ["a", "b"], model="jev")
    assert len(calls) == 2 and [d.answer for d in out] == [0.0, 0.01] and llm.last_fallbacks == []
    # every batch request fails: each row is asked on its own, and a bad row stays its own error
    calls = _batch_fake(monkeypatch, fail=lambda text, calls: text.startswith('{"items"') or text == "bad")
    out = llm.decide_each("q?", ["a", "bad"], model="jev")
    assert sum(c.startswith('{"items"') for c in calls) == 2
    assert out[0].answer == 0.5 and isinstance(out[1], RuntimeError)
    assert llm.last_fallbacks == ["rows 1-2: batch failed twice (RuntimeError: Service temporarily unavailable); asked one row at a time"]


def test_decide_each_retries_a_batch_reply_with_a_bad_value(monkeypatch):
    calls = _batch_fake(monkeypatch, drop=lambda calls: len(calls) == 1)  # first reply: row_0 = None
    out = llm.decide_each("q?", ["a", "b"], model="jev")
    assert len(calls) == 2 and [d.answer for d in out] == [0.0, 0.01] and llm.last_fallbacks == []


def test_decide_each_does_not_batch_other_models(monkeypatch):
    calls = _batch_fake(monkeypatch)
    out = llm.decide_each("q?", ["a", "b"], model="openai/gpt-test")
    assert calls == ["a", "b"] and [d.answer for d in out] == [0.5, 0.5]


def test_decide_each_raises_a_missing_key_once(monkeypatch):
    import pydantic_ai

    from ko.config import MissingKeyError

    calls = 0

    async def fake_run(self, text):
        nonlocal calls
        calls += 1
        raise MissingKeyError("OPENROUTER_API_KEY", "set it")

    monkeypatch.setattr(pydantic_ai.Agent, "run", fake_run)
    monkeypatch.setattr(llm, "resolve", lambda m: "test")
    with pytest.raises(MissingKeyError):
        llm.decide_each("q?", [1, 2], model="jev")
    assert calls == 1


def test_cli_decide_each(monkeypatch):
    d = llm.Decision("choice", "read", {"read": 0.88, "archive": 0.12}, 0.77, None, "jev-test")
    monkeypatch.setattr(llm, "decide_each", lambda q, rows, **k: [d, RuntimeError("down")])
    monkeypatch.setattr(llm, "last_cost", llm.RunCost("jev-test", 1, 1))
    monkeypatch.setattr(llm, "last_fallbacks", [])
    rows = '[{"title": "First post"}, {"id": 7}]'
    r = runner.invoke(app, ["decide", "q", "--choice", "read,archive", "--each"], input=rows)
    assert r.exit_code == 0
    assert r.stdout.splitlines() == ["read\t0.88\tFirst post", "error\t-\t7"]
    assert "row 2: down" in r.stderr
    r = runner.invoke(app, ["decide", "q", "--choice", "read,archive", "--each", "--json"], input=rows)
    out = json.loads(r.stdout)
    assert out[0]["decision"]["probabilities"]["read"] == 0.88 and out[1] == {"row": {"id": 7}, "error": "down"}

    # When rows carry a `url`, TSV appends a URL column so winners pipe into `ko fetch`/`ko sum`
    url_rows = '[{"title": "Story", "url": "https://example.com/1"}, {"title": "No link"}]'
    ru = runner.invoke(app, ["decide", "q", "--choice", "read,archive", "--each"], input=url_rows)
    assert ru.exit_code == 0
    assert ru.stdout.splitlines() == ["read\t0.88\tStory\thttps://example.com/1", "error\t-\tNo link\t"]
    assert len(llm._row_text({"body": "x" * 5000})) == llm._EACH_ROW_MAX_CHARS


def test_cli_decide_each_refuses_non_arrays_and_big_batches(monkeypatch):
    called = []
    monkeypatch.setattr(llm, "decide_each", lambda *a, **k: called.append(1) or [])
    r = runner.invoke(app, ["decide", "q", "--each"], input='{"a": 1}')
    assert r.exit_code == 2 and "JSON array" in r.stderr
    r = runner.invoke(app, ["decide", "q", "--each"], input=json.dumps(list(range(201))))
    assert r.exit_code == 2 and "--yes" in r.stderr and not called


def test_cli_decide_notes_a_piped_array_judged_whole(monkeypatch):
    d = llm.Decision("yes_no", 0.5, {}, None, None, "jev-test")
    monkeypatch.setattr(llm, "decide", lambda *a, **k: d)
    monkeypatch.setattr(llm, "last_cost", llm.RunCost("jev-test", 1, 1))
    r = runner.invoke(app, ["decide", "q"], input="[1, 2, 3]")
    assert r.exit_code == 0 and "--each judges each row" in r.stderr


def test_idle_stdin_pipe_gets_a_note_then_is_still_read(monkeypatch, capsys):
    import os
    import threading
    import time

    from ko import cli_ai

    r, w = os.pipe()
    monkeypatch.setattr(cli_ai.sys, "stdin", os.fdopen(r))

    def late_writer():
        time.sleep(0.3)
        os.write(w, b"late text")
        os.close(w)

    threading.Thread(target=late_writer).start()
    cli_ai._note_if_stdin_idle(wait=0.1)
    assert "waiting for stdin" in capsys.readouterr().err
    assert cli_ai.sys.stdin.read() == "late text"  # a slow producer's text is never dropped


def test_resolve_takes_a_tier_name(monkeypatch):
    monkeypatch.setattr(models, "_gateway_model", lambda name: f"built:{name}")
    monkeypatch.setattr(models, "model_for", lambda tier: f"vercel:x/{tier}-model")
    assert models.resolve("smart") == "built:x/smart-model"
    assert models.resolve("openai:gpt-x") == "openai:gpt-x"  # anything else passes through


def test_models_info_survives_an_hn_status_error(monkeypatch):
    """hn._get turns a 503 into RuntimeError: that's an `unavailable` note, not a crash."""
    import httpx2 as httpx

    from ko import hn

    m = {"id": "x/y", "name": "Y 1", "released": 1, "type": "language", "pricing": {}}
    monkeypatch.setattr(models, "_live_catalog", lambda: [m])

    class R:
        def raise_for_status(self):
            return self

        def json(self):
            return {"data": {"endpoints": []}}

    monkeypatch.setattr(httpx, "get", lambda *a, **k: R())
    monkeypatch.setattr(models, "_hn_stories", lambda *a: [hn.Story("9", "t", None, 1, 3, None)])

    def down(story_id):
        raise RuntimeError("HN API error 503")

    monkeypatch.setattr(hn, "top_comment", down)
    i = models.info("y 1")
    assert i.threads == [] and i.unavailable == ["HN: HN API error 503"]


def test_models_info_host_table_keeps_a_long_price_apart(monkeypatch):
    # `0.035/0.14051.9 s`: a 12-char price used to run straight into the 1st-token column.
    host = models.Host("tencent", 0.035, 0.1405, 1900.0, 180.0, None, 99.87)
    info = models.ModelInfo("t/hy4", "Hy4", "2026-11-16", None, None, 0.035, 0.1405, None, [], "", "", [host], [], [])
    monkeypatch.setattr(models, "info", lambda q, years=1: info)
    r = runner.invoke(app, ["models", "info", "hy4"])
    assert r.exit_code == 0
    assert "0.035/0.1405  1.9 s" in r.stdout


def test_models_info_empty_name_is_usage(monkeypatch):
    monkeypatch.setattr(models, "info", lambda *a, **k: pytest.fail("looked up an empty name"))
    r = runner.invoke(app, ["models", "info", "", "--json"])
    assert r.exit_code == 2 and json.loads(r.stderr)["code"] == "usage"


def test_models_info_compare_all_missed_errors_as_json(monkeypatch):
    def miss(q, years=1, threads=3):
        raise LookupError(f"no gateway model matches {q!r}")

    monkeypatch.setattr(models, "_live_catalog", list)
    monkeypatch.setattr(models, "info", miss)
    r = runner.invoke(app, ["models", "info", "nope", "nada", "--json"])
    assert r.exit_code == 1 and json.loads(r.stderr)["code"] == "not_found"
