"""End-to-end check of the installed command-line module."""

import json
import os
import subprocess
import sys
from pathlib import Path


def test_cli_validates_an_isolated_runtime(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    log_dir = tmp_path / "logs"
    database_path = data_dir / "integration.db"
    environment = os.environ.copy()
    environment.update(
        {
            "PANTHEON_ENV": "test",
            "PANTHEON_LOG_LEVEL": "WARNING",
            "PANTHEON_DATA_DIR": str(data_dir),
            "PANTHEON_LOG_DIR": str(log_dir),
            "PANTHEON_SQLITE_PATH": str(database_path),
        }
    )

    result = subprocess.run(
        [sys.executable, "-m", "pantheon"],
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report["status"] == "ok"
    assert report["environment"] == "test"
    assert Path(report["sqlite_path"]) == database_path
    assert database_path.is_file()
