"""LangGraph state shared across all Kami governance nodes."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from pantheon.world.models import DecisionResult, EvaluationResult


@dataclass(kw_only=True)
class GovernanceState:
    """Mutable graph state carried between Kami nodes during one governance turn."""

    world_id: UUID
    cycle: int
    version: int
    world_summary: dict[str, Any] = field(default_factory=dict)

    # Proposal data (serialized as dict for LangGraph compatibility)
    naturaleza_proposal: dict[str, Any] | None = None

    # Evaluation results (convenience view)
    naturaleza_result: EvaluationResult | None = None
    orden_result: EvaluationResult | None = None

    # Evaluation records (serialized as dict for LangGraph compatibility)
    naturaleza_evaluation: dict[str, Any] | None = None
    orden_evaluation: dict[str, Any] | None = None

    # Final decision by Kami Sama
    sama_decision: DecisionResult | None = None
    sama_reason: str = ""
    decision_record: dict[str, Any] | None = None

    # LLM outputs (raw text for auditability)
    naturaleza_llm_output: str = ""
    orden_llm_output: str = ""
    sama_llm_output: str = ""

    # Telemetry per node (model, tokens, latency)
    telemetry_sama: dict[str, Any] | None = None
    telemetry_naturaleza: dict[str, Any] | None = None
    telemetry_orden: dict[str, Any] | None = None

    # Errors raised during the governance turn
    errors: list[str] = field(default_factory=list)

    def add_error(self, message: str) -> None:
        """Record a non-fatal error and continue the graph when possible."""
        self.errors.append(message)

    @property
    def has_proposals(self) -> bool:
        return self.naturaleza_proposal is not None

    @property
    def all_evaluated(self) -> bool:
        return self.naturaleza_result is not None and self.orden_result is not None
