"""Environment-backed application configuration without provider secrets."""

import os
from pathlib import Path
from typing import Literal, Self

from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict

_ENVIRONMENT_VARIABLES = {
    "environment": "PANTHEON_ENV",
    "log_level": "PANTHEON_LOG_LEVEL",
    "data_dir": "PANTHEON_DATA_DIR",
    "log_dir": "PANTHEON_LOG_DIR",
    "sqlite_path": "PANTHEON_SQLITE_PATH",
    "llm_provider": "PANTHEON_LLM_PROVIDER",
    "llm_base_url": "PANTHEON_LLM_BASE_URL",
    "nvidia_api_key": "NVIDIA_API_KEY",
    "kami_sama_model": "PANTHEON_KAMI_SAMA_MODEL",
    "kami_naturaleza_model": "PANTHEON_KAMI_NATURALEZA_MODEL",
    "kami_orden_model": "PANTHEON_KAMI_ORDEN_MODEL",
}


class Settings(BaseModel):
    """Validated settings required by the infrastructure bootstrap."""

    model_config = ConfigDict(frozen=True)

    environment: Literal["development", "test", "production"] = "development"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    data_dir: Path = Path("data")
    log_dir: Path = Path("logs")
    sqlite_path: Path = Path("data/pantheon.db")
    llm_provider: str | None = None
    llm_base_url: str | None = None
    nvidia_api_key: str | None = None
    kami_sama_model: str | None = None
    kami_naturaleza_model: str | None = None
    kami_orden_model: str | None = None

    @classmethod
    def from_env(cls, env_file: Path | None = Path(".env")) -> Self:
        """Load settings, preserving explicitly exported environment variables."""
        if env_file is not None:
            load_dotenv(dotenv_path=env_file, override=False)

        values = {
            field_name: value
            for field_name, variable_name in _ENVIRONMENT_VARIABLES.items()
            if (value := os.getenv(variable_name)) is not None
        }
        return cls.model_validate(values)
