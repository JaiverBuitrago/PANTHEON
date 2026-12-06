"""Bucle autónomo: simulación determinista + gobernanza de los Kamis.

Intercala ciclos del motor ecológico (`pantheon.simulation`) con turnos de
gobernanza de los Kamis (`pantheon.agents`), manteniendo la separación modular
entre ambos paquetes. Los Kamis nunca escriben directamente en el estado del
mundo: solo emiten propuestas que `WorldService` valida, decide y ejecuta de
forma atómica (Fase 1).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import UUID

from pantheon.agents.service import KamiGovernanceService
from pantheon.agents.tools import get_world_overview
from pantheon.simulation import SimulationService


@dataclass(frozen=True, slots=True)
class AutonomousConfig:
    """Configuración del bucle autónomo de gobernanza."""

    total_cycles: int
    govern_every: int | None = None
    govern_on_alert: bool = True
    max_governance_turns: int = 10
    cooldown_cycles: int = 5


@dataclass(slots=True)
class GovernanceIntervention:
    """Registro de una intervención de los Kamis en un ciclo dado."""

    cycle: int
    proposal: dict[str, Any] | None
    naturaleza_evaluation: dict[str, Any] | None
    orden_evaluation: dict[str, Any] | None
    decision: dict[str, Any] | None
    executed: bool
    errors: list[str]
    telemetry: dict[str, Any]


def _has_critical_event(events: list[Any]) -> bool:
    """Devuelve True si alguno de los eventos es crítico (extinción de población)."""
    return any(getattr(event, "event_type", "") == "population.extinct" for event in events)


def _has_critical_species(overview: dict[str, Any]) -> bool:
    """Devuelve True si alguna especie animal está en estado crítico."""
    for species in overview.get("species_status", []):
        if species.get("species_kind") != "plant" and species.get("status") == "critical":
            return True
    return False


async def run_autonomous_simulation(
    service: KamiGovernanceService,
    *,
    world_id: UUID,
    total_cycles: int,
    govern_every: int | None = None,
    govern_on_alert: bool = True,
    max_governance_turns: int = 10,
    cooldown_cycles: int = 5,
    world_summary: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Ejecuta una simulación autónoma intercalando ciclos del motor y gobernanza.

    Flujo:
    1. Avanza un ciclo determinista del motor.
    2. Evalúa si debe dispararse gobernanza (intervalo o alerta ecológica).
    3. Si corresponde y hay presupuesto, ejecuta un turno de gobernanza completo
       (Proposal → Evaluation → Decision → Execution) vía WorldService.
    4. Repite hasta completar ``total_cycles``.

    Respeta ``cooldown_cycles`` entre turnos de gobernanza y ``max_governance_turns``
    como presupuesto de seguridad para no saturar la API en la nube.

    Retorna un reporte consolidado JSON-serializable con hitos, intervenciones
    y telemetría acumulada.
    """
    sim_service = SimulationService(service._repository)

    interventions: list[GovernanceIntervention] = []
    governance_turns = 0
    last_governance_cycle = -cooldown_cycles - 1  # Permite gobernanza en ciclo 0
    total_input_tokens = 0
    total_output_tokens = 0
    total_latency_ms = 0.0

    # Estado inicial como hito 0
    with service._repository.read_transaction():
        initial_state = service._repository.get_world_state(world_id)
    if initial_state is None:
        raise ValueError(f"world state not found for {world_id}")

    milestones: list[dict[str, Any]] = [
        {
            "cycle": 0,
            "version": initial_state.version,
            "resources": {
                rt: {"quantity": float(r.quantity), "unit": r.unit}
                for rt, r in initial_state.resources.items()
            },
            "species_status": [],
        }
    ]

    for cycle in range(1, total_cycles + 1):
        # 1. Avanzar un ciclo determinista del motor.
        cycle_record = sim_service.advance_cycle(world_id)

        # 2. Detectar alerta ecológica.
        alert_triggered = False
        if govern_on_alert:
            if _has_critical_event(list(cycle_record.events)):
                alert_triggered = True
            else:
                overview = get_world_overview(
                    world_id,
                    service._repository,  # type: ignore[arg-type]
                )
                if _has_critical_species(overview):
                    alert_triggered = True

        # 3. Decidir si disparar gobernanza.
        should_govern = (
            (govern_every is not None and cycle % govern_every == 0) or alert_triggered
        ) and cycle > last_governance_cycle + cooldown_cycles

        # 4. Ejecutar turno de gobernanza si corresponde y hay presupuesto.
        if should_govern and governance_turns < max_governance_turns:
            ws = world_summary if world_summary is not None else {}
            governance_report = await service.run_governance_turn(
                world_id=world_id,
                cycle=cycle,
                version=cycle,
                world_summary=ws,
            )

            telemetry = governance_report.get("telemetry", {})
            for call in telemetry.get("calls", []):
                total_input_tokens += call.get("input_tokens", 0)
                total_output_tokens += call.get("output_tokens", 0)
                total_latency_ms += call.get("latency_ms", 0.0)

            intervention = GovernanceIntervention(
                cycle=cycle,
                proposal=governance_report.get("proposal"),
                naturaleza_evaluation=governance_report.get("naturaleza_evaluation"),
                orden_evaluation=governance_report.get("orden_evaluation"),
                decision=governance_report.get("decision"),
                executed=governance_report.get("executed", False),
                errors=list(governance_report.get("errors", [])),
                telemetry=telemetry,
            )
            interventions.append(intervention)
            governance_turns += 1
            last_governance_cycle = cycle

        # 5. Hito cada 10 ciclos o al final.
        if cycle % 10 == 0 or cycle == total_cycles:
            overview = get_world_overview(
                world_id,
                service._repository,  # type: ignore[arg-type]
            )
            milestones.append(
                {
                    "cycle": cycle,
                    "version": overview.get("version", cycle),
                    "resources": overview.get("resources", {}),
                    "species_status": overview.get("species_status", []),
                    "registered_species": overview.get("registered_species", []),
                    "ecological_trends": overview.get("ecological_trends", {}),
                }
            )

    return {
        "world_id": str(world_id),
        "total_cycles": total_cycles,
        "final_cycle": total_cycles,
        "governance_turns": governance_turns,
        "interventions": [
            {
                "cycle": iv.cycle,
                "proposal": iv.proposal,
                "naturaleza_evaluation": iv.naturaleza_evaluation,
                "orden_evaluation": iv.orden_evaluation,
                "decision": iv.decision,
                "executed": iv.executed,
                "errors": iv.errors,
                "telemetry": iv.telemetry,
            }
            for iv in interventions
        ],
        "milestones": milestones,
        "telemetry": {
            "total_governance_calls": len(interventions),
            "total_input_tokens": total_input_tokens,
            "total_output_tokens": total_output_tokens,
            "total_latency_ms": round(total_latency_ms, 2),
        },
    }


__all__ = [
    "AutonomousConfig",
    "GovernanceIntervention",
    "run_autonomous_simulation",
]
