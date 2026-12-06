"""Application settings read from environment variables (see .env.example)."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]

def _default_database_path() -> Path:
    path = REPOSITORY_ROOT / "data" / "camera_monitoring.sqlite3"
    archive = REPOSITORY_ROOT / "data" / "camera_monitoring.sqlite3.gz"
    if not path.exists() and archive.exists():
        import gzip
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(gzip.decompress(archive.read_bytes()))
    return path


@dataclass(frozen=True)
class Settings:
    database_path: Path
    model: str
    toolset: str
    timeout_seconds: float
    max_question_length: int


def load_settings() -> Settings:
    return Settings(
        database_path=Path(
            os.getenv("DATABASE_PATH", str(_default_database_path()))
        ),
        model=os.getenv("OPENAI_MODEL", "openai:gpt-4.1-mini"),
        toolset=os.getenv("AGENT_TOOLSET", "generic"),
        timeout_seconds=float(os.getenv("AGENT_TIMEOUT_SECONDS", "90")),
        max_question_length=int(os.getenv("MAX_QUESTION_LENGTH", "2000")),
    )


settings = load_settings()
