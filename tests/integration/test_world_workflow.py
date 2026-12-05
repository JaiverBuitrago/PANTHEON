"""SQLite-backed proposal, approval, execution, history, and concurrency tests."""

from collections.abc import Callable, Iterator
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from pantheon.memory import SQLiteWorldRepository
from pantheon.world import (
    ActionProposal,
    CreateEntityAction,
    DecisionRecord,
    DecisionResult,
    DeleteEntityAction,
    EntityCategory,
    EntityDraft,
    EvaluationRecord,
    EvaluationResult,
    ResourceState,
    UpdateEntityAttributesAction,
    World,
    WorldConfiguration,
    WorldEvent,
    WorldService,
    WorldState,
)
from pantheon.world.errors import (
    DecisionValidationError,
    ProposalAlreadyExecutedError,
    ProposalNotApprovedError,
    StaleProposalError,
    WorldNotFoundError,
)


@pytest.fixture
def repository(tmp_path: Path) -> Iterator[SQLiteWorldRepository]:
    with SQLiteWorldRepository(tmp_path / "world.db") as instance:
        yield instance


@pytest.fixture
def service(repository: SQLiteWorldRepository) -> WorldService:
    return WorldService(repository)


def create_world(service: WorldService) -> World:
    return service.create_world(name="Auditable world")


def create_entity_proposal(
    world: World, *, name: str = "Region", entity_id: UUID | None = None
) -> ActionProposal:
    draft = EntityDraft(
        entity_id=entity_id or uuid4(),
        category=EntityCategory.ENVIRONMENT,
        kind="region",
        name=name,
        attributes={"order": 1},
    )
    return ActionProposal(
        world_id=world.world_id,
        proposer="test-proposer",
        description=f"Create {name}",
        action=CreateEntityAction(entity=draft),
        base_world_version=world.state_version,
    )


def approve(service: WorldService, proposal: ActionProposal) -> DecisionRecord:
    evaluation = EvaluationRecord(
        proposal_id=proposal.proposal_id,
        evaluator="test-evaluator",
        result=EvaluationResult.PASS,
        justification="The generic action is structurally valid",
    )
    service.record_evaluation(evaluation)
    decision = DecisionRecord(
        proposal_id=proposal.proposal_id,
        result=DecisionResult.APPROVED,
        decided_by="test-owner",
        evaluation_ids=(evaluation.evaluation_id,),
        reason="Approved for the integration test",
    )
    return service.record_decision(decision)


def execute_create(
    service: WorldService, world: World, *, name: str = "Region"
) -> tuple[ActionProposal, UUID]:
    proposal = create_entity_proposal(world, name=name)
    service.submit_proposal(proposal)
    approve(service, proposal)
    execution = service.execute_proposal(world.world_id, proposal.proposal_id)
    entity_id = next(iter(execution.resulting_state.entities))
    return proposal, entity_id


def test_create_world_with_initial_resources(
    service: WorldService, repository: SQLiteWorldRepository
) -> None:
    resources = (
        resource
        for resource in (
            ResourceState(resource_type="energy", quantity=Decimal("2.5"), unit="unit"),
        )
    )

    world = service.create_world(
        name="New world",
        description="Generic universe",
        configuration=WorldConfiguration(settings={"seed": 7}),
        resources=resources,
    )

    stored_world = repository.get_world(world.world_id)
    state = repository.get_world_state(world.world_id)
    assert stored_world == world
    assert state is not None
    assert state.version == 0
    assert state.cycle == 0
    assert state.entities == {}
    assert state.resources["energy"].quantity == Decimal("2.5")


def test_create_and_query_entities(
    service: WorldService, repository: SQLiteWorldRepository
) -> None:
    world = create_world(service)

    proposal, entity_id = execute_create(service, world, name="North")

    entity = repository.get_entity(world.world_id, entity_id)
    assert entity is not None
    assert entity.name == "North"
    assert repository.list_entities(world.world_id) == (entity,)
    assert repository.get_execution_by_proposal(proposal.proposal_id) is not None


def test_record_and_query_world_event(
    service: WorldService, repository: SQLiteWorldRepository
) -> None:
    world = create_world(service)
    event = WorldEvent(
        world_id=world.world_id,
        cycle=0,
        event_type="observation.recorded",
        data={"observer": "instrument-1", "measurements": [2, 3, 5]},
    )

    service.record_event(event)

    assert repository.list_events(world.world_id) == (event,)
    assert service.get_history(world.world_id).events == (event,)


def test_create_and_retrieve_proposal_without_changing_state(
    service: WorldService, repository: SQLiteWorldRepository
) -> None:
    world = create_world(service)
    proposal = create_entity_proposal(world)

    service.submit_proposal(proposal)

    assert repository.get_proposal(proposal.proposal_id) == proposal
    state = repository.get_world_state(world.world_id)
    assert state is not None
    assert state.version == 0
    assert state.entities == {}


def test_invalid_world_and_stale_submission_are_rejected(service: WorldService) -> None:
    world = create_world(service)
    missing_world_proposal = create_entity_proposal(world)
    missing_world_proposal = missing_world_proposal.model_copy(update={"world_id": uuid4()})

    with pytest.raises(WorldNotFoundError):
        service.submit_proposal(missing_world_proposal)

    stale_proposal = create_entity_proposal(world).model_copy(update={"base_world_version": 1})
    with pytest.raises(StaleProposalError):
        service.submit_proposal(stale_proposal)


def test_unapproved_proposal_cannot_execute(service: WorldService) -> None:
    world = create_world(service)
    proposal = create_entity_proposal(world)
    service.submit_proposal(proposal)

    with pytest.raises(ProposalNotApprovedError):
        service.execute_proposal(world.world_id, proposal.proposal_id)

    assert service.get_history(world.world_id).state.version == 0


def test_approved_proposal_executes_and_updates_version(
    service: WorldService, repository: SQLiteWorldRepository
) -> None:
    world = create_world(service)
    proposal = create_entity_proposal(world)
    service.submit_proposal(proposal)
    decision = approve(service, proposal)

    execution = service.execute_proposal(world.world_id, proposal.proposal_id)

    assert execution.previous_state.version == 0
    assert execution.resulting_state.version == 1
    assert execution.events[0].proposal_id == proposal.proposal_id
    stored_world = repository.get_world(world.world_id)
    stored_decision = repository.get_decision(decision.decision_id)
    assert stored_world is not None
    assert stored_world.state_version == 1
    assert stored_decision is not None
    assert stored_decision.resulting_world_version == 1
    assert stored_decision.execution_id == execution.execution_id


def test_stale_proposal_is_rejected_after_another_execution(service: WorldService) -> None:
    world = create_world(service)
    first = create_entity_proposal(world, name="First")
    second = create_entity_proposal(world, name="Second")
    service.submit_proposal(first)
    service.submit_proposal(second)
    approve(service, first)
    approve(service, second)
    service.execute_proposal(world.world_id, first.proposal_id)

    with pytest.raises(StaleProposalError):
        service.execute_proposal(world.world_id, second.proposal_id)

    history = service.get_history(world.world_id)
    assert history.state.version == 1
    assert len(history.state.entities) == 1
    assert len(history.executions) == 1


def test_duplicate_execution_is_prevented(service: WorldService) -> None:
    world = create_world(service)
    proposal, _ = execute_create(service, world)

    with pytest.raises(ProposalAlreadyExecutedError):
        service.execute_proposal(world.world_id, proposal.proposal_id)

    assert len(service.get_history(world.world_id).executions) == 1


def test_persistence_after_close_and_reopen(tmp_path: Path) -> None:
    database = tmp_path / "persistent.db"
    with SQLiteWorldRepository(database) as repository:
        service = WorldService(repository)
        world = create_world(service)
        proposal, entity_id = execute_create(service, world, name="Persistent")
        world_id = world.world_id

    with SQLiteWorldRepository(database) as reopened:
        entity = reopened.get_entity(world_id, entity_id)
        history = WorldService(reopened).get_history(world_id)
        assert entity is not None
        assert entity.name == "Persistent"
        assert history.proposals == (proposal,)
        assert len(history.evaluations) == 1
        assert len(history.decisions) == 1
        assert len(history.executions) == 1
        assert history.events == history.executions[0].events


def test_history_reconstructs_why_a_change_happened(service: WorldService) -> None:
    world = create_world(service)
    proposal, entity_id = execute_create(service, world)

    history = service.get_history(world.world_id)

    assert history.world.state_version == 1
    assert history.proposals[0].proposal_id == proposal.proposal_id
    assert history.evaluations[0].result is EvaluationResult.PASS
    assert history.decisions[0].result is DecisionResult.APPROVED
    execution = history.executions[0]
    assert entity_id not in execution.previous_state.entities
    assert entity_id in execution.resulting_state.entities
    assert execution.events[0].event_type == "entity.created"


def test_update_and_delete_entity_actions(
    service: WorldService, repository: SQLiteWorldRepository
) -> None:
    world = create_world(service)
    _, entity_id = execute_create(service, world)
    current_world = repository.get_world(world.world_id)
    assert current_world is not None

    update = ActionProposal(
        world_id=world.world_id,
        proposer="test-proposer",
        description="Update generic attributes",
        action=UpdateEntityAttributesAction(
            entity_id=entity_id, changes={"order": 2, "visible": True}
        ),
        base_world_version=current_world.state_version,
    )
    service.submit_proposal(update)
    approve(service, update)
    service.execute_proposal(world.world_id, update.proposal_id)
    entity = repository.get_entity(world.world_id, entity_id)
    assert entity is not None
    assert entity.attributes == {"order": 2, "visible": True}

    current_world = repository.get_world(world.world_id)
    assert current_world is not None
    delete = ActionProposal(
        world_id=world.world_id,
        proposer="test-proposer",
        description="Delete the entity from current state",
        action=DeleteEntityAction(entity_id=entity_id),
        base_world_version=current_world.state_version,
    )
    service.submit_proposal(delete)
    approve(service, delete)
    service.execute_proposal(world.world_id, delete.proposal_id)

    assert repository.get_entity(world.world_id, entity_id) is None
    history = service.get_history(world.world_id)
    assert history.state.version == 3
    assert len(history.executions[0].resulting_state.entities) == 1
    assert history.executions[-1].resulting_state.entities == {}
    assert history.events[-1].event_type == "entity.deleted"


def test_failed_evaluation_blocks_approval_and_rejection_blocks_execution(
    service: WorldService,
) -> None:
    world = create_world(service)
    proposal = create_entity_proposal(world)
    service.submit_proposal(proposal)
    evaluation = EvaluationRecord(
        proposal_id=proposal.proposal_id,
        evaluator="test-evaluator",
        result=EvaluationResult.FAIL,
        justification="A test restriction was detected",
    )
    service.record_evaluation(evaluation)
    approval = DecisionRecord(
        proposal_id=proposal.proposal_id,
        result=DecisionResult.APPROVED,
        decided_by="test-owner",
        evaluation_ids=(evaluation.evaluation_id,),
        reason="Invalid approval attempt",
    )

    with pytest.raises(DecisionValidationError):
        service.record_decision(approval)

    rejection = approval.model_copy(update={"result": DecisionResult.REJECTED})
    service.record_decision(rejection)
    with pytest.raises(ProposalNotApprovedError):
        service.execute_proposal(world.world_id, proposal.proposal_id)


def test_two_connections_cannot_commit_competing_versions(tmp_path: Path) -> None:
    database = tmp_path / "concurrent.db"
    with (
        SQLiteWorldRepository(database) as first_repository,
        SQLiteWorldRepository(database) as second_repository,
    ):
        first_service = WorldService(first_repository)
        second_service = WorldService(second_repository)
        world = first_service.create_world(name="Concurrent world")
        first = create_entity_proposal(world, name="First")
        second = create_entity_proposal(world, name="Second")
        first_service.submit_proposal(first)
        second_service.submit_proposal(second)
        approve(first_service, first)
        approve(second_service, second)

        first_service.execute_proposal(world.world_id, first.proposal_id)
        with pytest.raises(StaleProposalError):
            second_service.execute_proposal(world.world_id, second.proposal_id)

        assert len(first_service.get_history(world.world_id).executions) == 1


class FailingEntitySyncRepository(SQLiteWorldRepository):
    """Fail after SQL version updates to exercise transaction rollback."""

    def _sync_entities(self, previous: WorldState, current: WorldState) -> None:
        raise RuntimeError("forced persistence failure")


def test_transaction_rolls_back_every_partial_change(tmp_path: Path) -> None:
    with FailingEntitySyncRepository(tmp_path / "rollback.db") as repository:
        service = WorldService(repository)
        world = create_world(service)
        proposal = create_entity_proposal(world)
        service.submit_proposal(proposal)
        decision = approve(service, proposal)

        with pytest.raises(RuntimeError, match="forced persistence failure"):
            service.execute_proposal(world.world_id, proposal.proposal_id)

        stored_world = repository.get_world(world.world_id)
        stored_decision = repository.get_decision(decision.decision_id)
        assert stored_world is not None
        assert stored_world.state_version == 0
        assert repository.get_world_state(world.world_id) == WorldState(world_id=world.world_id)
        assert repository.list_entities(world.world_id) == ()
        assert repository.list_events(world.world_id) == ()
        assert repository.get_execution_by_proposal(proposal.proposal_id) is None
        assert stored_decision is not None
        assert stored_decision.execution_id is None
        assert stored_decision.resulting_world_version is None


class ConcurrentHistoryRepository(SQLiteWorldRepository):
    """Run a writer on another connection immediately after the first snapshot read."""

    after_world_read: Callable[[], None] | None = None

    def get_world(self, world_id: UUID) -> World | None:
        world = super().get_world(world_id)
        callback = self.after_world_read
        if callback is not None:
            self.after_world_read = None
            callback()
        return world


def test_history_uses_one_snapshot_without_blocking_a_concurrent_writer(
    tmp_path: Path,
) -> None:
    database = tmp_path / "history-snapshot.db"
    with (
        ConcurrentHistoryRepository(database) as reader,
        SQLiteWorldRepository(database) as writer,
    ):
        writer_service = WorldService(writer)
        world = writer_service.create_world(name="Snapshot world")
        execute_create(writer_service, world, name="Before")
        current_world = writer.get_world(world.world_id)
        assert current_world is not None
        second = create_entity_proposal(current_world, name="After")
        writer_service.submit_proposal(second)
        approve(writer_service, second)

        def write_during_read() -> None:
            writer_service.execute_proposal(world.world_id, second.proposal_id)

        reader.after_world_read = write_during_read
        history = WorldService(reader).get_history(world.world_id)

        assert history.world.state_version == 1
        assert history.state.version == 1
        assert len(history.proposals) == 2
        assert len(history.decisions) == 2
        assert len(history.executions) == 1
        assert len(history.events) == 1
        assert [entity.name for entity in history.state.entities.values()] == ["Before"]

        current_history = writer_service.get_history(world.world_id)
        assert current_history.world.state_version == 2
        assert current_history.state.version == 2
        assert len(current_history.executions) == 2

        refreshed_history = WorldService(reader).get_history(world.world_id)
        assert refreshed_history.state.version == 2
        assert len(refreshed_history.executions) == 2


class FailingHistoryReadRepository(SQLiteWorldRepository):
    """Force a read error after the snapshot transaction has started."""

    def get_world_state(self, world_id: UUID) -> WorldState | None:
        raise RuntimeError("forced history read failure")


def test_history_read_error_rolls_back_and_releases_connection(tmp_path: Path) -> None:
    with FailingHistoryReadRepository(tmp_path / "history-rollback.db") as repository:
        service = WorldService(repository)
        world = service.create_world(name="Rollback world")

        with pytest.raises(RuntimeError, match="forced history read failure"):
            service.get_history(world.world_id)

        # A new write transaction proves that the failed read did not leave an open one.
        with repository.transaction():
            pass
        second_world = service.create_world(name="Still usable")
        assert repository.get_world(second_world.world_id) == second_world


def test_successful_history_read_releases_connection(tmp_path: Path) -> None:
    with SQLiteWorldRepository(tmp_path / "history-commit.db") as repository:
        service = WorldService(repository)
        world = service.create_world(name="Read world")

        history = service.get_history(world.world_id)
        second_world = service.create_world(name="Write after read")

        assert history.world == world
        assert repository.get_world(second_world.world_id) == second_world
