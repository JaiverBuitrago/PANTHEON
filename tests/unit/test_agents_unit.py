"""Unit tests for Kami governance agents (offline, no network)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from uuid import uuid4

import pytest

from pantheon.agents.config import AgentConfig
from pantheon.agents.llm import FakeKamiLLM, LLMTelemetry
from pantheon.agents.schemas import KamiEvaluation, KamiProposal
from pantheon.agents.state import GovernanceState
from pantheon.agents.tools import get_world_overview
from pantheon.memory import SQLiteWorldRepository
from pantheon.world.models import (
    World,
    WorldConfiguration,
    WorldState,
)


@pytest.fixture
def tmp_repository(tmp_path: Path) -> SQLiteWorldRepository:
    return SQLiteWorldRepository(tmp_path / "test.db")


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


def test_fake_llm_structured_output() -> None:
    """FakeKamiLLM returns a parsed Pydantic instance with telemetry."""
    llm = FakeKamiLLM(
        responses={
            "test-sama": {
                "action": "no_action",
                "region_id": "south_grassland",
                "justification": "Ecosistema estable.",
            }
        }
    )
    result = asyncio.run(
        llm.chat_structured(
            model="test-sama",
            messages=[{"role": "system", "content": "test"}],
            schema=KamiProposal,
        )
    )
    assert isinstance(result.parsed, KamiProposal)
    assert result.parsed.action == "no_action"
    assert result.parsed.justification == "Ecosistema estable."
    assert result.telemetry.model == "test-sama"
    assert result.telemetry.attempt == 1
    assert result.telemetry.latency_ms > 0


def test_fake_llm_records_calls() -> None:
    """FakeKamiLLM records every call for test assertions."""
    llm = FakeKamiLLM()
    result = asyncio.run(
        llm.chat_structured(
            model="test-model",
            messages=[{"role": "system", "content": "hello"}],
            schema=KamiProposal,
        )
    )
    assert len(llm.calls) == 1
    assert llm.calls[0]["model"] == "test-model"
    assert llm.calls[0]["schema"] == "KamiProposal"
    assert isinstance(result.parsed, KamiProposal)


def test_kami_proposal_validation() -> None:
    """KamiProposal validates required fields per action type."""
    # introduce_population requires species_id and count
    with pytest.raises(ValueError, match="species_id es requerido"):
        KamiProposal(
            action="introduce_population",
            region_id="south_grassland",
            justification="test",
        )

    # introduce_population requires count > 0
    with pytest.raises(ValueError, match="count debe ser mayor que 0"):
        KamiProposal(
            action="introduce_population",
            region_id="south_grassland",
            species_id="deer",
            count=0,
            justification="test",
        )

    # adjust_region_resource requires resource_type and quantity
    with pytest.raises(ValueError, match="resource_type es requerido"):
        KamiProposal(
            action="adjust_region_resource",
            region_id="south_grassland",
            justification="test",
        )

    # no_action is valid with just region_id and justification
    p = KamiProposal(
        action="no_action",
        region_id="south_grassland",
        justification="Estable.",
    )
    assert p.action == "no_action"


def test_kami_evaluation_validation() -> None:
    """KamiEvaluation validates all required fields."""
    e = KamiEvaluation(
        evaluator="kami_naturaleza",
        approved=True,
        risk_level="low",
        reasoning="Todo en orden.",
    )
    assert e.approved is True
    assert e.risk_level == "low"


def test_governance_state_defaults() -> None:
    """GovernanceState initializes with correct defaults."""
    state = GovernanceState(
        world_id=uuid4(),
        cycle=0,
        version=0,
        world_summary={},
    )
    assert state.naturaleza_proposal is None
    assert state.naturaleza_result is None
    assert state.orden_result is None
    assert state.sama_decision is None
    assert state.decision_record is None
    assert state.errors == []
    assert state.has_proposals is False
    assert state.all_evaluated is False


def test_governance_state_proposal_serialization() -> None:
    """naturaleza_proposal stores a serialized dict for LangGraph compatibility."""
    state = GovernanceState(
        world_id=uuid4(),
        cycle=0,
        version=0,
        world_summary={},
    )
    assert state.naturaleza_proposal is None

    # Store a serialized proposal dict
    proposal_data = {
        "proposal_id": str(uuid4()),
        "world_id": str(uuid4()),
        "proposer": "kami_sama",
        "description": "test",
        "action": {"action_type": "entity.create"},
        "base_world_version": 0,
    }
    state.naturaleza_proposal = proposal_data
    assert state.naturaleza_proposal == proposal_data
    assert state.has_proposals is True


def test_get_world_overview(tmp_repository: SQLiteWorldRepository) -> None:
    """get_world_overview returns cycle, version, resources, regions."""
    world_id = uuid4()
    world = World(
        world_id=world_id,
        name="Test",
        configuration=WorldConfiguration(),
        state_version=0,
    )
    state = WorldState(world_id=world_id, cycle=5, version=0)
    tmp_repository.create_world(world, state)

    overview = get_world_overview(world_id, tmp_repository)
    assert overview["world_id"] == str(world_id)
    assert overview["cycle"] == 5
    assert overview["version"] == 0
    assert overview["entity_count"] == 0


def test_get_world_overview_missing_state(tmp_repository: SQLiteWorldRepository) -> None:
    """get_world_overview raises when state is missing."""
    with pytest.raises(ValueError, match="world state not found"):
        get_world_overview(uuid4(), tmp_repository)


def test_llm_telemetry_dataclass() -> None:
    """LLMTelemetry captures all required fields."""
    tlm = LLMTelemetry(
        model="test-model",
        input_tokens=100,
        output_tokens=50,
        latency_ms=42.5,
        attempt=2,
    )
    assert tlm.model == "test-model"
    assert tlm.input_tokens == 100
    assert tlm.output_tokens == 50
    assert tlm.latency_ms == 42.5
    assert tlm.attempt == 2


def test_agent_config_from_settings() -> None:
    """AgentConfig.from_settings validates required fields."""
    from pantheon.common.settings import Settings

    settings = Settings(
        llm_provider="nvidia",
        llm_base_url="https://integrate.api.nvidia.com/v1",
        nvidia_api_key="key",
        kami_sama_model="sama",
        kami_naturaleza_model="nat",
        kami_orden_model="ord",
    )
    config = AgentConfig.from_settings(settings)
    assert config.llm_provider == "nvidia"
    assert config.kami_sama_model == "sama"


def test_agent_config_invalid_provider() -> None:
    """AgentConfig.from_settings rejects non-nvidia provider."""
    from pantheon.common.settings import Settings

    settings = Settings(llm_provider="openai")
    with pytest.raises(ValueError, match="unsupported LLM provider"):
        AgentConfig.from_settings(settings)


def test_kami_proposal_no_action_sanitizes_residual_fields() -> None:
    """no_action limpia campos residuales que el LLM pueda enviar."""
    p = KamiProposal.model_validate(
        {
            "action": "no_action",
            "species_id": "deer",
            "region_id": "south_grassland",
            "source_region_id": "north_forest",
            "target_region_id": "east_plains",
            "count": 5,
            "food_requirement": 10.0,
            "new_reproduction_rate": 0.2,
            "justification": "Ecosistema estable.",
            "resource": "vegetation",
            "delta": 5.0,
            "species_name": "Ciervo",
        }
    )
    assert p.action == "no_action"
    assert p.species_id is None
    assert p.region_id is None
    assert p.source_region_id is None
    assert p.target_region_id is None
    assert p.count is None
    assert p.food_requirement is None
    assert p.new_reproduction_rate is None
    assert p.justification == "Ecosistema estable."


def test_kami_proposal_tune_species_traits_validation() -> None:
    """tune_species_traits requiere species_id y límites seguros en [0.01, 0.95]."""
    p = KamiProposal(
        action="tune_species_traits",
        species_id="deer",
        new_reproduction_rate=0.2,
        new_mortality_rate=0.05,
        food_requirement=2.0,
        justification="Ajuste gradual.",
    )
    assert p.action == "tune_species_traits"
    assert p.food_requirement == 2.0

    with pytest.raises(ValueError, match="species_id es requerido"):
        KamiProposal(
            action="tune_species_traits",
            new_reproduction_rate=0.2,
            justification="test",
        )

    with pytest.raises(ValueError, match=r"entre 0\.01 y 0\.95"):
        KamiProposal(
            action="tune_species_traits",
            species_id="deer",
            new_reproduction_rate=0.99,
            justification="test",
        )

    with pytest.raises(ValueError, match=r"entre 0\.01 y 0\.95"):
        KamiProposal(
            action="tune_species_traits",
            species_id="deer",
            new_mortality_rate=0.005,
            justification="test",
        )


def test_kami_proposal_relocate_population_validation() -> None:
    """relocate_population requiere species_id, source_region_id, target_region_id y count > 0."""
    p = KamiProposal(
        action="relocate_population",
        species_id="deer",
        source_region_id="north_forest",
        target_region_id="south_grassland",
        count=10,
        justification="Reubicar ciervos.",
    )
    assert p.action == "relocate_population"
    assert p.source_region_id == "north_forest"
    assert p.target_region_id == "south_grassland"
    assert p.count == 10

    with pytest.raises(ValueError, match="source_region_id es requerido"):
        KamiProposal(
            action="relocate_population",
            species_id="deer",
            target_region_id="south_grassland",
            count=10,
            justification="test",
        )

    with pytest.raises(ValueError, match="target_region_id es requerido"):
        KamiProposal(
            action="relocate_population",
            species_id="deer",
            source_region_id="north_forest",
            count=10,
            justification="test",
        )

    with pytest.raises(ValueError, match="count debe ser mayor que 0"):
        KamiProposal(
            action="relocate_population",
            species_id="deer",
            source_region_id="north_forest",
            target_region_id="south_grassland",
            count=0,
            justification="test",
        )


def test_get_world_overview_includes_ecological_trends(
    tmp_repository: SQLiteWorldRepository,
) -> None:
    """get_world_overview incluye el bloque ecological_trends aunque no haya ciclos."""
    world_id = uuid4()
    world = World(
        world_id=world_id,
        name="Test",
        configuration=WorldConfiguration(),
        state_version=0,
    )
    state = WorldState(world_id=world_id, cycle=5, version=0)
    tmp_repository.create_world(world, state)

    overview = get_world_overview(world_id, tmp_repository)
    trends = overview["ecological_trends"]
    assert "species_trends" in trends
    assert "regional_pressure" in trends
    assert "mortality_causes" in trends
    assert trends["species_trends"] == {}
    assert trends["regional_pressure"] == {}
    # Sin ciclos históricos no hay causas de mortalidad registradas.
    assert trends["mortality_causes"] == {}
