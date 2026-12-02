"""Application settings, read from environment variables (and an optional .env file)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(PROJECT_ROOT / ".env")

DATA_DIR = PROJECT_ROOT / "data"
SAMPLES_DIR = DATA_DIR / "samples"
FRONTEND_DIR = PROJECT_ROOT / "frontend"
DOC_TEMPLATES_DIR = PROJECT_ROOT / "templates"
SITE_DIR = PROJECT_ROOT / "site"


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


@dataclass
class Settings:
    database_url: str = field(default_factory=lambda: _env("DATABASE_URL", f"sqlite:///{(DATA_DIR / 'cqa.db').as_posix()}"))
    # auto | anthropic | openai | mock
    llm_provider: str = field(default_factory=lambda: _env("LLM_PROVIDER", "auto").lower())
    anthropic_model: str = field(default_factory=lambda: _env("ANTHROPIC_MODEL", "claude-opus-5-5"))
    anthropic_effort: str = field(default_factory=lambda: _env("ANTHROPIC_EFFORT", "medium"))
    openai_base_url: str = field(default_factory=lambda: _env("OPENAI_BASE_URL", "https://api.openai.com/v1"))
    openai_model: str = field(default_factory=lambda: _env("OPENAI_MODEL", ""))
    front_load_threshold_pct: float = field(default_factory=lambda: float(_env("FRONT_LOAD_THRESHOLD_PCT", "10")))
    federal_micro_purchase_threshold: float = field(default_factory=lambda: float(_env("FEDERAL_MPT", "15000")))
    texas_local_informal_threshold: float = field(default_factory=lambda: float(_env("TEXAS_LOCAL_INFORMAL_THRESHOLD", "50000")))

    def resolved_llm_provider(self) -> str:
        """Pick the provider. 'auto' uses Anthropic when Anthropic credentials are set,
        then an OpenAI-compatible endpoint, otherwise the offline mock extractor."""
        p = self.llm_provider
        if p != "auto":
            return p
        if _env("ANTHROPIC_API_KEY") or _env("ANTHROPIC_AUTH_TOKEN"):
            return "anthropic"
        if _env("OPENAI_API_KEY") and self.openai_model:
            return "openai"
        return "mock"


def get_settings() -> Settings:
    return Settings()
