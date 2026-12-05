"""Runtime settings, read from environment variables (and ``.env``)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]

load_dotenv(PROJECT_ROOT / ".env", override=False)


def _env(name: str, default: str) -> str:
    value = os.getenv(name)
    return value if value not in (None, "") else default


@dataclass(frozen=True)
class Settings:
    # where the challenge repo was fetched (scripts/fetch_data.sh)
    challenge_dir: Path = field(
        default_factory=lambda: Path(_env("CHALLENGE_DIR", str(PROJECT_ROOT / "data/challenge")))
    )
    # all generated state: sqlite store, lightrag storage, caches
    state_dir: Path = field(
        default_factory=lambda: Path(_env("STATE_DIR", str(PROJECT_ROOT / "var")))
    )
    # committed caches that make rebuilds cheap (OCR transcripts)
    cache_dir: Path = field(
        default_factory=lambda: Path(_env("CACHE_DIR", str(PROJECT_ROOT / "cache")))
    )
    llm_provider: str = field(default_factory=lambda: _env("LLM_PROVIDER", "openai"))
    answer_model: str = field(default_factory=lambda: _env("ANSWER_MODEL", "gpt-5.5"))
    ingest_model: str = field(default_factory=lambda: _env("INGEST_MODEL", "gpt-5.4-mini"))
    ocr_model: str = field(default_factory=lambda: _env("OCR_MODEL", "gpt-5.4-mini"))
    judge_model: str = field(default_factory=lambda: _env("JUDGE_MODEL", "gpt-5.4-mini"))
    embedding_model: str = field(
        default_factory=lambda: _env("EMBEDDING_MODEL", "text-embedding-3-small")
    )
    embedding_dim: int = field(default_factory=lambda: int(_env("EMBEDDING_DIM", "1536")))
    snapshot_date: date = field(
        default_factory=lambda: date.fromisoformat(_env("SNAPSHOT_DATE", "2026-11-23"))
    )
    use_lightrag: bool = field(
        default_factory=lambda: _env("USE_LIGHTRAG", "1").lower() not in ("0", "false", "no")
    )

    @property
    def corpus_dir(self) -> Path:
        return self.challenge_dir / "data/corpus"

    @property
    def registry_csv(self) -> Path:
        return self.challenge_dir / "data/registry/dms_export.csv"

    @property
    def case_db(self) -> Path:
        return self.challenge_dir / "data/db/harborline_disputes.sqlite"

    @property
    def real_dir(self) -> Path:
        return self.challenge_dir / "data/real"

    @property
    def changes_dir(self) -> Path:
        return self.challenge_dir / "changes"

    @property
    def eval_questions(self) -> Path:
        return self.challenge_dir / "eval/questions_public.jsonl"

    @property
    def store_path(self) -> Path:
        return self.state_dir / "policypilot.sqlite"

    @property
    def lightrag_dir(self) -> Path:
        return self.state_dir / "lightrag"

    @property
    def files_dir(self) -> Path:
        """Working copy of the corpus, where change releases are applied."""
        return self.state_dir / "corpus"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
