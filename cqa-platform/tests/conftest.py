import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("LLM_PROVIDER", "mock")

from backend.app.config import Settings  # noqa: E402
from backend.app.main import create_app  # noqa: E402

SAMPLES = ROOT / "data" / "samples"


@pytest.fixture()
def client(tmp_path):
    settings = Settings(database_url=f"sqlite:///{(tmp_path / 'test.db').as_posix()}", llm_provider="mock")
    app = create_app(settings)
    with TestClient(app) as c:
        yield c
