"""Runtime configuration, read from environment with sensible defaults.

Kept dependency-free (stdlib only) so the system stays easy to run on a fresh
Python install. A local ``.env`` file, if present, is loaded best-effort.
"""
from __future__ import annotations

import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv(path: Path) -> None:
    """Minimal .env loader (KEY=VALUE lines). Does not override real env vars."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


_load_dotenv(PROJECT_ROOT / ".env")


def _path(env_value: str) -> Path:
    p = Path(env_value)
    return p if p.is_absolute() else PROJECT_ROOT / p


class Settings:
    secret: str = os.environ.get("SAVENADI_SECRET", "savenadi-dev-secret-change-me")
    db_path: Path = _path(os.environ.get("SAVENADI_DB", "data/savenadi.db"))
    evidence_dir: Path = _path(os.environ.get("SAVENADI_EVIDENCE_DIR", "data/evidence"))
    token_ttl_min: int = int(os.environ.get("SAVENADI_TOKEN_TTL_MIN", "480"))
    host: str = os.environ.get("SAVENADI_HOST", "127.0.0.1")
    port: int = int(os.environ.get("SAVENADI_PORT", "8000"))

    @property
    def db_url(self) -> str:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        return f"sqlite:///{self.db_path.as_posix()}"

    def ensure_dirs(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.evidence_dir.mkdir(parents=True, exist_ok=True)


settings = Settings()
