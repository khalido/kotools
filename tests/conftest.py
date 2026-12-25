"""Shared test safety nets.

The suite is offline by default; live tests opt in explicitly (and skip without a key).
The one failure mode that isn't a plain error is Google OAuth: `InstalledAppFlow.
run_local_server()` opens a browser and then blocks on a localhost socket **forever**, so a
test that accidentally reaches real auth doesn't fail — it hangs the whole run with no clue
which test did it. This turns that into an ordinary, named failure.
"""

from __future__ import annotations

import os

import pytest

from ko import google_auth, telemetry


@pytest.fixture(autouse=True)
def _no_real_telemetry(monkeypatch):
    """KO's real config.toml may have [telemetry] enabled: without this, every mocked model
    run would raise MissingKeyError (no key) or send spans to his PostHog (key set).
    tests/test_telemetry.py restores the real switch."""
    monkeypatch.setattr(telemetry, "enabled", lambda: False)


@pytest.fixture(autouse=True)
def _no_real_oauth(monkeypatch):
    """Any test reaching the interactive OAuth flow fails loudly instead of hanging."""

    def _boom(readonly: bool, account: str):
        raise AssertionError(
            f"test tried to run the interactive Google OAuth flow (account={account!r}). "
            "Mock the service/credentials, or set KO_STATE_DIR to a tmp_path."
        )

    monkeypatch.setattr(google_auth, "_run_flow", _boom)


@pytest.fixture(autouse=True)
def _clean_google_caches():
    """Credential/service singletons are module-level lru_caches, so one test's mock (or a
    cache_clear from an auth test) leaks into the next. Clear on both sides of every test."""
    google_auth._clear_service_caches()
    yield
    google_auth._clear_service_caches()


@pytest.fixture(autouse=True)
def _isolate_active_google_account():
    """`ko gsheets -a <name>` sets KO_GOOGLE_ACCOUNT in os.environ directly (right for a
    one-shot CLI, leaky in-process): without this, one CliRunner invoke silently re-points
    every later test — including live ones — at that account."""
    before = os.environ.get("KO_GOOGLE_ACCOUNT")
    yield
    if before is None:
        os.environ.pop("KO_GOOGLE_ACCOUNT", None)
    else:
        os.environ["KO_GOOGLE_ACCOUNT"] = before


@pytest.fixture(autouse=True)
def _offline_fetch_rescue(monkeypatch, tmp_path):
    """`ko fetch` caches to disk and, when the live fetch fails, launches a real browser and a
    paid Exa call. Tests get a throwaway cache and neither rescuer unless they opt back in."""
    monkeypatch.setenv("KO_CACHE_DIR", str(tmp_path / "cache"))
    from ko import fetch

    def off(name):
        def rescuer(url):
            raise RuntimeError(f"{name} disabled in tests")

        return rescuer

    monkeypatch.setattr(fetch, "_browser", off("browser"))
    monkeypatch.setattr(fetch, "_exa", off("exa"))


@pytest.fixture(autouse=True)
def _isolated_local_settings(monkeypatch, tmp_path):
    """settings.json holds machine choices (`ko google use`, `ko cal use`): a test must never read
    the real one — it did, and the real default account leaked into an assertion."""
    from ko import config

    monkeypatch.setattr(config, "_settings_path", lambda: tmp_path / "settings.json")


@pytest.fixture(autouse=True)
def _isolated_x_cache(monkeypatch, tmp_path):
    """Every X read saves the author names it learns; a test's made-up names must not join KO's."""
    from ko import x

    monkeypatch.setattr(x, "CACHE_FILE", tmp_path / "x_cache.json")


@pytest.fixture(autouse=True)
def _clean_gateway_models():
    """Gateway models are lru_cached with the key they were built with; a fake key from one
    test must not reach a later live test. Same for a faked live catalog."""
    from ko import models

    models._gateway_model.cache_clear()
    models._live_catalog.cache_clear()
    yield
    models._gateway_model.cache_clear()
    models._live_catalog.cache_clear()


@pytest.fixture(autouse=True)
def _free_ocr(monkeypatch):
    """`ko doc`'s default OCR engine is a paid gateway model; a test that reaches OCR uses
    liteparse's local Tesseract unless it picks an engine itself."""
    monkeypatch.setenv("KO_OCR_ENGINE", "tesseract")
