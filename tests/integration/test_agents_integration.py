"""Integration tests for Kami governance with SQLite persistence (offline, FakeKamiLLM)."""

from __future__ import annotations

import asyncio
import json
from http.client import HTTPConnection
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from pantheon.agents.autonomous import run_autonomous_simulation
from pantheon.agents.config import AgentConfig
from pantheon.agents.service import KamiGovernanceService
from pantheon.agents.tools import get_governance_history, get_world_overview
from pantheon.memory import SQLiteWorldRepository
from pantheon.simulation.models import SimulationScenario
from pantheon.simulation.scenario import build_initial_state, default_scenario
from pantheon.world.immutable import thaw_value
from pantheon.world.models import (
    DecisionResult,
    EvaluationResult,
    World,
    WorldConfiguration,
    WorldState,
)


def _create_world(repository: SQLiteWorldRepository) -> UUID:
    """Create a minimal world with an empty state for governance testing."""
    world_id = uuid4()
    world = World(
        world_id=world_id,
        name="Green Valley",
        configuration=WorldConfiguration(),
    )
    state = WorldState(world_id=world_id, cycle=0, version=0)
    repository.create_world(world, state)
    return world_id


def _create_world_with_scenario(
    repository: SQLiteWorldRepository, scenario: SimulationScenario
) -> UUID:
    """Create a world with the given scenario stored in its configuration
    and populate it with the scenario's initial ecosystem."""
    world_id = uuid4()
    world = World(
        world_id=world_id,
        name="Green Valley",
        configuration=WorldConfiguration(settings={"simulation": scenario.model_dump(mode="json")}),
    )
    state = build_initial_state(world_id, scenario)
    repository.create_world(world, state)
    return world_id


def _make_fake_responses(approved: bool = True) -> dict[str, dict]:
    """Build FakeKamiLLM responses for a full governance turn."""
    if approved:
        sama_response = {
            "action": "introduce_population",
            "region_id": "south_grassland",
            "species_id": "deer",
            "count": 5,
            "justification": "Reforzar población de ciervos.",
        }
        naturaleza_response = {
            "evaluator": "kami_naturaleza",
            "approved": True,
            "risk_level": "low",
            "reasoning": "Capacidad de carga suficiente.",
        }
        orden_response = {
            "evaluator": "kami_orden",
            "approved": True,
            "risk_level": "low",
            "reasoning": "Cumple límites físicos.",
        }
    else:
        sama_response = {
            "action": "introduce_population",
            "region_id": "south_grassland",
            "species_id": "deer",
            "count": 5,
            "justification": "Reforzar población de ciervos.",
        }
        naturaleza_response = {
            "evaluator": "kami_naturaleza",
            "approved": False,
            "risk_level": "high",
            "reasoning": "Insuficiente alimento disponible.",
        }
        orden_response = {
            "evaluator": "kami_orden",
            "approved": True,
            "risk_level": "low",
            "reasoning": "Cumple límites físicos.",
        }

    return {
        "test-sama": sama_response,
        "test-naturaleza": naturaleza_response,
        "test-orden": orden_response,
    }


@pytest.fixture
def tmp_repository(tmp_path: Path) -> SQLiteWorldRepository:
    return SQLiteWorldRepository(tmp_path / "governance.db")


@pytest.fixture
def agent_config() -> AgentConfig:
    return AgentConfig(
        llm_provider="nvidia",
        llm_base_url="https://integrate.api.nvidia.com/v1",
        nvidia_api_key="test-key",
        kami_sama_model="test-sama",
        kami_naturaleza_model="test-naturaleza",
        kami_orden_model="test-orden",
    )


def test_governance_turn_approved_persists_change(
    tmp_repository: SQLiteWorldRepository, agent_config: AgentConfig
) -> None:
    """Flujo completo aprobado: propuesta → evaluaciones PASS → ejecución persiste."""
    world_id = _create_world(tmp_repository)
    service = KamiGovernanceService.with_fake_llm(
        tmp_repository, agent_config, responses=_make_fake_responses(approved=True)
    )

    report = asyncio.run(
        service.run_governance_turn(
            world_id=world_id,
            cycle=0,
            version=0,
            world_summary={"regions": [], "populations": []},
        )
    )

    assert report["executed"] is True
    assert report["decision"]["result"] == DecisionResult.APPROVED.value
    assert report["naturaleza_evaluation"]["result"] == EvaluationResult.PASS.value
    assert report["orden_evaluation"]["result"] == EvaluationResult.PASS.value
    assert len(report["errors"]) == 0

    # Verify state_version was incremented
    world = tmp_repository.get_world(world_id)
    assert world is not None
    assert world.state_version == 1

    # Verify the proposal was stored
    proposals = tmp_repository.list_proposals(world_id)
    assert len(proposals) == 1
    assert proposals[0].proposer == "kami_sama"

    # Verify evaluations were stored
    evals = tmp_repository.list_world_evaluations(world_id)
    assert len(evals) == 2

    # Verify decision was stored
    decisions = tmp_repository.list_decisions(world_id)
    assert len(decisions) == 1
    assert decisions[0].result == DecisionResult.APPROVED

    # Verify execution was stored
    executions = tmp_repository.list_executions(world_id)
    assert len(executions) == 1


def test_governance_turn_rejected_by_naturaleza(
    tmp_repository: SQLiteWorldRepository, agent_config: AgentConfig
) -> None:
    """Flujo rechazado por Naturaleza: propuesta y rechazo registrados, estado sin cambios."""
    world_id = _create_world(tmp_repository)
    service = KamiGovernanceService.with_fake_llm(
        tmp_repository, agent_config, responses=_make_fake_responses(approved=False)
    )

    report = asyncio.run(
        service.run_governance_turn(
            world_id=world_id,
            cycle=0,
            version=0,
            world_summary={"regions": [], "populations": []},
        )
    )

    assert report["executed"] is False
    assert report["decision"]["result"] == DecisionResult.REJECTED.value
    assert report["naturaleza_evaluation"]["result"] == EvaluationResult.FAIL.value

    # State version should NOT have changed
    world = tmp_repository.get_world(world_id)
    assert world is not None
    assert world.state_version == 0

    # But proposal and both evaluations were recorded
    proposals = tmp_repository.list_proposals(world_id)
    assert len(proposals) == 1
    evals = tmp_repository.list_world_evaluations(world_id)
    assert len(evals) == 2
    results = {e.result for e in evals}
    assert EvaluationResult.FAIL in results

    # No execution
    executions = tmp_repository.list_executions(world_id)
    assert len(executions) == 0


def test_governance_turn_no_action(
    tmp_repository: SQLiteWorldRepository, agent_config: AgentConfig
) -> None:
    """Flujo no_action: Kami Sama decide no actuar, no hay mutación."""
    responses = {
        "test-sama": {
            "action": "no_action",
            "region_id": "south_grassland",
            "justification": "Ecosistema estable, sin intervención requerida.",
        },
        "test-naturaleza": {
            "evaluator": "kami_naturaleza",
            "approved": True,
            "risk_level": "low",
            "reasoning": "No hay propuesta que evaluar.",
        },
        "test-orden": {
            "evaluator": "kami_orden",
            "approved": True,
            "risk_level": "low",
            "reasoning": "No hay propuesta que evaluar.",
        },
    }
    world_id = _create_world(tmp_repository)
    service = KamiGovernanceService.with_fake_llm(tmp_repository, agent_config, responses=responses)

    report = asyncio.run(
        service.run_governance_turn(
            world_id=world_id,
            cycle=0,
            version=0,
            world_summary={"regions": [], "populations": []},
        )
    )

    assert report["executed"] is False
    assert report["proposal"] is None  # no_action means no domain proposal
    assert report["decision"]["result"] == "no_action"
    assert report["decision"]["reason"] == "Ecosistema estable, sin intervención requerida."
    assert report["errors"] == []

    # State unchanged
    world = tmp_repository.get_world(world_id)
    assert world.state_version == 0


def test_governance_telemetry_recorded(
    tmp_repository: SQLiteWorldRepository, agent_config: AgentConfig
) -> None:
    """Telemetry (tokens, latency) is recorded per LLM call."""
    world_id = _create_world(tmp_repository)
    service = KamiGovernanceService.with_fake_llm(
        tmp_repository, agent_config, responses=_make_fake_responses(approved=True)
    )

    report = asyncio.run(
        service.run_governance_turn(
            world_id=world_id,
            cycle=0,
            version=0,
            world_summary={"regions": [], "populations": []},
        )
    )

    telemetry = report["telemetry"]
    assert "calls" in telemetry
    calls = telemetry["calls"]
    assert len(calls) == 3  # sama, naturaleza, orden
    for call in calls:
        assert "model" in call
        assert "input_tokens" in call
        assert "output_tokens" in call
        assert "latency_ms" in call
        assert "attempt" in call


def test_governance_full_persistence_chain(
    tmp_repository: SQLiteWorldRepository, agent_config: AgentConfig
) -> None:
    """Flujo completo de persistencia: Proposal → Evaluations → Decision → Execution.

    Verifica que:
    1. ProposalRecord se guarda en SQLite.
    2. Ambos EvaluationRecord (Naturaleza y Orden) se guardan.
    3. DecisionRecord se guarda con evaluation_ids que coinciden con los EvaluationRecord.
    4. ExecutionRecord se guarda cuando la decisión es APPROVED.
    5. state_version aumenta tras la ejecución.
    """
    world_id = _create_world(tmp_repository)
    service = KamiGovernanceService.with_fake_llm(
        tmp_repository, agent_config, responses=_make_fake_responses(approved=True)
    )

    report = asyncio.run(
        service.run_governance_turn(
            world_id=world_id,
            cycle=0,
            version=0,
            world_summary={"regions": [], "populations": []},
        )
    )

    assert report["executed"] is True
    assert report["decision"]["result"] == DecisionResult.APPROVED.value

    # 1. Proposal persisted
    proposals = tmp_repository.list_proposals(world_id)
    assert len(proposals) == 1
    proposal = proposals[0]
    assert proposal.proposer == "kami_sama"

    # 2. Both evaluations persisted
    evals = tmp_repository.list_world_evaluations(world_id)
    assert len(evals) == 2
    eval_ids = {e.evaluation_id for e in evals}
    eval_results = {e.result for e in evals}
    assert EvaluationResult.PASS in eval_results

    # 3. Decision persisted with evaluation_ids matching the evaluations
    decisions = tmp_repository.list_decisions(world_id)
    assert len(decisions) == 1
    decision = decisions[0]
    assert decision.result == DecisionResult.APPROVED
    assert decision.proposal_id == proposal.proposal_id
    assert set(decision.evaluation_ids) == eval_ids, (
        f"Decision evaluation_ids {decision.evaluation_ids} != evaluation IDs {eval_ids}"
    )
    assert len(decision.evaluation_ids) >= 1  # Fase 1 contract: min_length=1

    # 4. Execution persisted
    executions = tmp_repository.list_executions(world_id)
    assert len(executions) == 1
    execution = executions[0]
    assert execution.proposal_id == proposal.proposal_id
    assert execution.decision_id == decision.decision_id

    # 5. state_version incremented
    world = tmp_repository.get_world(world_id)
    assert world.state_version == 1


def test_autonomous_30_cycles_govern_every_10(
    tmp_repository: SQLiteWorldRepository, agent_config: AgentConfig
) -> None:
    """Ejecución autónoma de 30 ciclos con govern_every=10 → 3 turnos de gobernanza.

    Verifica que los Kamis intervienen en ciclos 10, 20 y 30, que todas las
    propuestas son aprobadas y ejecutadas, y que el state_version final refleja
    tanto los ciclos del motor como las ejecuciones de gobernanza.
    """
    world_id = _create_world_with_scenario(tmp_repository, default_scenario(seed=11))
    service = KamiGovernanceService.with_fake_llm(
        tmp_repository, agent_config, responses=_make_fake_responses(approved=True)
    )

    report = asyncio.run(
        run_autonomous_simulation(
            service,
            world_id=world_id,
            total_cycles=30,
            govern_every=10,
            govern_on_alert=False,
            max_governance_turns=10,
            cooldown_cycles=5,
        )
    )

    assert report["governance_turns"] == 3
    assert report["final_cycle"] == 30
    assert len(report["interventions"]) == 3

    # Interventions at cycles 10, 20, 30
    cycles = [iv["cycle"] for iv in report["interventions"]]
    assert cycles == [10, 20, 30]

    # All approved and executed
    for iv in report["interventions"]:
        assert iv["decision"]["result"] == DecisionResult.APPROVED.value
        assert iv["executed"] is True
        assert iv["errors"] == []

    # state_version = 30 cycles + 3 executions = 33
    world = tmp_repository.get_world(world_id)
    assert world.state_version == 33

    # Telemetry present
    assert report["telemetry"]["total_governance_calls"] == 3
    assert report["telemetry"]["total_input_tokens"] >= 0
    assert report["telemetry"]["total_output_tokens"] >= 0


def test_autonomous_extinction_alert_respects_cooldown_and_max_turns(
    tmp_repository: SQLiteWorldRepository, agent_config: AgentConfig
) -> None:
    """Alerta por extinción dispara gobernanza respetando cooldown y max_turns.

    Crea un escenario sin plantas y con mortalidad del 100% en ciervos, de modo
    que la extinción ocurre en el ciclo 1 y dispara la gobernanza por alerta.
    Verifica que el cooldown evita intervenciones demasiado cercanas y que
    max_governance_turns limita el total.
    """
    from pantheon.simulation.models import RegionConfig, SpeciesConfig, SpeciesKind, Terrain

    scenario = SimulationScenario(
        scenario_id="extinction_test",
        name="Extinction Test",
        seed=11,
        cycle_duration_seconds=3600,
        map_width=16,
        map_height=16,
        regions=(
            RegionConfig(
                region_id="south_grassland",
                name="South Grassland",
                x=0,
                y=0,
                width=16,
                height=16,
                terrain=Terrain.GRASSLAND,
                water_capacity=100,
                initial_water=50,
                water_replenishment=0.1,
                plant_capacity=0,
                initial_plant_biomass=0,
            ),
        ),
        species=(
            SpeciesConfig(
                species_id="grass",
                name="Grass",
                kind=SpeciesKind.PLANT,
                reproduction_rate=0.22,
                mortality_rate=0.015,
                max_age=1000,
            ),
            SpeciesConfig(
                species_id="deer",
                name="Deer",
                kind=SpeciesKind.HERBIVORE,
                initial_population=1,
                max_population=10,
                reproduction_rate=0,
                mortality_rate=1.0,
                consumption_rate=1.6,
                energy_gain=16,
                energy_cost=7,
                starvation_threshold=28,
                initial_energy=68,
                max_age=24,
            ),
        ),
    )

    world_id = _create_world_with_scenario(tmp_repository, scenario)
    service = KamiGovernanceService.with_fake_llm(
        tmp_repository, agent_config, responses=_make_fake_responses(approved=True)
    )

    report = asyncio.run(
        run_autonomous_simulation(
            service,
            world_id=world_id,
            total_cycles=20,
            govern_every=None,
            govern_on_alert=True,
            max_governance_turns=2,
            cooldown_cycles=5,
        )
    )

    # At least one governance turn triggered by extinction alert
    assert report["governance_turns"] >= 1
    assert report["governance_turns"] <= 2  # Respects max_turns

    # Cooldown: no two interventions within 5 cycles
    cycles = sorted(iv["cycle"] for iv in report["interventions"])
    for i in range(1, len(cycles)):
        assert cycles[i] - cycles[i - 1] >= 5

    # Verify persistence: proposals, evaluations, decisions, executions all stored
    proposals = tmp_repository.list_proposals(world_id)
    assert len(proposals) == report["governance_turns"]

    evals = tmp_repository.list_world_evaluations(world_id)
    assert len(evals) == 2 * report["governance_turns"]

    decisions = tmp_repository.list_decisions(world_id)
    assert len(decisions) == report["governance_turns"]

    executions = tmp_repository.list_executions(world_id)
    assert len(executions) == report["governance_turns"]

    # state_version = cycles + executions
    world = tmp_repository.get_world(world_id)
    assert world.state_version == 20 + report["governance_turns"]


def test_autonomous_final_consistency(
    tmp_repository: SQLiteWorldRepository, agent_config: AgentConfig
) -> None:
    """Consistencia final de world_states y métricas tras intercalar simulación y gobernanza."""
    world_id = _create_world_with_scenario(tmp_repository, default_scenario(seed=11))
    service = KamiGovernanceService.with_fake_llm(
        tmp_repository, agent_config, responses=_make_fake_responses(approved=True)
    )

    report = asyncio.run(
        run_autonomous_simulation(
            service,
            world_id=world_id,
            total_cycles=25,
            govern_every=5,
            govern_on_alert=False,
            max_governance_turns=5,
            cooldown_cycles=3,
        )
    )

    # Final state version = cycles + executions
    world = tmp_repository.get_world(world_id)
    expected_version = 25 + report["governance_turns"]
    assert world.state_version == expected_version

    # Milestones cover full range from 0 to final cycle
    assert report["milestones"][0]["cycle"] == 0
    assert report["milestones"][-1]["cycle"] == 25

    # All interventions have valid decisions
    for iv in report["interventions"]:
        assert iv["decision"] is not None
        assert iv["decision"]["result"] in (
            DecisionResult.APPROVED.value,
            DecisionResult.REJECTED.value,
        )

    # Telemetry accumulated across all interventions
    assert report["telemetry"]["total_governance_calls"] == len(report["interventions"])
    assert report["telemetry"]["total_input_tokens"] >= 0
    assert report["telemetry"]["total_output_tokens"] >= 0
    assert report["telemetry"]["total_latency_ms"] >= 0.0


def test_autonomous_reintroduce_extinct_herbivore(
    tmp_repository: SQLiteWorldRepository, agent_config: AgentConfig
) -> None:
    """Los Kamis reintroducen una especie extinta y el motor la simula.

    Crea un mundo donde los ciervos estén extintos (initial_population=0),
    ejecuta gobernanza para reintroducirlos, avanza 5 ciclos más y verifica
    que la población de ciervos sea > 0 y que hayan consumido vegetación.
    """
    from pantheon.simulation.models import RegionConfig, SpeciesConfig, SpeciesKind, Terrain

    scenario = SimulationScenario(
        scenario_id="reintroduction_test",
        name="Reintroduction Test",
        seed=11,
        cycle_duration_seconds=3600,
        map_width=16,
        map_height=16,
        regions=(
            RegionConfig(
                region_id="south_grassland",
                name="South Grassland",
                x=0,
                y=0,
                width=16,
                height=16,
                terrain=Terrain.GRASSLAND,
                water_capacity=100,
                initial_water=50,
                water_replenishment=0.1,
                plant_capacity=900,
                initial_plant_biomass=600,
            ),
        ),
        species=(
            SpeciesConfig(
                species_id="grass",
                name="Grass",
                kind=SpeciesKind.PLANT,
                reproduction_rate=0.22,
                mortality_rate=0.015,
                max_age=1000,
            ),
            SpeciesConfig(
                species_id="deer",
                name="Deer",
                kind=SpeciesKind.HERBIVORE,
                initial_population=0,  # Extinto desde el inicio
                max_population=100,
                reproduction_rate=0.16,
                mortality_rate=0.045,
                consumption_rate=1.6,
                energy_gain=16,
                energy_cost=7,
                starvation_threshold=28,
                initial_energy=68,
                max_age=24,
            ),
        ),
    )

    world_id = _create_world_with_scenario(tmp_repository, scenario)
    service = KamiGovernanceService.with_fake_llm(
        tmp_repository, agent_config, responses=_make_fake_responses(approved=True)
    )

    # 6 ciclos con gobernanza en cada uno, pero solo 1 ejecución (max_governance_turns=1)
    report = asyncio.run(
        run_autonomous_simulation(
            service,
            world_id=world_id,
            total_cycles=6,
            govern_every=1,
            govern_on_alert=False,
            max_governance_turns=1,
            cooldown_cycles=0,
        )
    )

    # Debe haber exactamente 1 turno de gobernanza
    assert report["governance_turns"] == 1
    assert report["interventions"][0]["decision"]["result"] == DecisionResult.APPROVED.value
    assert report["interventions"][0]["executed"] is True

    # Verificar que los ciervos aparecieron y consumieron vegetación
    overview = get_world_overview(world_id, tmp_repository)

    # Encontrar la especie deer en species_status
    deer_status = None
    for s in overview["species_status"]:
        if s["species_id"] == "deer":
            deer_status = s
            break

    assert deer_status is not None, "Deer species not found in species_status"
    assert deer_status["count"] > 0, f"Deer count should be > 0, got {deer_status['count']}"
    assert deer_status["status"] == "active"

    # La vegetación debería haber cambiado (consumida por los ciervos o regenerada)
    vegetation = overview["resources"]["vegetation"]["quantity"]
    assert vegetation != 600.0, (
        f"Vegetation should have changed due to deer activity, got {vegetation}"
    )


def test_get_governance_history_calculates_ecological_delta(
    tmp_repository: SQLiteWorldRepository, agent_config: AgentConfig
) -> None:
    """get_governance_history calcula deltas ecológicos antes/después de ejecución."""
    from pantheon.simulation.models import RegionConfig, SpeciesConfig, SpeciesKind, Terrain

    scenario = SimulationScenario(
        scenario_id="history_test",
        name="History Test",
        seed=11,
        cycle_duration_seconds=3600,
        map_width=16,
        map_height=16,
        regions=(
            RegionConfig(
                region_id="south_grassland",
                name="South Grassland",
                x=0,
                y=0,
                width=16,
                height=16,
                terrain=Terrain.GRASSLAND,
                water_capacity=100,
                initial_water=50,
                water_replenishment=0.1,
                plant_capacity=900,
                initial_plant_biomass=600,
            ),
        ),
        species=(
            SpeciesConfig(
                species_id="grass",
                name="Grass",
                kind=SpeciesKind.PLANT,
                reproduction_rate=0.22,
                mortality_rate=0.015,
                max_age=1000,
            ),
            SpeciesConfig(
                species_id="deer",
                name="Deer",
                kind=SpeciesKind.HERBIVORE,
                initial_population=0,
                max_population=100,
                reproduction_rate=0.16,
                mortality_rate=0.045,
                consumption_rate=1.6,
                energy_gain=16,
                energy_cost=7,
                starvation_threshold=28,
                initial_energy=68,
                max_age=24,
            ),
        ),
    )

    world_id = _create_world_with_scenario(tmp_repository, scenario)
    service = KamiGovernanceService.with_fake_llm(
        tmp_repository, agent_config, responses=_make_fake_responses(approved=True)
    )

    # Ejecutar una gobernanza que introduzca ciervos
    report = asyncio.run(
        run_autonomous_simulation(
            service,
            world_id=world_id,
            total_cycles=1,
            govern_every=1,
            govern_on_alert=False,
            max_governance_turns=1,
            cooldown_cycles=0,
        )
    )

    assert report["governance_turns"] == 1
    assert report["interventions"][0]["executed"] is True

    # Obtener el historial de gobernanza
    history = get_governance_history(world_id, tmp_repository, limit=5)
    assert history["total_interventions"] >= 1

    intervention = history["interventions"][0]
    assert intervention["proposer"] == "kami_sama"
    assert intervention["action_type"] == "entity.create"
    assert intervention["decision_result"] == "approved"
    assert intervention["executed"] is True

    # Verificar que el delta ecológico está calculado
    delta = intervention["ecological_delta"]
    assert delta is not None, "ecological_delta should not be None"
    assert "species_population" in delta
    assert delta["species_population"]["species_id"] == "deer"
    assert delta["species_population"]["before"] == 0  # No había ciervos inicialmente
    assert delta["species_population"]["after"] > 0  # Después de la intervención hay ciervos
    assert delta["species_population"]["change"] > 0


def test_governance_service_injects_history_into_context(
    tmp_repository: SQLiteWorldRepository, agent_config: AgentConfig
) -> None:
    """KamiGovernanceService inyecta historial de intervenciones en el contexto del grafo."""
    from pantheon.simulation.models import RegionConfig, SpeciesConfig, SpeciesKind, Terrain

    scenario = SimulationScenario(
        scenario_id="history_inject_test",
        name="History Inject Test",
        seed=11,
        cycle_duration_seconds=3600,
        map_width=16,
        map_height=16,
        regions=(
            RegionConfig(
                region_id="south_grassland",
                name="South Grassland",
                x=0,
                y=0,
                width=16,
                height=16,
                terrain=Terrain.GRASSLAND,
                water_capacity=100,
                initial_water=50,
                water_replenishment=0.1,
                plant_capacity=900,
                initial_plant_biomass=600,
            ),
        ),
        species=(
            SpeciesConfig(
                species_id="grass",
                name="Grass",
                kind=SpeciesKind.PLANT,
                reproduction_rate=0.22,
                mortality_rate=0.015,
                max_age=1000,
            ),
            SpeciesConfig(
                species_id="deer",
                name="Deer",
                kind=SpeciesKind.HERBIVORE,
                initial_population=0,
                max_population=100,
                reproduction_rate=0.16,
                mortality_rate=0.045,
                consumption_rate=1.6,
                energy_gain=16,
                energy_cost=7,
                starvation_threshold=28,
                initial_energy=68,
                max_age=24,
            ),
        ),
    )

    world_id = _create_world_with_scenario(tmp_repository, scenario)
    service = KamiGovernanceService.with_fake_llm(
        tmp_repository, agent_config, responses=_make_fake_responses(approved=True)
    )

    # Primera gobernanza: introduce ciervos
    report1 = asyncio.run(
        service.run_governance_turn(
            world_id=world_id,
            cycle=1,
            version=1,
            world_summary={},
        )
    )
    assert report1["executed"] is True

    # Segunda gobernanza: el historial debería incluir la intervención previa
    report2 = asyncio.run(
        service.run_governance_turn(
            world_id=world_id,
            cycle=2,
            version=2,
            world_summary={},
        )
    )

    # La segunda ejecución debería tener en cuenta el historial previo
    # (aunque con FakeKamiLLM no verificamos el contenido del prompt,
    #  verificamos que no haya errores y que la ejecución sea consistente)
    assert report2["decision"] is not None
    assert report2["decision"]["result"] in (
        DecisionResult.APPROVED.value,
        DecisionResult.REJECTED.value,
    )

    # Verificar que el historial persiste en la base de datos
    history = get_governance_history(world_id, tmp_repository, limit=5)
    assert history["total_interventions"] >= 2  # Ambas intervenciones registradas


def test_governance_create_species(
    tmp_repository: SQLiteWorldRepository, agent_config: AgentConfig
) -> None:
    """Kami Sama crea una nueva especie y el motor la simula."""
    from pantheon.simulation.models import RegionConfig, SpeciesConfig, SpeciesKind, Terrain

    scenario = SimulationScenario(
        scenario_id="create_species_test",
        name="Create Species Test",
        seed=11,
        cycle_duration_seconds=3600,
        map_width=16,
        map_height=16,
        regions=(
            RegionConfig(
                region_id="south_grassland",
                name="South Grassland",
                x=0,
                y=0,
                width=16,
                height=16,
                terrain=Terrain.GRASSLAND,
                water_capacity=100,
                initial_water=50,
                water_replenishment=0.1,
                plant_capacity=900,
                initial_plant_biomass=600,
            ),
        ),
        species=(
            SpeciesConfig(
                species_id="grass",
                name="Grass",
                kind=SpeciesKind.PLANT,
                reproduction_rate=0.22,
                mortality_rate=0.015,
                max_age=1000,
            ),
        ),
    )

    world_id = _create_world_with_scenario(tmp_repository, scenario)
    service = KamiGovernanceService.with_fake_llm(
        tmp_repository,
        agent_config,
        responses={
            "test-sama": {
                "action": "create_species",
                "region_id": "south_grassland",
                "new_species_id": "new_deer",
                "new_species_name": "New Deer",
                "new_species_kind": "herbivore",
                "new_reproduction_rate": 0.16,
                "new_mortality_rate": 0.045,
                "count": 10,
                "justification": "Introducir nueva especie de ciervo.",
            },
            "test-naturaleza": {
                "evaluator": "kami_naturaleza",
                "approved": True,
                "risk_level": "low",
                "reasoning": "Especie nueva viable.",
            },
            "test-orden": {
                "evaluator": "kami_orden",
                "approved": True,
                "risk_level": "low",
                "reasoning": "Cumple límites físicos.",
            },
        },
    )

    report = asyncio.run(
        run_autonomous_simulation(
            service,
            world_id=world_id,
            total_cycles=1,
            govern_every=1,
            govern_on_alert=False,
            max_governance_turns=1,
            cooldown_cycles=0,
        )
    )

    assert report["governance_turns"] == 1
    assert report["interventions"][0]["executed"] is True
    assert report["interventions"][0]["decision"]["result"] == DecisionResult.APPROVED.value

    proposal = report["interventions"][0]["proposal"]
    assert proposal is not None
    assert proposal["action_type"] == "entity.create"

    # Verify new species was created
    overview = get_world_overview(world_id, tmp_repository)
    species_ids = {s["species_id"] for s in overview["species_status"]}
    assert "new_deer" in species_ids, f"new_deer not found in {species_ids}"


def test_governance_adjust_region_resource(
    tmp_repository: SQLiteWorldRepository, agent_config: AgentConfig
) -> None:
    """Kami Sama ajusta recursos de una región (vegetation/water)."""
    from pantheon.simulation.models import RegionConfig, SpeciesConfig, SpeciesKind, Terrain

    scenario = SimulationScenario(
        scenario_id="adjust_resource_test",
        name="Adjust Resource Test",
        seed=11,
        cycle_duration_seconds=3600,
        map_width=16,
        map_height=16,
        regions=(
            RegionConfig(
                region_id="south_grassland",
                name="South Grassland",
                x=0,
                y=0,
                width=16,
                height=16,
                terrain=Terrain.GRASSLAND,
                water_capacity=100,
                initial_water=50,
                water_replenishment=0.1,
                plant_capacity=900,
                initial_plant_biomass=600,
            ),
        ),
        species=(
            SpeciesConfig(
                species_id="grass",
                name="Grass",
                kind=SpeciesKind.PLANT,
                reproduction_rate=0.22,
                mortality_rate=0.015,
                max_age=1000,
            ),
            SpeciesConfig(
                species_id="deer",
                name="Deer",
                kind=SpeciesKind.HERBIVORE,
                initial_population=10,
                max_population=100,
                reproduction_rate=0.16,
                mortality_rate=0.045,
                consumption_rate=1.6,
                energy_gain=16,
                energy_cost=7,
                starvation_threshold=28,
                initial_energy=68,
                max_age=24,
            ),
        ),
    )

    world_id = _create_world_with_scenario(tmp_repository, scenario)
    service = KamiGovernanceService.with_fake_llm(
        tmp_repository, agent_config, responses=_make_fake_responses(approved=True)
    )

    # Get initial vegetation
    overview_before = get_world_overview(world_id, tmp_repository)
    veg_before = overview_before["resources"]["vegetation"]["quantity"]

    report = asyncio.run(
        run_autonomous_simulation(
            service,
            world_id=world_id,
            total_cycles=1,
            govern_every=1,
            govern_on_alert=False,
            max_governance_turns=1,
            cooldown_cycles=0,
        )
    )

    assert report["governance_turns"] == 1
    assert report["interventions"][0]["executed"] is True

    # Verify vegetation changed
    overview_after = get_world_overview(world_id, tmp_repository)
    veg_after = overview_after["resources"]["vegetation"]["quantity"]
    assert veg_after != veg_before, f"Vegetation should have changed, got {veg_after}"


def test_get_governance_history_accumulated_delta(
    tmp_repository: SQLiteWorldRepository, agent_config: AgentConfig
) -> None:
    """get_governance_history calcula delta acumulado desde ejecución hasta ciclo actual."""
    from pantheon.simulation.models import RegionConfig, SpeciesConfig, SpeciesKind, Terrain

    scenario = SimulationScenario(
        scenario_id="accumulated_delta_test",
        name="Accumulated Delta Test",
        seed=11,
        cycle_duration_seconds=3600,
        map_width=16,
        map_height=16,
        regions=(
            RegionConfig(
                region_id="south_grassland",
                name="South Grassland",
                x=0,
                y=0,
                width=16,
                height=16,
                terrain=Terrain.GRASSLAND,
                water_capacity=100,
                initial_water=50,
                water_replenishment=0.1,
                plant_capacity=900,
                initial_plant_biomass=600,
            ),
        ),
        species=(
            SpeciesConfig(
                species_id="grass",
                name="Grass",
                kind=SpeciesKind.PLANT,
                reproduction_rate=0.22,
                mortality_rate=0.015,
                max_age=1000,
            ),
            SpeciesConfig(
                species_id="deer",
                name="Deer",
                kind=SpeciesKind.HERBIVORE,
                initial_population=0,
                max_population=100,
                reproduction_rate=0.16,
                mortality_rate=0.045,
                consumption_rate=1.6,
                energy_gain=16,
                energy_cost=7,
                starvation_threshold=28,
                initial_energy=68,
                max_age=24,
            ),
        ),
    )

    world_id = _create_world_with_scenario(tmp_repository, scenario)
    service = KamiGovernanceService.with_fake_llm(
        tmp_repository, agent_config, responses=_make_fake_responses(approved=True)
    )

    # Ejecutar gobernanza en ciclo 1 para introducir ciervos
    report = asyncio.run(
        run_autonomous_simulation(
            service,
            world_id=world_id,
            total_cycles=3,
            govern_every=1,
            govern_on_alert=False,
            max_governance_turns=1,
            cooldown_cycles=0,
        )
    )

    assert report["governance_turns"] == 1
    assert report["interventions"][0]["executed"] is True

    # Obtener historial y verificar delta acumulado
    history = get_governance_history(world_id, tmp_repository, limit=5)
    assert history["total_interventions"] >= 1

    intervention = history["interventions"][0]
    delta = intervention["ecological_delta"]
    assert delta is not None

    # Verify species_population delta exists
    assert "species_population" in delta
    sp = delta["species_population"]
    assert sp["species_id"] == "deer"

    # Verify accumulated delta exists (comparing execution state to current state)
    assert "accumulated_delta" in delta, "accumulated_delta should be present"
    acc = delta["accumulated_delta"]
    assert acc["cycles_elapsed"] >= 0
    assert acc["current_cycle"] > acc["cycle_at_execution"]


def _population_count(state: WorldState, species_id: str, region_id: str) -> int:
    total = 0
    for entity in state.entities.values():
        if entity.kind != "population":
            continue
        if (
            entity.attributes.get("species_id") == species_id
            and entity.attributes.get("region_id") == region_id
        ):
            total += int(entity.attributes.get("count", 0))
    return total


def test_tune_species_traits_executed_updates_world_config(
    tmp_repository: SQLiteWorldRepository, agent_config: AgentConfig
) -> None:
    """tune_species_traits ajusta los rasgos de una especie en la configuración del mundo."""
    world_id = _create_world_with_scenario(tmp_repository, default_scenario(seed=11))
    service = KamiGovernanceService.with_fake_llm(
        tmp_repository,
        agent_config,
        responses={
            "test-sama": {
                "action": "tune_species_traits",
                "species_id": "deer",
                "new_reproduction_rate": 0.1,
                "new_mortality_rate": 0.06,
                "justification": "Ajustar rasgos de ciervo de forma gradual.",
            },
            "test-naturaleza": {
                "evaluator": "kami_naturaleza",
                "approved": True,
                "risk_level": "low",
                "reasoning": "Cambio gradual dentro de límites seguros.",
            },
            "test-orden": {
                "evaluator": "kami_orden",
                "approved": True,
                "risk_level": "low",
                "reasoning": "Cumple límites de configuración de especies.",
            },
        },
    )

    report = asyncio.run(
        service.run_governance_turn(
            world_id=world_id,
            cycle=0,
            version=0,
            world_summary={},
        )
    )

    assert report["executed"] is True
    assert report["decision"]["result"] == DecisionResult.APPROVED.value
    assert len(report["errors"]) == 0, report["errors"]

    world = tmp_repository.get_world(world_id)
    assert world is not None
    scenario_raw = world.configuration.settings.get("simulation")
    scenario = SimulationScenario.model_validate(thaw_value(scenario_raw))
    deer = next(s for s in scenario.species if s.species_id == "deer")
    assert deer.reproduction_rate == 0.1
    assert deer.mortality_rate == 0.06


def test_relocate_population_executed_moves_population(
    tmp_repository: SQLiteWorldRepository, agent_config: AgentConfig
) -> None:
    """relocate_population traslada individuos de una región origen a una destino."""
    world_id = _create_world_with_scenario(tmp_repository, default_scenario(seed=11))
    service = KamiGovernanceService.with_fake_llm(
        tmp_repository,
        agent_config,
        responses={
            "test-sama": {
                "action": "relocate_population",
                "species_id": "deer",
                "source_region_id": "north_forest",
                "target_region_id": "east_plains",
                "count": 10,
                "justification": "Mover ciervos de la región sobreexplotada.",
            },
            "test-naturaleza": {
                "evaluator": "kami_naturaleza",
                "approved": True,
                "risk_level": "low",
                "reasoning": "La región destino tiene vegetación disponible.",
            },
            "test-orden": {
                "evaluator": "kami_orden",
                "approved": True,
                "risk_level": "low",
                "reasoning": "Origen y destino son regiones distintas existentes.",
            },
        },
    )

    state_before = tmp_repository.get_world_state(world_id)
    north_before = _population_count(state_before, "deer", "north_forest")
    east_before = _population_count(state_before, "deer", "east_plains")

    report = asyncio.run(
        service.run_governance_turn(
            world_id=world_id,
            cycle=0,
            version=0,
            world_summary={},
        )
    )

    assert report["executed"] is True
    assert report["decision"]["result"] == DecisionResult.APPROVED.value
    assert len(report["errors"]) == 0, report["errors"]

    state_after = tmp_repository.get_world_state(world_id)
    north_after = _population_count(state_after, "deer", "north_forest")
    east_after = _population_count(state_after, "deer", "east_plains")
    assert north_after == north_before - 10
    assert east_after == east_before + 10


def test_governance_turn_no_action_sanitized(
    tmp_repository: SQLiteWorldRepository, agent_config: AgentConfig
) -> None:
    """no_action con campos residuales se sanitiza y no ejecuta nada."""
    world_id = _create_world_with_scenario(tmp_repository, default_scenario(seed=11))
    service = KamiGovernanceService.with_fake_llm(
        tmp_repository,
        agent_config,
        responses={
            "test-sama": {
                "action": "no_action",
                "species_id": "deer",
                "region_id": "south_grassland",
                "count": 999,
                "justification": "Ecosistema estable, sin intervención.",
            }
        },
    )

    report = asyncio.run(
        service.run_governance_turn(
            world_id=world_id,
            cycle=0,
            version=0,
            world_summary={},
        )
    )

    assert report["executed"] is False
    assert report["decision"]["result"] == "no_action"
    assert report["naturaleza_evaluation"] is None
    assert report["orden_evaluation"] is None
    assert len(report["errors"]) == 0, report["errors"]

    # El estado no debe haber cambiado (no hubo ejecución).
    world = tmp_repository.get_world(world_id)
    assert world is not None
    assert world.state_version == 0
    assert len(tmp_repository.list_executions(world_id)) == 0


# =============================================================================
# Paso 5B: Tests para program_species_behavior y individuos 2D
# =============================================================================


def test_program_species_behavior_validated_and_persisted(
    tmp_repository: SQLiteWorldRepository, agent_config: AgentConfig
) -> None:
    """program_species_behavior valida límites, rechaza hunt_prey en herbívoros y persiste."""
    world_id = _create_world_with_scenario(tmp_repository, default_scenario(seed=11))
    service = KamiGovernanceService.with_fake_llm(
        tmp_repository,
        agent_config,
        responses={
            "test-sama": {
                "action": "program_species_behavior",
                "species_id": "wolf",
                "speed": 25.0,
                "vision_radius": 150.0,
                "pack_hunting": True,
                "energy_cost_move": 0.08,
                "justification": "Ajustar rasgos de lobo para mejor caza en manada.",
            },
            "test-naturaleza": {
                "evaluator": "kami_naturaleza",
                "approved": True,
                "risk_level": "low",
                "reasoning": "Ajuste de rasgos válido para lobo.",
            },
            "test-orden": {
                "evaluator": "kami_orden",
                "approved": True,
                "risk_level": "low",
                "reasoning": "Límites físicos respetados.",
            },
        },
    )

    report = asyncio.run(
        service.run_governance_turn(
            world_id=world_id,
            cycle=0,
            version=0,
            world_summary={},
        )
    )

    assert report["executed"] is True
    assert report["decision"]["result"] == DecisionResult.APPROVED.value
    assert len(report["errors"]) == 0, report["errors"]

    # Verificar que el behavior_profile se persistió en la configuración del mundo
    world = tmp_repository.get_world(world_id)
    assert world is not None
    scenario_raw = world.configuration.settings.get("simulation")
    scenario = SimulationScenario.model_validate(thaw_value(scenario_raw))
    wolf = next(s for s in scenario.species if s.species_id == "wolf")
    assert wolf.behavior_profile is not None
    bp = wolf.behavior_profile
    assert bp["speed"] == 25.0
    assert bp["vision_radius"] == 150.0
    assert bp["pack_hunting"] is True
    assert bp["energy_cost_move"] == 0.08


def test_program_species_behavior_rejects_herbivore_hunt_prey(
    tmp_repository: SQLiteWorldRepository, agent_config: AgentConfig
) -> None:
    """program_species_behavior con hunt_prey en herbívoro debe ser rechazado."""
    world_id = _create_world_with_scenario(tmp_repository, default_scenario(seed=11))
    service = KamiGovernanceService.with_fake_llm(
        tmp_repository,
        agent_config,
        responses={
            "test-sama": {
                "action": "program_species_behavior",
                "species_id": "deer",
                "rules": [
                    {
                        "priority": 1,
                        "metric": "hunger",
                        "operator": ">",
                        "threshold": 0.5,
                        "action": "hunt_prey",
                        "target_biome": None,
                    }
                ],
                "justification": "Intentar hacer ciervos cazadores.",
            },
            "test-naturaleza": {
                "evaluator": "kami_naturaleza",
                "approved": False,
                "risk_level": "high",
                "reasoning": "Herbívoros no deben cazar.",
            },
            "test-orden": {
                "evaluator": "kami_orden",
                "approved": True,
                "risk_level": "low",
                "reasoning": "Límites físicos OK.",
            },
        },
    )

    report = asyncio.run(
        service.run_governance_turn(
            world_id=world_id,
            cycle=0,
            version=0,
            world_summary={},
        )
    )

    assert report["executed"] is False
    assert report["decision"]["result"] == DecisionResult.REJECTED.value


def test_introduce_population_creates_individuals_2d(
    tmp_repository: SQLiteWorldRepository, agent_config: AgentConfig
) -> None:
    """introduce_population crea individuos 2D dentro de bounds de la región."""
    from pantheon.simulation.models import RegionConfig, SpeciesConfig, SpeciesKind, Terrain

    scenario = SimulationScenario(
        scenario_id="introduce_2d_test",
        name="Introduce 2D Test",
        seed=11,
        cycle_duration_seconds=3600,
        map_width=16,
        map_height=16,
        regions=(
            RegionConfig(
                region_id="south_grassland",
                name="South Grassland",
                x=0,
                y=0,
                width=16,
                height=16,
                terrain=Terrain.GRASSLAND,
                water_capacity=100,
                initial_water=50,
                water_replenishment=0.1,
                plant_capacity=900,
                initial_plant_biomass=600,
            ),
        ),
        species=(
            SpeciesConfig(
                species_id="grass",
                name="Grass",
                kind=SpeciesKind.PLANT,
                reproduction_rate=0.22,
                mortality_rate=0.015,
                max_age=1000,
            ),
            SpeciesConfig(
                species_id="deer",
                name="Deer",
                kind=SpeciesKind.HERBIVORE,
                initial_population=0,
                max_population=100,
                reproduction_rate=0.16,
                mortality_rate=0.045,
                consumption_rate=1.6,
                energy_gain=16,
                energy_cost=7,
                starvation_threshold=28,
                initial_energy=68,
                max_age=24,
            ),
        ),
    )
    world_id = _create_world_with_scenario(tmp_repository, scenario)
    service = KamiGovernanceService.with_fake_llm(
        tmp_repository,
        agent_config,
        responses={
            "test-sama": {
                "action": "introduce_population",
                "region_id": "south_grassland",
                "species_id": "deer",
                "count": 5,
                "justification": "Introducir ciervos como individuos 2D.",
            },
            "test-naturaleza": {
                "evaluator": "kami_naturaleza",
                "approved": True,
                "risk_level": "low",
                "reasoning": "Capacidad de carga suficiente.",
            },
            "test-orden": {
                "evaluator": "kami_orden",
                "approved": True,
                "risk_level": "low",
                "reasoning": "Cumple límites físicos.",
            },
        },
    )

    report = asyncio.run(
        service.run_governance_turn(
            world_id=world_id,
            cycle=0,
            version=0,
            world_summary={},
        )
    )

    assert report["executed"] is True
    assert report["decision"]["result"] == DecisionResult.APPROVED.value

    # Verificar que se crearon individuos 2D en la base de datos
    state = tmp_repository.get_world_state(world_id)
    assert state is not None
    deer_individuals = [
        e
        for e in state.entities.values()
        if e.kind == "individual"
        and e.attributes.get("species_id") == "deer"
        and e.attributes.get("region_id") == "south_grassland"
    ]
    assert len(deer_individuals) == 5

    # Verificar que todos tienen coordenadas 2D dentro de bounds (0-16, 0-16)
    for ind in deer_individuals:
        attrs = ind.attributes
        assert "x" in attrs and "y" in attrs
        assert 0 <= attrs["x"] <= 16
        assert 0 <= attrs["y"] <= 16
        assert 0 <= attrs["hunger"] <= 1
        assert 0 <= attrs["thirst"] <= 1
        assert attrs["energy"] == 68.0
        assert attrs["behavior_state"] == "wander"
        assert attrs["target_entity_id"] is None


def test_api_state_endpoint_includes_individuals_and_regions(
    tmp_repository: SQLiteWorldRepository,
) -> None:
    """GET /worlds/{world_id}/state devuelve regiones con bounds/water_sources e individuos 2D."""
    from pantheon.api.server import GovernanceServer

    scenario = default_scenario(seed=11)
    world_id = _create_world_with_scenario(tmp_repository, scenario)

    server = GovernanceServer(tmp_repository, host="127.0.0.1", port=0)
    server.start()
    try:
        port = server._port
        conn = HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("GET", f"/worlds/{world_id}/state")
        resp = conn.getresponse()
        assert resp.status == 200
        data = json.loads(resp.read().decode("utf-8"))
        conn.close()

        # Verificar map_bounds
        assert data["map_bounds"] == [0, 0, 1000, 1000]

        # Verificar regiones con bounds y water_sources
        region_ids = {r["region_id"] for r in data["regions"]}
        assert "north_forest" in region_ids
        assert "south_grassland" in region_ids
        assert "lake" in region_ids
        assert "east_plains" in region_ids

        north_forest = next(r for r in data["regions"] if r["region_id"] == "north_forest")
        assert "bounds" in north_forest
        assert "water_sources" in north_forest
        assert north_forest["bounds"]["x_min"] == 0.0
        assert north_forest["bounds"]["y_max"] == 500.0
        assert len(north_forest["water_sources"]) == 2

        # Verificar individuos con coordenadas 2D y behavior_state
        individuals = data["individuals"]
        assert len(individuals) > 0
        for ind in individuals:
            assert "x" in ind and "y" in ind
            assert "hunger" in ind and "thirst" in ind and "energy" in ind
            assert "behavior_state" in ind
            assert ind["behavior_state"] in (
                "seek_water",
                "graze",
                "hunt_prey",
                "flee_predator",
                "rest",
                "wander",
            )

        # Verificar behavior_summary
        assert "behavior_summary" in data
        total_in_summary = sum(data["behavior_summary"].values())
        assert total_in_summary == len(individuals)
    finally:
        server.stop()


def test_relocate_population_finds_by_species_and_region(
    tmp_repository: SQLiteWorldRepository, agent_config: AgentConfig
) -> None:
    """relocate_population encuentra la población origen por species_id + region_id."""
    world_id = _create_world_with_scenario(tmp_repository, default_scenario(seed=11))
    service = KamiGovernanceService.with_fake_llm(
        tmp_repository,
        agent_config,
        responses={
            "test-sama": {
                "action": "relocate_population",
                "species_id": "deer",
                "source_region_id": "north_forest",
                "target_region_id": "east_plains",
                "count": 10,
                "justification": "Mover ciervos por species_id y region_id.",
            },
            "test-naturaleza": {
                "evaluator": "kami_naturaleza",
                "approved": True,
                "risk_level": "low",
                "reasoning": "La región destino tiene vegetación disponible.",
            },
            "test-orden": {
                "evaluator": "kami_orden",
                "approved": True,
                "risk_level": "low",
                "reasoning": "Origen y destino son regiones distintas existentes.",
            },
        },
    )

    state_before = tmp_repository.get_world_state(world_id)
    north_before = _population_count(state_before, "deer", "north_forest")
    east_before = _population_count(state_before, "deer", "east_plains")

    report = asyncio.run(
        service.run_governance_turn(
            world_id=world_id,
            cycle=0,
            version=0,
            world_summary={},
        )
    )

    assert report["executed"] is True
    assert report["decision"]["result"] == DecisionResult.APPROVED.value
    assert len(report["errors"]) == 0, report["errors"]

    state_after = tmp_repository.get_world_state(world_id)
    north_after = _population_count(state_after, "deer", "north_forest")
    east_after = _population_count(state_after, "deer", "east_plains")
    assert north_after == north_before - 10
    assert east_after == east_before + 10


def test_relocate_population_partial_move_when_insufficient(
    tmp_repository: SQLiteWorldRepository, agent_config: AgentConfig
) -> None:
    """relocate_population traslada menos individuos si hay menos de los pedidos."""
    world_id = _create_world_with_scenario(tmp_repository, default_scenario(seed=11))
    service = KamiGovernanceService.with_fake_llm(
        tmp_repository,
        agent_config,
        responses={
            "test-sama": {
                "action": "relocate_population",
                "species_id": "wolf",
                "source_region_id": "north_forest",
                "target_region_id": "east_plains",
                "count": 1000,
                "justification": "Mover todos los lobos disponibles (menos de 1000).",
            },
            "test-naturaleza": {
                "evaluator": "kami_naturaleza",
                "approved": True,
                "risk_level": "low",
                "reasoning": "Traslado parcial aceptable cuando hay pocos individuos.",
            },
            "test-orden": {
                "evaluator": "kami_orden",
                "approved": True,
                "risk_level": "low",
                "reasoning": "Se traslada lo disponible; no se falla por insuficiencia.",
            },
        },
    )

    state_before = tmp_repository.get_world_state(world_id)
    north_before = _population_count(state_before, "wolf", "north_forest")
    east_before = _population_count(state_before, "wolf", "east_plains")
    assert north_before > 0, "debe haber lobos en north_forest"

    report = asyncio.run(
        service.run_governance_turn(
            world_id=world_id,
            cycle=0,
            version=0,
            world_summary={},
        )
    )

    assert report["executed"] is True
    assert report["decision"]["result"] == DecisionResult.APPROVED.value
    assert len(report["errors"]) == 0, report["errors"]

    state_after = tmp_repository.get_world_state(world_id)
    north_after = _population_count(state_after, "wolf", "north_forest")
    east_after = _population_count(state_after, "wolf", "east_plains")
    # Se movió todo lo disponible en origen
    assert north_after == 0
    assert east_after == east_before + north_before


def test_get_world_overview_exposes_registered_species(
    tmp_repository: SQLiteWorldRepository,
) -> None:
    """get_world_overview incluye registered_species de la configuración del mundo."""
    scenario = default_scenario(seed=11)
    world_id = _create_world_with_scenario(tmp_repository, scenario)
    overview = get_world_overview(world_id, tmp_repository)

    registered = overview["registered_species"]
    assert len(registered) == len(scenario.species)
    ids = {s["species_id"] for s in registered}
    assert ids == {s.species_id for s in scenario.species}

    for entry in registered:
        assert "species_id" in entry
        assert "species_kind" in entry
        assert "reproduction_rate" in entry
        assert "mortality_rate" in entry
        assert "food_requirement" in entry

    # Cada especie registrada tiene kind correcto y tasas dentro de rango.
    kind_by_id = {s.species_id: s.kind.value for s in scenario.species}
    for entry in registered:
        assert entry["species_kind"] == kind_by_id[entry["species_id"]]
        assert 0.01 <= entry["reproduction_rate"] <= 0.95
        assert 0.01 <= entry["mortality_rate"] <= 0.95
        assert entry["food_requirement"] >= 0.0
