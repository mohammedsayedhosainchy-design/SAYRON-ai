"""Runtime configuration for the SAYRON FastAPI backend.

All paths resolve relative to the repository root so behavior is identical on
Windows, macOS, and Linux regardless of the current working directory.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = PROJECT_ROOT / "backend"

# Load backend/.env if present (never overrides explicit environment variables).
load_dotenv(BACKEND_DIR / ".env", override=False)


def _resolve_path(raw: str, default_relative: str) -> Path:
    value = raw.strip() if raw else default_relative
    path = Path(value)
    return path if path.is_absolute() else (PROJECT_ROOT / path).resolve()


def _parse_bool(raw: str, default: bool = False) -> bool:
    if not raw:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _parse_origins(raw: str) -> list[str]:
    if not raw:
        return [
            "http://localhost:3000",
            "http://127.0.0.1:3000",
            "http://localhost:1420",
            "http://127.0.0.1:1420",
            "tauri://localhost",
            "http://tauri.localhost",
            "https://tauri.localhost",
        ]
    return [origin.strip() for origin in raw.split(",") if origin.strip()]


@dataclass(frozen=True)
class Settings:
    app_name: str = "SAYRON Backend"
    app_version: str = "0.1.0"
    stage: int = 5
    env: str = field(default_factory=lambda: os.getenv("SAYRON_ENV", "development"))
    host: str = field(default_factory=lambda: os.getenv("SAYRON_HOST", "127.0.0.1"))
    port: int = field(default_factory=lambda: int(os.getenv("SAYRON_PORT", "8000")))
    log_level: str = field(
        default_factory=lambda: os.getenv("SAYRON_LOG_LEVEL", "INFO").upper()
    )
    data_dir: Path = field(
        default_factory=lambda: _resolve_path(os.getenv("SAYRON_DATA_DIR", ""), "data")
    )
    db_path: Path = field(
        default_factory=lambda: _resolve_path(
            os.getenv("SAYRON_DB_PATH", ""), "data/sayron.db"
        )
    )
    log_file: Path = field(
        default_factory=lambda: _resolve_path(
            os.getenv("SAYRON_LOG_FILE", ""), "data/logs/sayron-backend.log"
        )
    )
    managed_files_dir: Path = field(
        default_factory=lambda: _resolve_path(
            os.getenv("SAYRON_FILES_DIR", ""), "data/managed_files"
        )
    )
    backups_dir: Path = field(
        default_factory=lambda: _resolve_path(
            os.getenv("SAYRON_BACKUPS_DIR", ""), "data/backups"
        )
    )
    max_upload_bytes: int = field(
        default_factory=lambda: int(os.getenv("SAYRON_MAX_UPLOAD_BYTES", str(50 * 1024 * 1024)))
    )
    session_token: str = field(
        default_factory=lambda: os.getenv("SAYRON_SESSION_TOKEN", "").strip()
    )
    cors_origins: list[str] = field(
        default_factory=lambda: _parse_origins(os.getenv("SAYRON_CORS_ORIGINS", ""))
    )
    allow_paid_apis: bool = field(
        default_factory=lambda: _parse_bool(
            os.getenv("SAYRON_ALLOW_PAID_APIS", "false"), default=False
        )
    )

    def ensure_directories(self) -> None:
        """Create required runtime directories safely."""
        for directory in (
            self.data_dir,
            self.data_dir / "workspace",
            self.data_dir / "media",
            self.data_dir / "logs",
            self.managed_files_dir,
            self.backups_dir,
            self.db_path.parent,
            self.log_file.parent,
        ):
            directory.mkdir(parents=True, exist_ok=True)


def get_settings() -> Settings:
    """Return a freshly evaluated Settings object from the environment."""
    return Settings()
