"""Offline tests for ko.hf — pure logic only, no network."""

import pytest

from ko import hf


@pytest.mark.parametrize(
    "ref,expected",
    [
        ("2602.08025", "2602.08025"),
        ("2602.08025v1", "2602.08025"),
        ("https://huggingface.co/papers/2602.08025", "2602.08025"),
        ("https://huggingface.co/papers/2602.08025.md", "2602.08025"),
        ("https://arxiv.org/abs/2602.08025", "2602.08025"),
        ("https://arxiv.org/pdf/2602.08025v2", "2602.08025"),
    ],
)
def test_paper_id(ref, expected):
    assert hf.paper_id(ref) == expected


def test_paper_id_rejects_garbage():
    with pytest.raises(ValueError):
        hf.paper_id("not a paper")


def test_paper_from_dict_minimal():
    p = hf._paper(
        {
            "id": "2412.20138",
            "title": "Trading\nAgents",
            "publishedAt": "2024-12-28T12:54:06.000Z",
            "upvotes": None,
        }
    )
    assert p.title == "Trading Agents"  # newlines flattened
    assert p.upvotes == 0
    assert p.linked_models == []
    assert p.hf_url == "https://huggingface.co/papers/2412.20138"


def test_paper_from_dict_full():
    p = hf._paper(
        {
            "id": "1",
            "title": "T",
            "publishedAt": "2026-01-01T00:00:00.000Z",
            "upvotes": 91,
            "githubRepo": "https://github.com/x/y",
            "githubStars": 85117,
            "linkedModels": [{"id": "org/model"}],
            "linkedSpaces": [{"id": "org/space", "emoji": "📊"}],
        }
    )
    assert p.upvotes == 91
    assert p.github_stars == 85117
    assert p.linked_models == ["org/model"]
    assert p.linked_spaces == ["org/space"]


def test_top_week_month_and_mutual_exclusion(monkeypatch):
    import json

    from typer.testing import CliRunner

    from ko.cli import app

    seen = []

    class _Resp:
        def json(self):
            return [
                {
                    "paper": {
                        "id": "2602.08025",
                        "title": "Test Paper",
                        "publishedAt": "2026-02-08T00:00:00.000Z",
                        "upvotes": 42,
                    }
                }
            ]

    monkeypatch.setattr(hf, "_get", lambda path, params=None: seen.append((path, params)) or _Resp())
    papers = hf.top(n=5, week="2026-W49")
    assert len(papers) == 1
    assert seen[0] == ("/api/daily_papers", {"limit": 5, "week": "2026-W49"})

    hf.top(n=3, month="2026-12")
    assert seen[1] == ("/api/daily_papers", {"limit": 3, "month": "2026-12"})

    hf.top(n=3, date="2026-12-01")
    assert seen.pop() == ("/api/daily_papers", {"limit": 3, "date": "2026-12-01"})

    hf.top(n=3)
    assert seen[2] == ("/api/daily_papers", {"limit": 3, "sort": "trending"})

    with pytest.raises(ValueError, match="at most one"):
        hf.top(date="2026-12-01", week="2026-W49")

    runner = CliRunner()
    r = runner.invoke(app, ["hf", "top", "--week", "2026-W49", "--json"])
    assert r.exit_code == 0
    assert json.loads(r.stdout)[0]["hf_url"] == "https://huggingface.co/papers/2602.08025"

    bad = runner.invoke(app, ["hf", "top", "--date", "2026-12-01", "--month", "2026-12", "--json"])
    assert bad.exit_code == 2 and json.loads(bad.stderr)["code"] == "usage"

    # Relative period keywords + local format validation
    from datetime import UTC, datetime

    ref = datetime(2026, 12, 7, tzinfo=UTC)
    assert hf.normalize_period(date="today", today=ref) == ("2026-12-07", None, None)
    assert hf.normalize_period(date="yesterday", today=ref) == ("2026-12-06", None, None)
    assert hf.normalize_period(week="this", today=ref) == (None, "2026-W50", None)
    assert hf.normalize_period(week="last", today=ref) == (None, "2026-W49", None)
    assert hf.normalize_period(month="this", today=ref) == (None, None, "2026-12")
    assert hf.normalize_period(month="last", today=ref) == (None, None, "2026-11")
    for bad_args in (["--date", "bad-date"], ["--week", "2026-49"], ["--month", "2026-13"]):
        r_bad = runner.invoke(app, ["hf", "top", *bad_args, "--json"])
        assert r_bad.exit_code == 2 and json.loads(r_bad.stderr)["code"] == "usage"

    # Upstream JSONDecodeError must exit 1 (not exit 2 usage)
    class _BadJson:
        def json(self):
            raise json.JSONDecodeError("bad", "<html>", 0)

    monkeypatch.setattr(hf, "_get", lambda path, params=None: _BadJson())
    r_err = runner.invoke(app, ["hf", "top", "--json"])
    assert r_err.exit_code == 1 and json.loads(r_err.stderr)["code"] == "error"


def test_info_and_get_404_raise_lookup_error(monkeypatch):
    import json

    import httpx2 as httpx
    from typer.testing import CliRunner

    from ko.cli import app

    def fail_404(path, params=None):
        req = httpx.Request("GET", f"https://huggingface.co{path}")
        raise httpx.HTTPStatusError("404", request=req, response=httpx.Response(404, request=req))

    monkeypatch.setattr(hf, "_get", fail_404)
    with pytest.raises(LookupError, match="not indexed"):
        hf.info("2602.08025v2")
    with pytest.raises(LookupError, match="not indexed"):
        hf.get("2602.08025")

    r = CliRunner().invoke(app, ["hf", "info", "2602.08025", "--json"])
    assert r.exit_code == 1 and json.loads(r.stderr)["code"] == "not_found"


def test_models_parses_sorts_and_cli(monkeypatch):
    import json

    from typer.testing import CliRunner

    from ko.cli import app

    seen = []

    class _Resp:
        def json(self):
            return [
                {
                    "id": "Qwen/Qwen4-35B-A3B",
                    "downloads": 102783,
                    "likes": 5973,
                    "trendingScore": 5195,
                    "pipeline_tag": "image-text-to-text",
                    "library_name": "transformers",
                    "createdAt": "2026-12-01T00:00:00.000Z",
                    "gated": False,
                    "tags": ["transformers", "license:apache-2.0"],
                }
            ]

    monkeypatch.setattr(hf, "_get", lambda path, params=None: seen.append((path, params)) or _Resp())
    out = hf.models("qwen", n=5, sort="downloads", author="Qwen", task="text-generation", library="gguf")
    assert seen[0] == (
        "/api/models",
        {
            "sort": "downloads",
            "direction": "-1",
            "limit": 5,
            "search": "qwen",
            "author": "Qwen",
            "pipeline_tag": "text-generation",
            "library": "gguf",
        },
    )
    assert out[0].id == "Qwen/Qwen4-35B-A3B"
    assert out[0].license == "apache-2.0"
    assert out[0].hf_url == "https://huggingface.co/Qwen/Qwen4-35B-A3B"

    with pytest.raises(ValueError, match="unknown --sort"):
        hf.models(sort="bogus")

    runner = CliRunner()
    r = runner.invoke(app, ["hf", "models", "qwen", "coder", "-L", "gguf"])
    assert r.exit_code == 0
    assert "Qwen/Qwen4-35B-A3B" in r.stdout and "transformers" in r.stdout and "2026-12-01" in r.stdout
    assert seen[-1][1]["search"] == "qwen coder" and seen[-1][1]["library"] == "gguf"

    rj = runner.invoke(app, ["hf", "models", "--json"])
    assert rj.exit_code == 0
    assert json.loads(rj.stdout)[0]["hf_url"] == "https://huggingface.co/Qwen/Qwen4-35B-A3B"

    rb = runner.invoke(app, ["hf", "models", "--sort", "bogus", "--json"])
    assert rb.exit_code == 2 and json.loads(rb.stderr)["code"] == "usage"
