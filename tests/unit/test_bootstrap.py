"""Filesystem and SQLite readiness tests."""

import sqlite3
from pathlib import Path

from pantheon.common.bootstrap import prepare_runtime
from pantheon.common.settings import Settings


def test_prepare_runtime_creates_storage_and_queries_sqlite(tmp_path: Path) -> None:
    database_path = tmp_path / "data" / "pantheon.db"
    settings = Settings(
        environment="test",
        data_dir=tmp_path / "data",
        log_dir=tmp_path / "logs",
        sqlite_path=database_path,
    )

    report = prepare_runtime(settings)

    assert settings.data_dir.is_dir()
    assert settings.log_dir.is_dir()
    assert database_path.is_file()
    assert report.environment == "test"
    with sqlite3.connect(database_path) as connection:
        assert connection.execute("SELECT 1").fetchone() == (1,)
