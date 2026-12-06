"""Restore the bundled demo SQLite database from its compressed fixture."""
from __future__ import annotations

import gzip
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATABASE = ROOT / "data" / "camera_monitoring.sqlite3"
ARCHIVE = ROOT / "data" / "camera_monitoring.sqlite3.gz"


def ensure_demo_database() -> Path:
    if not DATABASE.exists() and ARCHIVE.exists():
        DATABASE.parent.mkdir(parents=True, exist_ok=True)
        DATABASE.write_bytes(gzip.decompress(ARCHIVE.read_bytes()))
    return DATABASE


if __name__ == "__main__":
    print(ensure_demo_database())
