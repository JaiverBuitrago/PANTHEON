"""Application service enforcing proposal, decision, and execution invariants."""

from collections.abc import Iterable
from uuid import UUID, uuid4

from pantheon.world.actions import (
    ActionContext,
    ActionExecutor,
    EntityActionExecutor,
)
from pantheon.world.errors import (
    DecisionValidationError,
    EventValidationError,
    InvalidProposalError,
    ProposalAlreadyExecutedError,
    ProposalNotApprovedError,
    ProposalNotFoundError,
    StaleProposalError,
    WorldDomainError,
    WorldNotFoundError,
)
from pantheon.world.models import (
    ActionProposal,
    DecisionRecord,
    DecisionResult,
    EvaluationRecord,
    EvaluationResult,
    ExecutionRecord,
    ResourceState,
    World,
    WorldConfiguration,
    WorldEvent,
    WorldHistory,
    WorldState,
    utc_now,
)
from pantheon.world.repository import WorldRepository


class WorldService:
    """Coordinate validated world changes without depending on storage technology."""

    def __init__(
        self,
        repository: WorldRepository,
        action_executor: ActionExecutor | None = None,
    ) -> None:
        self._repository = repository
        self._action_executor = action_executor or EntityActionExecutor()

    def create_world(
        self,
        *,
        name: str,
        description: str | None = None,
        configuration: WorldConfiguration | None = None,
        resources: Iterable[ResourceState] = (),
    ) -> World:
        """Create and persist a world with an empty entity state at version zero."""
        world_id = uuid4()
        created_at = utc_now()
        resource_items = tuple(resources)
        resource_map = {resource.resource_type: resource for resource in resource_items}
        if len(resource_items) != len(resource_map):
            raise ValueError("resource_type values must be unique")
        world = World(
            world_id=world_id,
            name=name,
            description=description,
            created_at=created_at,
            configuration=configuration or WorldConfiguration(),
        )
        state = WorldState(world_id=world_id, resources=resource_map)
        with self._repository.transaction():
            self._repository.create_world(world, state)
        return world

    def submit_proposal(self, proposal: ActionProposal) -> ActionProposal:
        """Register a proposal only if it targets the current world version."""
        with self._repository.transaction():
            world = self._require_world(proposal.world_id)
            if proposal.base_world_version != world.state_version:
                raise StaleProposalError(
                    f"proposal targets version {proposal.base_world_version}, "
                    f"but world {world.world_id} is at version {world.state_version}"
                )
            self._repository.add_proposal(proposal)
        return proposal

    def record_evaluation(self, evaluation: EvaluationRecord) -> EvaluationRecord:
        """Append an evaluation while the proposal remains undecided."""
        with self._repository.transaction():
            self._require_proposal(evaluation.proposal_id)
            if self._repository.get_decision_by_proposal(evaluation.proposal_id) is not None:
                raise DecisionValidationError("cannot evaluate an already decided proposal")
            self._repository.add_evaluation(evaluation)
        return evaluation

    def record_decision(self, decision: DecisionRecord) -> DecisionRecord:
        """Persist one final decision after validating all considered evaluations."""
        with self._repository.transaction():
            proposal = self._require_proposal(decision.proposal_id)
            if self._repository.get_decision_by_proposal(proposal.proposal_id) is not None:
                raise DecisionValidationError("a final decision already exists for this proposal")
            if decision.execution_id is not None:
                raise DecisionValidationError(
                    "execution metadata is assigned only during execution"
                )
            self._validate_decision_evaluations(decision)
            self._repository.add_decision(decision)
        return decision

    def execute_proposal(self, world_id: UUID, proposal_id: UUID) -> ExecutionRecord:
        """Execute an approved proposal exactly once and atomically record its evidence."""
        with self._repository.transaction():
            world = self._require_world(world_id)
            proposal = self._require_proposal(proposal_id)
            if proposal.world_id != world_id:
                raise InvalidProposalError("proposal belongs to a different world")
            if self._repository.get_execution_by_proposal(proposal_id) is not None:
                raise ProposalAlreadyExecutedError("proposal has already been executed")

            decision = self._repository.get_decision_by_proposal(proposal_id)
            if decision is not None and decision.execution_id is not None:
                raise ProposalAlreadyExecutedError(
                    "proposal decision is already linked to execution"
                )
            if proposal.base_world_version != world.state_version:
                raise StaleProposalError(
                    f"proposal targets version {proposal.base_world_version}, "
                    f"but current version is {world.state_version}"
                )
            if decision is None or decision.result is not DecisionResult.APPROVED:
                raise ProposalNotApprovedError("an approved final decision is required")
            self._validate_decision_evaluations(decision)

            previous_state = self._repository.get_world_state(world_id)
            if previous_state is None or previous_state.version != world.state_version:
                raise WorldDomainError("world metadata and state versions are inconsistent")

            execution_id = uuid4()
            executed_at = utc_now()
            action_result = self._action_executor.execute(
                ActionContext(
                    state=previous_state,
                    proposal=proposal,
                    execution_id=execution_id,
                    executed_at=executed_at,
                )
            )
            execution = ExecutionRecord(
                execution_id=execution_id,
                world_id=world_id,
                proposal_id=proposal_id,
                decision_id=decision.decision_id,
                previous_state=previous_state,
                resulting_state=action_result.state,
                events=action_result.events,
                executed_at=executed_at,
            )
            updated_world = world.model_copy(update={"state_version": action_result.state.version})
            updated_decision = decision.model_copy(
                update={
                    "resulting_world_version": action_result.state.version,
                    "execution_id": execution_id,
                }
            )
            self._repository.save_execution(
                updated_world,
                action_result.state,
                execution,
                updated_decision,
            )
            return execution

    def record_event(self, event: WorldEvent) -> WorldEvent:
        """Record an external occurrence without changing state or impersonating an execution."""
        with self._repository.transaction():
            self._require_world(event.world_id)
            state = self._repository.get_world_state(event.world_id)
            if state is None:
                raise WorldDomainError("world state is missing")
            if event.cycle > state.cycle:
                raise EventValidationError("cannot record an event for a future cycle")
            if (
                event.proposal_id is not None
                or event.execution_id is not None
                or event.cycle_id is not None
            ):
                raise EventValidationError(
                    "execution correlation is reserved for controlled transitions"
                )
            self._repository.add_event(event)
        return event

    def get_history(self, world_id: UUID) -> WorldHistory:
        """Return all current and historical evidence from one consistent read snapshot."""
        with self._repository.read_transaction():
            world = self._require_world(world_id)
            state = self._repository.get_world_state(world_id)
            if state is None:
                raise WorldDomainError("world state is missing")
            return WorldHistory(
                world=world,
                state=state,
                proposals=self._repository.list_proposals(world_id),
                evaluations=self._repository.list_world_evaluations(world_id),
                decisions=self._repository.list_decisions(world_id),
                executions=self._repository.list_executions(world_id),
                cycles=self._repository.list_cycles(world_id),
                events=self._repository.list_events(world_id),
            )

    def _validate_decision_evaluations(self, decision: DecisionRecord) -> None:
        evaluations = self._repository.list_evaluations_for_proposal(decision.proposal_id)
        by_id = {evaluation.evaluation_id: evaluation for evaluation in evaluations}
        if set(decision.evaluation_ids) != set(by_id):
            raise DecisionValidationError("decision must consider every registered evaluation")
        if decision.result is DecisionResult.APPROVED and any(
            by_id[evaluation_id].result is not EvaluationResult.PASS
            for evaluation_id in decision.evaluation_ids
        ):
            raise DecisionValidationError("approval requires every evaluation to pass")

    def _require_world(self, world_id: UUID) -> World:
        world = self._repository.get_world(world_id)
        if world is None:
            raise WorldNotFoundError(f"world {world_id} does not exist")
        return world

    def _require_proposal(self, proposal_id: UUID) -> ActionProposal:
        proposal = self._repository.get_proposal(proposal_id)
        if proposal is None:
            raise ProposalNotFoundError(f"proposal {proposal_id} does not exist")
        return proposal
