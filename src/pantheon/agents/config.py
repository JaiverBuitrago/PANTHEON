"""Configuration for the multi-agent governance runtime."""

from dataclasses import dataclass
from typing import Self

from pantheon.common.settings import Settings


@dataclass(frozen=True, slots=True)
class AgentConfig:
    """Configuration for the multi-agent governance runtime."""

    llm_provider: str
    llm_base_url: str
    nvidia_api_key: str
    kami_sama_model: str = "nvidia/nemotron-3.5-super-vl-120b-a12b"
    kami_naturaleza_model: str = "nvidia/nemotron-3.5-bolt-e4b"
    kami_orden_model: str = "nvidia/nemotron-3.5-bolt-e4b"
    max_retries: int = 3
    base_delay_seconds: float = 1.0
    timeout_seconds: float = 60.0

    @classmethod
    def from_settings(cls, settings: Settings) -> Self:
        """Build agent configuration from validated application settings."""
        if settings.llm_provider != "nvidia":
            raise ValueError(
                f"unsupported LLM provider: {settings.llm_provider!r}; expected 'nvidia'"
            )
        if not settings.llm_base_url:
            raise ValueError("PANTHEON_LLM_BASE_URL is required for NVIDIA NIM")
        if not settings.nvidia_api_key:
            raise ValueError("NVIDIA_API_KEY is required for NVIDIA NIM")
        if not settings.kami_sama_model:
            raise ValueError("PANTHEON_KAMI_SAMA_MODEL is required")
        if not settings.kami_naturaleza_model:
            raise ValueError("PANTHEON_KAMI_NATURALEZA_MODEL is required")
        if not settings.kami_orden_model:
            raise ValueError("PANTHEON_KAMI_ORDEN_MODEL is required")
        return cls(
            llm_provider=settings.llm_provider,
            llm_base_url=settings.llm_base_url.rstrip("/"),
            nvidia_api_key=settings.nvidia_api_key,
            kami_sama_model=settings.kami_sama_model,
            kami_naturaleza_model=settings.kami_naturaleza_model,
            kami_orden_model=settings.kami_orden_model,
        )
