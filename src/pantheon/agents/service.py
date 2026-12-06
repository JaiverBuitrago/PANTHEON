"""Kami governance service: bridges LangGraph governance with Phase 1 WorldService."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, cast
from uuid import UUID

from pantheon.agents.config import AgentConfig
from pantheon.agents.graph import build_governance_graph
from pantheon.agents.llm import FakeKamiLLM, KamiLLM, NvidiaNimLLM
from pantheon.agents.state import GovernanceState
from pantheon.agents.tools import get_governance_history, get_world_overview
from pantheon.memory.sqlite import SQLiteWorldRepository
from pantheon.simulation.models import SimulationScenario
from pantheon.world.immutable import thaw_value
from pantheon.world.models import (
    ActionProposal,
    DecisionRecord,
    DecisionResult,
    EvaluationRecord,
)
from pantheon.world.repository import WorldRepository
from pantheon.world.service import WorldService


class KamiGovernanceService:
    """Orchestrate Kami governance turns and execute approved proposals via WorldService."""

    def __init__(
        self,
        repository: WorldRepository,
        config: AgentConfig,
        world_service: WorldService | None = None,
        sama_llm: KamiLLM | None = None,
        naturaleza_llm: KamiLLM | None = None,
        orden_llm: KamiLLM | None = None,
    ) -> None:
        self._repository = repository
        self._config = config
        self._world_service = world_service or WorldService(repository)

        self._sama_llm = sama_llm or NvidiaNimLLM(config, config.kami_sama_model)
        self._naturaleza_llm = naturaleza_llm or NvidiaNimLLM(config, config.kami_naturaleza_model)
        self._orden_llm = orden_llm or NvidiaNimLLM(config, config.kami_orden_model)

        self._graph = build_governance_graph(
            config,
            sama_llm=self._sama_llm,
            sama_model_name=config.kami_sama_model,
            naturaleza_llm=self._naturaleza_llm,
            naturaleza_model_name=config.kami_naturaleza_model,
            orden_llm=self._orden_llm,
            orden_model_name=config.kami_orden_model,
        )

    async def run_governance_turn(
        self,
        *,
        world_id: UUID,
        cycle: int,
        version: int,
        world_summary: dict[str, Any],
    ) -> dict[str, Any]:
        """Run one full governance turn: propose, evaluate, decide, execute.

        Reads the current WorldState from the repository to obtain the real
        cycle and version, and enriches the world_summary with species status
        (extinct/critical/active) so the Kamis can see the actual ecosystem.
        """
        # Read the real current state from the repository.
        with self._repository.read_transaction():
            current_state = self._repository.get_world_state(world_id)
        if current_state is None:
            raise ValueError(f"world state not found for {world_id}")

        real_cycle = current_state.cycle
        real_version = current_state.version

        # Build a rich world_summary from the current state if not provided.
        if not world_summary:
            world_summary = get_world_overview(
                world_id, cast(SQLiteWorldRepository, self._repository)
            )
            # Add species_kind_map from the scenario configuration so Kami Sama
            # can translate introduce_population proposals with the correct
            # species kind (plant vs herbivore vs predator).
            world = self._repository.get_world(world_id)
            if world is not None:
                scenario_raw = world.configuration.settings.get("simulation")
                if isinstance(scenario_raw, Mapping):
                    scenario = SimulationScenario.model_validate(thaw_value(scenario_raw))
                    world_summary["species_kind_map"] = {
                        s.species_id: s.kind.value for s in scenario.species
                    }

        # Inject recent governance history with ecological impact deltas so the
        # Kamis can learn from past interventions.
        world_summary["recent_interventions"] = get_governance_history(
            world_id, cast(SQLiteWorldRepository, self._repository), limit=5
        )["interventions"]

        raw_state = await self._graph.ainvoke(
            GovernanceState(
                world_id=world_id,
                cycle=real_cycle,
                version=real_version,
                world_summary=world_summary,
            )
        )
        final_state = GovernanceState(**raw_state)

        report: dict[str, Any] = {
            "world_id": str(world_id),
            "cycle": real_cycle,
            "version": real_version,
            "errors": list(final_state.errors),
            "proposal": None,
            "naturaleza_evaluation": None,
            "orden_evaluation": None,
            "decision": None,
            "executed": False,
            "telemetry": self._collect_telemetry(final_state),
        }

        proposal_data = final_state.naturaleza_proposal
        if proposal_data is None:
            if final_state.errors:
                # LLM parsing/execution error: not a voluntary no_action.
                report["decision"] = {
                    "result": "error",
                    "reason": "; ".join(final_state.errors),
                }
                return report
            # no_action: not a rejection, not an error. Clean semantics.
            report["decision"] = {
                "result": "no_action",
                "reason": final_state.sama_reason
                or "Ecosistema estable, sin intervención requerida.",
            }
            return report

        proposal = ActionProposal.model_validate(proposal_data)
        report["proposal"] = {
            "proposal_id": str(proposal.proposal_id),
            "proposer": proposal.proposer,
            "action_type": proposal.action.action_type.value,
            "description": proposal.description,
            "base_world_version": proposal.base_world_version,
        }

        # Register the proposal in the repository before evaluations can reference it.
        try:
            self._world_service.submit_proposal(proposal)
        except Exception as exc:
            report["errors"].append(f"proposal registration failed: {exc}")
            return report

        # Record evaluations through WorldService (Phase 1 transactional flow)
        for label, eval_data in (
            ("naturaleza", final_state.naturaleza_evaluation),
            ("orden", final_state.orden_evaluation),
        ):
            if eval_data is not None:
                evaluation = EvaluationRecord.model_validate(eval_data)
                try:
                    self._world_service.record_evaluation(evaluation)
                    report[f"{label}_evaluation"] = {
                        "evaluation_id": str(evaluation.evaluation_id),
                        "proposal_id": str(evaluation.proposal_id),
                        "evaluator": evaluation.evaluator,
                        "result": evaluation.result.value,
                        "justification": evaluation.justification,
                    }
                except Exception as exc:
                    report["errors"].append(f"evaluation failed for {label}: {exc}")

        # Record the Kami Sama decision.
        # Fase 1 contract: DecisionRecord.evaluation_ids must have len >= 1.
        decision_record_data = final_state.decision_record
        if decision_record_data is None:
            evaluation_ids: list[UUID] = []
            if final_state.naturaleza_evaluation is not None:
                ev = EvaluationRecord.model_validate(final_state.naturaleza_evaluation)
                evaluation_ids.append(ev.evaluation_id)
            if final_state.orden_evaluation is not None:
                ev = EvaluationRecord.model_validate(final_state.orden_evaluation)
                evaluation_ids.append(ev.evaluation_id)

            if not evaluation_ids:
                # Cannot build a valid DecisionRecord without at least one evaluation.
                report["decision"] = {
                    "result": "error",
                    "reason": "No hay evaluaciones registradas para tomar una decisión.",
                }
                return report

            decision_result = (
                final_state.sama_decision
                if final_state.sama_decision is not None
                else DecisionResult.REJECTED
            )
            decision_record = DecisionRecord(
                proposal_id=proposal.proposal_id,
                result=decision_result,
                decided_by="kami_sama",
                evaluation_ids=tuple(evaluation_ids),
                reason=final_state.sama_reason or "",
            )
        else:
            decision_record = DecisionRecord.model_validate(decision_record_data)

        try:
            self._world_service.record_decision(decision_record)
            report["decision"] = {
                "decision_id": str(decision_record.decision_id),
                "proposal_id": str(proposal.proposal_id),
                "result": decision_record.result.value,
                "reason": decision_record.reason,
            }
        except Exception as exc:
            report["errors"].append(f"decision failed: {exc}")
            report["decision"] = {
                "result": decision_record.result.value,
                "reason": final_state.sama_reason or "",
                "error": str(exc),
            }
            return report

        # Execute approved proposal atomically through WorldService
        if decision_record.result is DecisionResult.APPROVED:
            try:
                execution = self._world_service.execute_proposal(world_id, proposal.proposal_id)
                report["executed"] = True
                report["execution"] = {
                    "execution_id": str(execution.execution_id),
                    "proposal_id": str(proposal.proposal_id),
                    "resulting_version": execution.resulting_state.version,
                    "resulting_cycle": execution.resulting_state.cycle,
                }
            except Exception as exc:
                report["errors"].append(f"execution failed: {exc}")
                report["executed"] = False

        return report

    def _collect_telemetry(self, final_state: GovernanceState) -> dict[str, Any]:
        telemetries: list[dict[str, Any]] = []
        for label, key in (
            ("kami_sama", "telemetry_sama"),
            ("kami_naturaleza", "telemetry_naturaleza"),
            ("kami_orden", "telemetry_orden"),
        ):
            tlm = getattr(final_state, key, None)
            if tlm is not None:
                telemetries.append({"node": label, **tlm})
        return {"calls": telemetries}

    @classmethod
    def with_fake_llm(
        cls,
        repository: WorldRepository,
        config: AgentConfig,
        responses: dict[str, dict[str, Any]] | None = None,
    ) -> KamiGovernanceService:
        """Create a service with FakeKamiLLM for offline testing."""
        fake = FakeKamiLLM(responses)
        return cls(
            repository=repository,
            config=config,
            sama_llm=fake,
            naturaleza_llm=fake,
            orden_llm=fake,
        )


__all__ = ["KamiGovernanceService"]
