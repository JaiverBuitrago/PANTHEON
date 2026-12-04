"""Configuration loading and validation tests."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from pantheon.common.settings import Settings

ENVIRONMENT_VARIABLES = (
    "PANTHEON_ENV",
    "PANTHEON_LOG_LEVEL",
    "PANTHEON_DATA_DIR",
    "PANTHEON_LOG_DIR",
    "PANTHEON_SQLITE_PATH",
)


@pytest.fixture(autouse=True)
def clear_pantheon_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for variable in ENVIRONMENT_VARIABLES:
        monkeypatch.delenv(variable, raising=False)


def test_defaults_do_not_require_an_env_file() -> None:
    settings = Settings.from_env(env_file=None)

    assert settings.environment == "development"
    assert settings.data_dir == Path("data")
    assert settings.sqlite_path == Path("data/pantheon.db")


def test_settings_can_be_loaded_from_dotenv(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "PANTHEON_ENV=test\n"
        "PANTHEON_LOG_LEVEL=DEBUG\n"
        "PANTHEON_DATA_DIR=runtime\n"
        "PANTHEON_SQLITE_PATH=runtime/test.db\n",
        encoding="utf-8",
    )

    settings = Settings.from_env(env_file)

    assert settings.environment == "test"
    assert settings.log_level == "DEBUG"
    assert settings.data_dir == Path("runtime")
    assert settings.sqlite_path == Path("runtime/test.db")


def test_exported_variables_take_precedence_over_dotenv(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("PANTHEON_ENV=production\n", encoding="utf-8")
    monkeypatch.setenv("PANTHEON_ENV", "test")

    settings = Settings.from_env(env_file)

    assert settings.environment == "test"


def test_invalid_environment_is_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(environment="invalid")  # type: ignore[arg-type]
