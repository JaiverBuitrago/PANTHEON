"""LLM adapter for NVIDIA NIM (OpenAI-compatible chat completions).

Provides:
- Structured Pydantic output with validation and retry.
- Exponential backoff for HTTP 429 (rate limit) and transient timeouts.
- Per-call telemetry: model, input/output tokens, latency in milliseconds.
- A fake in-memory implementation for offline testing.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import random
import re
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, replace
from typing import Any, Generic, TypeVar, cast

import httpx
from pydantic import BaseModel

from pantheon.agents.config import AgentConfig

T = TypeVar("T", bound=BaseModel)


@dataclass(frozen=True, slots=True)
class LLMTelemetry:
    """Telemetry captured for a single LLM call."""

    model: str
    input_tokens: int
    output_tokens: int
    latency_ms: float
    attempt: int


@dataclass(slots=True)
class _RawLLMResult(Generic[T]):
    """Raw LLM result with telemetry captured before JSON parsing."""

    telemetry: LLMTelemetry
    parsed: T | None = None
    raw: str = ""


@dataclass(slots=True)
class LLMCallResult(Generic[T]):
    """Result of a structured LLM call.

    ``parsed`` is ``None`` when the LLM output could not be validated against
    the schema; telemetry and raw output are still available for diagnostics.
    """

    parsed: T | None
    raw: str
    telemetry: LLMTelemetry


class KamiLLM(ABC):
    """Abstract contract for Kami language models."""

    @abstractmethod
    async def chat_structured(
        self,
        *,
        model: str,
        messages: list[dict[str, str]],
        schema: type[T],
        temperature: float = 0.2,
        max_tokens: int = 4096,
    ) -> LLMCallResult[T]:
        """Return a parsed Pydantic instance from the LLM response."""


class NvidiaNimLLM(KamiLLM):
    """NVIDIA NIM LLM client with retry, backoff, and telemetry."""

    def __init__(self, config: AgentConfig, model: str) -> None:
        self._config = config
        self._model = model
        self._base_url = config.llm_base_url
        self._headers = {
            "Authorization": f"Bearer {config.nvidia_api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    async def chat_structured(
        self,
        *,
        model: str,
        messages: list[dict[str, str]],
        schema: type[T],
        temperature: float = 0.2,
        max_tokens: int = 8192,
    ) -> LLMCallResult[T]:
        last_error: Exception | None = None
        for attempt in range(1, self._config.max_retries + 1):
            start = time.perf_counter()
            try:
                raw_result = await self._call_once_telemetry(
                    model=model,
                    messages=messages,
                    schema=schema,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    attempt=attempt,
                )
                latency_ms = (time.perf_counter() - start) * 1000.0
                telemetry = replace(
                    raw_result.telemetry,
                    latency_ms=latency_ms,
                    attempt=attempt,
                )
                # Always return a result with telemetry attached, even if parsing
                # failed, so nodes can record telemetry before handling the error.
                return LLMCallResult(
                    parsed=raw_result.parsed,
                    raw=raw_result.raw,
                    telemetry=telemetry,
                )
            except (
                httpx.HTTPStatusError,
                httpx.TimeoutException,
                json.JSONDecodeError,
            ) as exc:
                # Network/HTTP errors are retried; parsing errors are not.
                last_error = exc
                if attempt < self._config.max_retries and self._is_retriable(exc):
                    delay = self._config.base_delay_seconds * (2 ** (attempt - 1))
                    delay += random.uniform(0, 0.1 * delay)
                    await asyncio.sleep(delay)
                    continue
                raise
        assert last_error is not None
        raise last_error

    async def _call_once_telemetry(
        self,
        *,
        model: str,
        messages: list[dict[str, str]],
        schema: type[T],
        temperature: float,
        max_tokens: int,
        attempt: int,
    ) -> _RawLLMResult[T]:
        """Execute one HTTP call and capture telemetry immediately after response."""
        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max(1500, max_tokens),
            "stream": False,
            "response_format": {"type": "json_object"},
        }
        # Request a reasoning budget so reasoning models reserve enough tokens
        # for the final JSON content instead of spending everything on reasoning.
        # NVIDIA NIM expects this as a top-level field, not nested under extra_body.
        with contextlib.suppress(TypeError, ValueError):
            payload["reasoning_budget"] = 1024
        async with httpx.AsyncClient(timeout=self._config.timeout_seconds) as client:
            response = await client.post(
                f"{self._base_url}/chat/completions",
                headers=self._headers,
                json=payload,
            )
            response.raise_for_status()
            data = response.json()

        choices = data.get("choices", [])
        if not choices:
            raise ValueError(f"NVIDIA NIM returned no choices: {data}")
        message = choices[0].get("message", {})
        content = message.get("content")
        # Capture telemetry even when content is empty (reasoning models may
        # return content=None with reasoning_content instead). Parsing will
        # handle the empty case downstream.
        if content is None:
            content = ""

        usage = data.get("usage", {})
        input_tokens = int(usage.get("prompt_tokens", 0))
        output_tokens = int(usage.get("completion_tokens", 0))

        # Telemetry is captured immediately after receiving the server response,
        # *before* JSON/Pydantic parsing, so metrics are not lost if validation fails.
        telemetry = LLMTelemetry(
            model=model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            latency_ms=0.0,
            attempt=attempt,
        )

        raw = str(content)

        # Strip reasoning blocks emitted by reasoning models (e.g. Nemotron).
        cleaned = re.sub(r"<think>.*?</think>", "", raw, flags=re.DOTALL).strip()
        # Strip Markdown code fences.
        cleaned = re.sub(r"```json\s*", "", cleaned)
        cleaned = re.sub(r"```\s*$", "", cleaned).strip()

        # Try direct Pydantic parse first, then fall back to JSON extraction.
        parsed: T | None = None
        parse_error: str | None = None
        try:
            parsed = schema.model_validate_json(cleaned)
        except Exception as exc:
            parse_error = str(exc)
            try:
                extracted = self._extract_json(cleaned)
                parsed = schema.model_validate(extracted)
            except Exception as exc2:
                parse_error = f"{parse_error}; {exc2}"
                parsed = None

        if parsed is None:
            preview = cleaned[:300]
            raise ValueError(
                f"could not parse LLM output into {schema.__name__} "
                f"(last error: {parse_error}); raw preview: {preview}"
            )

        return _RawLLMResult(telemetry=telemetry, parsed=parsed, raw=raw)

    @staticmethod
    def _extract_json(text: str) -> dict[str, Any]:
        start = text.find("{")
        end = text.rfind("}")
        if start < 0 or end < start:
            raise ValueError("no JSON object found in LLM output")
        return cast(dict[str, Any], json.loads(text[start : end + 1]))

    @staticmethod
    def _is_retriable(exc: Exception) -> bool:
        if isinstance(exc, httpx.HTTPStatusError):
            return exc.response.status_code in {429, 500, 502, 503, 504}
        return bool(isinstance(exc, httpx.TimeoutException))


class FakeKamiLLM(KamiLLM):
    """Deterministic in-memory LLM for offline testing.

    Configure responses per model via ``responses`` dict. If no response is
    registered for a model, a default structured response is produced based on
    the schema fields.
    """

    def __init__(self, responses: dict[str, dict[str, Any]] | None = None) -> None:
        self._responses = responses or {}
        self.calls: list[dict[str, Any]] = []

    async def chat_structured(
        self,
        *,
        model: str,
        messages: list[dict[str, str]],
        schema: type[T],
        temperature: float = 0.2,
        max_tokens: int = 1024,
    ) -> LLMCallResult[T]:
        self.calls.append(
            {
                "model": model,
                "messages": messages,
                "schema": schema.__name__,
                "temperature": temperature,
                "max_tokens": max_tokens,
            }
        )
        registered = self._responses.get(model)
        if registered is not None:
            parsed = schema.model_validate(registered)
        else:
            parsed = self._default_for_schema(schema)
        telemetry = LLMTelemetry(
            model=model,
            input_tokens=sum(len(m.get("content", "")) for m in messages),
            output_tokens=128,
            latency_ms=1.0,
            attempt=1,
        )
        return LLMCallResult(parsed=parsed, raw=parsed.model_dump_json(), telemetry=telemetry)

    @staticmethod
    def _default_for_schema(schema: type[T]) -> T:
        # Best-effort default: provide required fields with sensible defaults.
        defaults: dict[str, Any] = {}
        for field_name, field_info in schema.model_fields.items():
            if field_info.is_required():
                annotation = field_info.annotation
                if isinstance(annotation, type):
                    if annotation is str:
                        defaults[field_name] = "default"
                    elif annotation is int:
                        defaults[field_name] = 0
                    elif annotation is bool:
                        defaults[field_name] = False
                    elif annotation is float:
                        defaults[field_name] = 0.0
                    else:
                        defaults[field_name] = None
        return schema.model_validate(defaults)


__all__ = [
    "FakeKamiLLM",
    "KamiLLM",
    "LLMCallResult",
    "LLMTelemetry",
    "NvidiaNimLLM",
]
