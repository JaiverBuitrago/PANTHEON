"""Domain-owned persistence port; SQLite is one possible implementation."""

from contextlib import AbstractContextManager
from typing import Protocol
from uuid import UUID

from pantheon.world.models import (
    ActionProposal,
    CycleRecord,
    DecisionRecord,
    Entity,
    EvaluationRecord,
    ExecutionRecord,
    World,
    WorldEvent,
    WorldState,
)


class WorldRepository(Protocol):
    """Persistence operations required by the controlled world application service."""

    def transaction(self) -> AbstractContextManager[None]:
        """Provide an atomic unit of work for the enclosed reads and writes."""
        ...

    def read_transaction(self) -> AbstractContextManager[None]:
        """Provide one consistent read snapshot without acquiring a writer lock."""
        ...

    def create_world(self, world: World, state: WorldState) -> None:
        """Persist a new world and its initial state."""
        ...

    def get_world(self, world_id: UUID) -> World | None:
        """Return world metadata when it exists."""
        ...

    def list_worlds(self) -> tuple[World, ...]:
        """Return all worlds in deterministic creation order."""
        ...

    def get_world_state(self, world_id: UUID) -> WorldState | None:
        """Return the current structured state when the world exists."""
        ...

    def get_entity(self, world_id: UUID, entity_id: UUID) -> Entity | None:
        """Return a current entity by world and identifier."""
        ...

    def list_entities(self, world_id: UUID) -> tuple[Entity, ...]:
        """Return current entities in deterministic order."""
        ...

    def add_event(self, event: WorldEvent) -> None:
        """Append an event to the immutable occurrence history."""
        ...

    def list_events(self, world_id: UUID) -> tuple[WorldEvent, ...]:
        """Return occurrences in chronological order."""
        ...

    def add_proposal(self, proposal: ActionProposal) -> None:
        """Persist a proposal without changing world state."""
        ...

    def get_proposal(self, proposal_id: UUID) -> ActionProposal | None:
        """Return a proposal by identifier."""
        ...

    def list_proposals(self, world_id: UUID) -> tuple[ActionProposal, ...]:
        """Return proposals for a world in chronological order."""
        ...

    def add_evaluation(self, evaluation: EvaluationRecord) -> None:
        """Append an evaluation to a proposal."""
        ...

    def get_evaluation(self, evaluation_id: UUID) -> EvaluationRecord | None:
        """Return an evaluation by identifier."""
        ...

    def list_evaluations_for_proposal(self, proposal_id: UUID) -> tuple[EvaluationRecord, ...]:
        """Return all evaluations considered or produced for one proposal."""
        ...

    def list_world_evaluations(self, world_id: UUID) -> tuple[EvaluationRecord, ...]:
        """Return evaluation history for a world."""
        ...

    def add_decision(self, decision: DecisionRecord) -> None:
        """Persist the single final decision for a proposal."""
        ...

    def get_decision(self, decision_id: UUID) -> DecisionRecord | None:
        """Return a decision by identifier."""
        ...

    def get_decision_by_proposal(self, proposal_id: UUID) -> DecisionRecord | None:
        """Return the final decision associated with a proposal."""
        ...

    def list_decisions(self, world_id: UUID) -> tuple[DecisionRecord, ...]:
        """Return decision history for a world."""
        ...

    def save_execution(
        self,
        world: World,
        state: WorldState,
        execution: ExecutionRecord,
        decision: DecisionRecord,
    ) -> None:
        """Atomically save a state transition, events, execution, and decision link."""
        ...

    def get_execution(self, execution_id: UUID) -> ExecutionRecord | None:
        """Return an execution and its produced events."""
        ...

    def get_execution_by_proposal(self, proposal_id: UUID) -> ExecutionRecord | None:
        """Return the successful execution associated with a proposal."""
        ...

    def list_executions(self, world_id: UUID) -> tuple[ExecutionRecord, ...]:
        """Return successful execution history for a world."""
        ...

    def save_cycle(self, world: World, state: WorldState, cycle: CycleRecord) -> None:
        """Atomically save a natural-time transition, events, and cycle evidence."""
        ...

    def get_cycle(self, world_id: UUID, cycle: int) -> CycleRecord | None:
        """Return one simulation cycle and its produced events."""
        ...

    def list_cycles(self, world_id: UUID) -> tuple[CycleRecord, ...]:
        """Return natural-time transitions in causal order."""
        ...
