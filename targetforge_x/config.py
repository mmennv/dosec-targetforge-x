"""Configuration and filesystem paths for the standalone module."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

APP_NAME = "DoSec TargetForge — X OSINT Module"
APP_VERSION = "0.1.0"
SCHEMA_VERSION = "targetforge.x.integration.v1"
PLATFORM = "x"

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _env_path(name: str, default: Path) -> Path:
    raw = os.environ.get(name)
    return Path(raw).expanduser().resolve() if raw else default


def _env_int(
    name: str,
    default: Optional[int],
    *,
    minimum: Optional[int] = None,
    maximum: Optional[int] = None,
) -> Optional[int]:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    if minimum is not None:
        value = max(minimum, value)
    if maximum is not None:
        value = min(maximum, value)
    return value


@dataclass(frozen=True)
class Settings:
    """Runtime paths and local live-collection guard rails. Nothing is seeded."""

    data_dir: Path
    db_path: Path
    reports_dir: Path
    live_credit_budget: Optional[int] = None
    # Profile (1) + five bounded dataset requests (posts/replies/followers/
    # following/search) fits comfortably; pagination is still capped at 20.
    live_max_requests: int = 20
    live_cooldown_seconds: int = 5

    @property
    def evidence_dir(self) -> Path:
        return self.data_dir / "evidence"

    def ensure(self) -> "Settings":
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.reports_dir.mkdir(parents=True, exist_ok=True)
        self.evidence_dir.mkdir(parents=True, exist_ok=True)
        return self


def get_settings(
    *,
    data_dir: str | Path | None = None,
    db_path: str | Path | None = None,
    reports_dir: str | Path | None = None,
) -> Settings:
    """Resolve settings from explicit arguments, environment variables, or defaults."""

    resolved_data = (
        Path(data_dir).expanduser().resolve()
        if data_dir is not None
        else _env_path("TARGETFORGE_DATA_DIR", PROJECT_ROOT / "data")
    )
    resolved_db = (
        Path(db_path).expanduser().resolve()
        if db_path is not None
        else _env_path("TARGETFORGE_DB_PATH", resolved_data / "targetforge_x.sqlite3")
    )
    resolved_reports = (
        Path(reports_dir).expanduser().resolve()
        if reports_dir is not None
        else _env_path("TARGETFORGE_REPORTS_DIR", PROJECT_ROOT / "reports")
    )
    cooldown = _env_int("TARGETFORGE_LIVE_COOLDOWN_SECONDS", 5, minimum=0, maximum=3600)
    return Settings(
        data_dir=resolved_data,
        db_path=resolved_db,
        reports_dir=resolved_reports,
        live_credit_budget=_env_int("TARGETFORGE_CREDIT_BUDGET", None, minimum=0),
        live_max_requests=_env_int("TARGETFORGE_MAX_REQUESTS", 20, minimum=1, maximum=20) or 20,
        live_cooldown_seconds=5 if cooldown is None else cooldown,
    )
