"""Shared fixtures: every test gets its own database, cache and briefing folder."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import get_settings  # noqa: E402


@pytest.fixture
def settings(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "bidportal.db"))
    monkeypatch.setenv("CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("BRIEFINGS_DIR", str(tmp_path / "briefings"))
    monkeypatch.setenv("SAM_API_KEY", "")  # never use a real key from a local .env in tests
    monkeypatch.setenv("SCHEDULER_ENABLED", "false")
    get_settings.cache_clear()
    yield get_settings()
    get_settings.cache_clear()


@pytest.fixture
def keyed_settings(settings):
    """Settings with a fake SAM key, for exercising the live client against a mock transport."""
    return settings.model_copy(update={"sam_api_key": "FAKEKEY1234567890", "sam_daily_call_limit": 5})
