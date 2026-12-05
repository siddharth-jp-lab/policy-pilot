import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CHALLENGE = ROOT / "data" / "challenge"

requires_data = pytest.mark.skipif(
    not (CHALLENGE / "data" / "real" / "calendar" / "us_federal_holidays.csv").exists(),
    reason="challenge data not fetched (scripts/fetch_data.sh)",
)


@pytest.fixture()
def tmp_state(tmp_path, monkeypatch):
    """Point STATE_DIR at a temp dir and reset cached settings."""
    from policy_pilot import config

    monkeypatch.setenv("STATE_DIR", str(tmp_path / "var"))
    monkeypatch.setenv("CACHE_DIR", str(tmp_path / "cache"))
    config.get_settings.cache_clear()
    yield tmp_path
    config.get_settings.cache_clear()
    os.environ.pop("STATE_DIR", None)
