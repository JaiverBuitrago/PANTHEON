"""Recursive immutability and JSON round-trip tests for all domain contracts."""

from typing import Any
from uuid import uuid4

import pytest

from pantheon.world import (
    ActionProposal,
    CreateEntityAction,
    DecisionRecord,
    DecisionResult,
    Entity,
    EntityCategory,
    EntityDraft,
    EvaluationIssue,
    EvaluationRecord,
    EvaluationResult,
    ExecutionRecord,
    IssueSeverity,
    ResourceState,
    UpdateEntityAttributesAction,
    World,
    WorldConfiguration,
    WorldEvent,
    WorldHistory,
    WorldState,
)


def assert_mapping_mutation_fails(mapping: Any, key: Any, value: Any) -> None:
    with pytest.raises(TypeError):
        mapping[key] = value


def test_world_and_configuration_are_deeply_immutable() -> None:
    source = {"universe": {"seed": 7, "tags": ["initial"]}}
    configuration = WorldConfiguration(settings=source)
    world = World(name="Immutable", configuration=configuration)

    source["universe"]["tags"].append("external-change")
    assert world.configuration.settings["universe"]["tags"] == ("initial",)
    assert_mapping_mutation_fails(world.configuration.settings, "universe", {})
    assert_mapping_mutation_fails(world.configuration.settings["universe"], "seed", 8)
    with pytest.raises(AttributeError):
        world.configuration.settings["universe"]["tags"].append("blocked")


def test_entity_and_resource_attributes_are_deeply_immutable() -> None:
    entity = Entity(
        world_id=uuid4(),
        category=EntityCategory.ANIMAL,
        kind="generic",
        name="Entity",
        attributes={"population": {"count": 10}},
    )
    resource = ResourceState(
        resource_type="energy",
        unit="unit",
        attributes={"source": {"renewable": True}},
    )

    assert_mapping_mutation_fails(entity.attributes, "population", {})
    assert_mapping_mutation_fails(entity.attributes["population"], "count", 11)
    assert_mapping_mutation_fails(resource.attributes["source"], "renewable", False)


def test_frozen_json_can_be_reused_as_input_to_other_models() -> None:
    draft = EntityDraft(
        category=EntityCategory.ENVIRONMENT,
        kind="region",
        name="North",
        attributes={"coordinates": {"x": 10, "y": 20}, "tags": ["stable"]},
    )

    entity = Entity(
        world_id=uuid4(),
        category=draft.category,
        kind=draft.kind,
        name=draft.name,
        attributes=draft.attributes,
    )

    assert entity.attributes["coordinates"] == {"x": 10, "y": 20}
    assert entity.attributes["tags"] == ("stable",)
    assert_mapping_mutation_fails(entity.attributes["coordinates"], "x", 11)
    assert Entity.model_validate_json(entity.model_dump_json()) == entity


def test_world_state_mappings_and_their_nested_models_cannot_be_mutated() -> None:
    entity = Entity(
        world_id=uuid4(),
        category=EntityCategory.OTHER,
        kind="object",
        name="Object",
        attributes={"nested": {"value": 1}},
    )
    state = WorldState(
        world_id=entity.world_id,
        entities={entity.entity_id: entity},
        resources={"energy": ResourceState(resource_type="energy", unit="unit")},
    )

    assert_mapping_mutation_fails(state.entities, entity.entity_id, entity)
    assert_mapping_mutation_fails(state.resources, "energy", state.resources["energy"])
    assert_mapping_mutation_fails(state.entities[entity.entity_id].attributes["nested"], "value", 2)


def test_action_and_proposal_parameters_cannot_be_mutated() -> None:
    draft = EntityDraft(
        category=EntityCategory.PLANT,
        kind="tree",
        name="Tree",
        attributes={"growth": {"stage": 1}},
    )
    proposal = ActionProposal(
        world_id=uuid4(),
        proposer="tester",
        description="Create",
        action=CreateEntityAction(entity=draft),
        base_world_version=0,
    )
    update = UpdateEntityAttributesAction(entity_id=uuid4(), changes={"growth": {"stage": 2}})

    assert isinstance(proposal.action, CreateEntityAction)
    assert_mapping_mutation_fails(proposal.action.entity.attributes["growth"], "stage", 3)
    assert_mapping_mutation_fails(update.changes["growth"], "stage", 3)


def test_event_evaluation_and_decision_nested_data_cannot_be_mutated() -> None:
    event = WorldEvent(
        world_id=uuid4(),
        cycle=0,
        event_type="observation.recorded",
        data={"samples": [{"value": 1}]},
    )
    issue = EvaluationIssue(
        code="restriction",
        message="Test restriction",
        severity=IssueSeverity.WARNING,
        details={"rule": {"id": 3}},
    )
    evaluation = EvaluationRecord(
        proposal_id=uuid4(),
        evaluator="tester",
        result=EvaluationResult.PASS,
        justification="Checked",
        issues=(issue,),
    )
    decision = DecisionRecord(
        proposal_id=evaluation.proposal_id,
        result=DecisionResult.APPROVED,
        decided_by="owner",
        evaluation_ids=(evaluation.evaluation_id,),
        reason="Checked",
    )

    assert_mapping_mutation_fails(event.data["samples"][0], "value", 2)
    assert_mapping_mutation_fails(evaluation.issues[0].details["rule"], "id", 4)
    with pytest.raises(AttributeError):
        evaluation.issues.append(issue)
    with pytest.raises(AttributeError):
        decision.evaluation_ids.append(uuid4())


def build_execution() -> ExecutionRecord:
    world = World(name="Snapshots")
    previous = WorldState(world_id=world.world_id)
    entity = Entity(
        world_id=world.world_id,
        category=EntityCategory.ENVIRONMENT,
        kind="region",
        name="North",
        attributes={"metadata": {"stable": True}},
    )
    resulting = WorldState(
        world_id=world.world_id,
        entities={entity.entity_id: entity},
        version=1,
    )
    execution_id = uuid4()
    proposal_id = uuid4()
    event = WorldEvent(
        world_id=world.world_id,
        cycle=0,
        event_type="entity.created",
        entity_ids=(entity.entity_id,),
        data={"entity": entity.model_dump(mode="json")},
        proposal_id=proposal_id,
        execution_id=execution_id,
    )
    return ExecutionRecord(
        execution_id=execution_id,
        world_id=world.world_id,
        proposal_id=proposal_id,
        decision_id=uuid4(),
        previous_state=previous,
        resulting_state=resulting,
        events=(event,),
    )


def test_execution_and_history_snapshots_round_trip_without_losing_immutability() -> None:
    execution = build_execution()

    json_snapshot = execution.model_dump_json()
    restored = ExecutionRecord.model_validate_json(json_snapshot)

    assert restored == execution
    assert restored.model_dump_json() == json_snapshot
    entity_id = next(iter(restored.resulting_state.entities))
    assert_mapping_mutation_fails(restored.resulting_state.entities, entity_id, None)
    assert_mapping_mutation_fails(
        restored.resulting_state.entities[entity_id].attributes["metadata"],
        "stable",
        False,
    )
    with pytest.raises(AttributeError):
        restored.events.append(restored.events[0])

    history = WorldHistory(
        world=World(world_id=execution.world_id, name="History"),
        state=execution.previous_state,
        proposals=(),
        evaluations=(),
        decisions=(),
        executions=(restored,),
        events=restored.events,
    )
    with pytest.raises(AttributeError):
        history.executions.append(restored)
