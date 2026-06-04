"""Runtime config: paths, ports, environment.

Per `docs/architecture.md` §13.2, the operator's working DB lives in their OS
app-data directory. During dev on macOS this defaults to
`~/Library/Application Support/FamilyOfficeRecon/db.sqlite`. The env var
`RECON_DATA_DIR` overrides it (useful for tests and the "Reset to seed"
affordance from slice 1.12).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


def _default_data_dir() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "FamilyOfficeRecon"
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA")
        if appdata:
            return Path(appdata) / "FamilyOfficeRecon"
        return Path.home() / "AppData" / "Roaming" / "FamilyOfficeRecon"
    return Path.home() / ".local" / "share" / "FamilyOfficeRecon"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="RECON_", env_file=".env", extra="ignore")

    data_dir: Path = _default_data_dir()
    host: str = "127.0.0.1"
    port: int = 8000
    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]

    @property
    def db_path(self) -> Path:
        return self.data_dir / "db.sqlite"


settings = Settings()
