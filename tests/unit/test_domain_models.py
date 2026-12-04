"""Domain contract validation without storage or orchestration frameworks."""

import subprocess
import sys
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import ValidationError

from pantheon.world import (
    ActionProposal,
    CreateEntityAction,
    Entity,
    EntityCategory,
    EntityDraft,
    ResourceState,
    World,
    WorldState,
)


def test_structured_models_have_json_round_trip() -> None:
    world = World(name="Neutral world", configuration={"settings": {"seed": 42}})
    entity = Entity(
        world_id=world.world_id,
        category=EntityCategory.ENVIRONMENT,
        kind="region",
        name="North",
        attributes={"coordinates": {"x": 4, "y": 8}},
    )
    state = WorldState(
        world_id=world.world_id,
        entities={entity.entity_id: entity},
        resources={
            "energy": ResourceState(resource_type="energy", quantity=Decimal("12.5"), unit="unit")
        },
    )

    restored = WorldState.model_validate_json(state.model_dump_json())

    assert restored == state
    assert restored.resources["energy"].quantity == Decimal("12.5")
    assert restored.entities[entity.entity_id].attributes["coordinates"] == {"x": 4, "y": 8}


def test_world_state_rejects_entities_from_another_world() -> None:
    entity = Entity(
        world_id=uuid4(),
        category=EntityCategory.OTHER,
        kind="object",
        name="Object",
    )

    with pytest.raises(ValidationError, match="every entity"):
        WorldState(world_id=uuid4(), entities={entity.entity_id: entity})


def test_proposal_uses_a_discriminated_action_structure() -> None:
    proposal = ActionProposal.model_validate(
        {
            "world_id": str(uuid4()),
            "proposer": "tester",
            "description": "Create one region",
            "base_world_version": 0,
            "action": {
                "action_type": "entity.create",
                "entity": {
                    "category": "environment",
                    "kind": "region",
                    "name": "South",
                    "attributes": {"order": 1},
                },
            },
        }
    )

    assert isinstance(proposal.action, CreateEntityAction)
    assert proposal.action.entity.attributes["order"] == 1


def test_unknown_action_is_rejected_during_validation() -> None:
    with pytest.raises(ValidationError):
        ActionProposal.model_validate(
            {
                "world_id": str(uuid4()),
                "proposer": "tester",
                "description": "Unsupported operation",
                "base_world_version": 0,
                "action": {"action_type": "world.destroy", "parameters": {}},
            }
        )


def test_naive_datetimes_are_rejected_even_when_supplied_as_strings() -> None:
    with pytest.raises(ValidationError, match="timezone-aware"):
        World.model_validate({"name": "World", "created_at": "2026-12-04T12:00:00"})


def test_domain_models_do_not_import_langgraph_or_sqlite(tmp_path: Path) -> None:
    code = """
import sys
from pathlib import Path
from pantheon.world import World, WorldState
world = World(name='Standalone')
state = WorldState(world_id=world.world_id)
assert state.version == 0
assert 'langgraph' not in sys.modules
assert 'sqlite3' not in sys.modules
assert not Path('standalone.db').exists()
"""

    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )

    assert result.returncode == 0, result.stderr


def test_entity_draft_does_not_require_world_or_execution_metadata() -> None:
    draft = EntityDraft(category=EntityCategory.PLANT, kind="tree", name="Tree")

    assert draft.entity_id is not None
    assert not hasattr(draft, "world_id")
