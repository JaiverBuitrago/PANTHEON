"""Minimal runtime checks; no agent or simulation behavior lives here."""

import platform
import sqlite3
from contextlib import closing
from dataclasses import dataclass

from pantheon.common.settings import Settings


@dataclass(frozen=True, slots=True)
class RuntimeReport:
    """Serializable result of the infrastructure readiness check."""

    environment: str
    python_version: str
    data_dir: str
    log_dir: str
    sqlite_path: str

    def as_dict(self) -> dict[str, str]:
        """Return a JSON-compatible representation of the report."""
        return {
            "environment": self.environment,
            "python_version": self.python_version,
            "data_dir": str(self.data_dir),
            "log_dir": str(self.log_dir),
            "sqlite_path": str(self.sqlite_path),
        }


def prepare_runtime(settings: Settings) -> RuntimeReport:
    """Create runtime directories and prove that the SQLite database is accessible."""
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    settings.log_dir.mkdir(parents=True, exist_ok=True)
    settings.sqlite_path.parent.mkdir(parents=True, exist_ok=True)

    with closing(sqlite3.connect(settings.sqlite_path)) as connection:
        result = connection.execute("SELECT 1").fetchone()
        if result != (1,):
            raise RuntimeError("SQLite readiness query returned an unexpected result")

    return RuntimeReport(
        environment=settings.environment,
        python_version=platform.python_version(),
        data_dir=str(settings.data_dir),
        log_dir=str(settings.log_dir),
        sqlite_path=str(settings.sqlite_path),
    )
