"""Offline tests for ko.llms (`ko llms <site|pkg|owner/repo|.>`)."""

from __future__ import annotations

import json

import httpx2 as httpx
import pytest
from typer.testing import CliRunner

from ko import llms
from ko.cli import app

runner = CliRunner()

SAMPLE_LLMS = """\
# Demo Framework

> Official docs index.

## Core
- [Getting Started](https://demo.dev/docs/start.md): Install and run
- [Agents](/docs/agents.md) - Tool loops and streaming

## Auth
- [Better Auth](https://demo.dev/docs/auth.md): Sessions and OAuth
"""


def _resp(url: str, status: int = 200, text: str = "", ct: str = "text/plain; charset=utf-8") -> httpx.Response:
    return httpx.Response(status, text=text, headers={"content-type": ct}, request=httpx.Request("GET", url))


def test_looks_like_llms_txt_rejects_html_fallbacks():
    assert llms._looks_like_llms_txt(_resp("https://a.dev/llms.txt", 200, SAMPLE_LLMS)) is True
    assert llms._looks_like_llms_txt(_resp("https://a.dev/llms.txt", 200, "<!DOCTYPE html><html>SPA</html>", "text/html")) is False
    assert llms._looks_like_llms_txt(_resp("https://a.dev/llms.txt", 404, SAMPLE_LLMS)) is False
    assert llms._looks_like_llms_txt(_resp("https://a.dev/llms.txt", 200, "short")) is False


def test_parse_links_and_filter_text():
    links = llms.parse_links(SAMPLE_LLMS, "https://demo.dev/llms.txt")
    assert [(lk.title, lk.url, lk.description) for lk in links] == [
        ("Getting Started", "https://demo.dev/docs/start.md", "Install and run"),
        ("Agents", "https://demo.dev/docs/agents.md", "Tool loops and streaming"),
        ("Better Auth", "https://demo.dev/docs/auth.md", "Sessions and OAuth"),
    ]
    filtered = llms.filter_text(SAMPLE_LLMS, "streaming")
    assert "## Core" in filtered and "Agents" in filtered and "Better Auth" not in filtered


def test_fetch_domain_npm_and_not_found(monkeypatch):
    routes = {
        "https://demo.dev/llms.txt": _resp("https://demo.dev/llms.txt", 200, SAMPLE_LLMS),
        "https://registry.npmjs.org/demo-pkg/latest": _resp(
            "https://registry.npmjs.org/demo-pkg/latest",
            200,
            json.dumps({"homepage": "https://demo.dev"}),
            "application/json",
        ),
    }
    monkeypatch.setattr(llms, "_get", lambda url, **kw: routes.get(url, _resp(url, 404)))

    doc = llms.fetch("demo.dev")
    assert doc.url == "https://demo.dev/llms.txt" and len(doc.links) == 3

    doc_npm = llms.fetch("npm:demo-pkg")
    assert doc_npm.url == "https://demo.dev/llms.txt"

    with pytest.raises(LookupError, match="no llms.txt found"):
        llms.fetch("missing.example")


def test_cli_llms_links_grep_and_json_not_found(monkeypatch):
    routes = {"https://demo.dev/llms.txt": _resp("https://demo.dev/llms.txt", 200, SAMPLE_LLMS)}
    monkeypatch.setattr(llms, "_get", lambda url, **kw: routes.get(url, _resp(url, 404)))

    r = runner.invoke(app, ["llms", "demo.dev", "--links", "--grep", "auth"])
    assert r.exit_code == 0, r.output
    assert "Better Auth\thttps://demo.dev/docs/auth.md\tSessions and OAuth" in r.stdout

    r_json = runner.invoke(app, ["llms", "demo.dev", "--json"])
    assert r_json.exit_code == 0
    payload = json.loads(r_json.stdout)
    assert payload["url"] == "https://demo.dev/llms.txt" and len(payload["links"]) == 3

    miss = runner.invoke(app, ["llms", "missing.example", "--json"])
    assert miss.exit_code == 1
    assert json.loads(miss.stderr)["code"] == "not_found"


def test_scan_deps_reads_package_json_and_pyproject(monkeypatch, tmp_path):
    (tmp_path / "package.json").write_text(
        json.dumps({"dependencies": {"svelte": "^5.0.0"}, "devDependencies": {"@types/node": "^22"}})
    )
    (tmp_path / "pyproject.toml").write_text('[project]\ndependencies = ["pydantic-ai>=2.0"]\n')
    deps = llms.read_manifest_deps(tmp_path)
    assert ("npm", "svelte") in deps and ("pypi", "pydantic-ai") in deps
    assert ("npm", "@types/node") not in deps

    routes = {
        "https://registry.npmjs.org/svelte/latest": _resp(
            "https://registry.npmjs.org/svelte/latest", 200, json.dumps({"homepage": "https://svelte.dev"}), "application/json"
        ),
        "https://svelte.dev/llms.txt": _resp("https://svelte.dev/llms.txt", 200, SAMPLE_LLMS),
        "https://pypi.org/pypi/pydantic-ai/json": _resp(
            "https://pypi.org/pypi/pydantic-ai/json",
            200,
            json.dumps({"info": {"project_urls": {"Documentation": "https://ai.pydantic.dev"}}}),
            "application/json",
        ),
        "https://ai.pydantic.dev/llms.txt": _resp("https://ai.pydantic.dev/llms.txt", 200, SAMPLE_LLMS),
    }
    monkeypatch.setattr(llms, "_get", lambda url, **kw: routes.get(url, _resp(url, 404)))

    r = runner.invoke(app, ["llms", str(tmp_path), "--json"])
    assert r.exit_code == 0, r.output
    rows = json.loads(r.stdout)
    assert {(row["dep"], row["url"]) for row in rows} == {
        ("svelte", "https://svelte.dev/llms.txt"),
        ("pydantic-ai", "https://ai.pydantic.dev/llms.txt"),
    }
