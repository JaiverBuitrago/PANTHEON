"""Universe-independent contracts for worlds, changes, and audit records."""

from collections.abc import Mapping
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Self
from uuid import UUID, uuid4

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    PlainSerializer,
    model_validator,
)

from pantheon.world.actions import Action, EntityCategory
from pantheon.world.immutable import FrozenJsonObject, freeze_value, thaw_value


def utc_now() -> datetime:
    """Return the current timezone-aware UTC time."""
    return datetime.now(UTC)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("datetime must be timezone-aware")
    return value.astimezone(UTC)


UtcDatetime = Annotated[datetime, AfterValidator(_as_utc)]


class DomainModel(BaseModel):
    """Strict boundary shared by all persisted domain contracts."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class WorldConfiguration(DomainModel):
    """Generic configuration; universe-specific settings remain structured JSON values."""

    schema_version: int = Field(default=1, ge=1)
    time_unit: str = Field(default="cycle", min_length=1, max_length=50)
    settings: FrozenJsonObject = Field(default_factory=dict)


class World(DomainModel):
    """Identity and current version of an administered universe."""

    world_id: UUID = Field(default_factory=uuid4)
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    created_at: UtcDatetime = Field(default_factory=utc_now)
    state_version: int = Field(default=0, ge=0)
    configuration: WorldConfiguration = Field(default_factory=WorldConfiguration)


class Entity(DomainModel):
    """An explicitly identified element in the current state of a world."""

    entity_id: UUID = Field(default_factory=uuid4)
    world_id: UUID
    category: EntityCategory
    kind: str = Field(min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=200)
    attributes: FrozenJsonObject = Field(default_factory=dict)
    created_at: UtcDatetime = Field(default_factory=utc_now)
    updated_at: UtcDatetime = Field(default_factory=utc_now)

    @model_validator(mode="after")
    def validate_timeline(self) -> Self:
        if self.updated_at < self.created_at:
            raise ValueError("updated_at cannot precede created_at")
        return self


class ResourceState(DomainModel):
    """A typed resource balance, independent from entities of category RESOURCE."""

    resource_type: str = Field(min_length=1, max_length=100)
    quantity: Decimal = Decimal(0)
    unit: str = Field(min_length=1, max_length=50)
    attributes: FrozenJsonObject = Field(default_factory=dict)


FrozenEntities = Annotated[
    Mapping[UUID, Entity],
    AfterValidator(freeze_value),
    PlainSerializer(thaw_value, return_type=dict[UUID, Entity]),
]
FrozenResources = Annotated[
    Mapping[str, ResourceState],
    AfterValidator(freeze_value),
    PlainSerializer(thaw_value, return_type=dict[str, ResourceState]),
]


class WorldState(DomainModel):
    """Current structured snapshot; version changes only after an executed action."""

    world_id: UUID
    cycle: int = Field(default=0, ge=0)
    entities: FrozenEntities = Field(default_factory=dict)
    resources: FrozenResources = Field(default_factory=dict)
    version: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def validate_contents(self) -> Self:
        for entity_id, entity in self.entities.items():
            if entity_id != entity.entity_id:
                raise ValueError("entity mapping key must match entity_id")
            if entity.world_id != self.world_id:
                raise ValueError("every entity must belong to the state world")
        for resource_type, resource in self.resources.items():
            if resource_type != resource.resource_type:
                raise ValueError("resource mapping key must match resource_type")
        return self


class WorldEvent(DomainModel):
    """An immutable, structured occurrence linked to its causal execution when applicable."""

    event_id: UUID = Field(default_factory=uuid4)
    world_id: UUID
    cycle: int = Field(ge=0)
    event_type: str = Field(
        min_length=3,
        max_length=100,
        pattern=r"^[a-z][a-z0-9_]*(?:\.[a-z0-9_]+)+$",
    )
    entity_ids: tuple[UUID, ...] = Field(default_factory=tuple)
    data: FrozenJsonObject = Field(default_factory=dict)
    recorded_at: UtcDatetime = Field(default_factory=utc_now)
    proposal_id: UUID | None = None
    execution_id: UUID | None = None
    cycle_id: UUID | None = None

    @model_validator(mode="after")
    def validate_correlation(self) -> Self:
        if len(set(self.entity_ids)) != len(self.entity_ids):
            raise ValueError("entity_ids cannot contain duplicates")
        if (self.proposal_id is None) != (self.execution_id is None):
            raise ValueError("proposal_id and execution_id must be provided together")
        if self.cycle_id is not None and (
            self.proposal_id is not None or self.execution_id is not None
        ):
            raise ValueError("cycle correlation cannot be combined with action correlation")
        return self


class ActionProposal(DomainModel):
    """An immutable request to change a specific world version; it has no execution behavior."""

    proposal_id: UUID = Field(default_factory=uuid4)
    world_id: UUID
    proposer: str = Field(min_length=1, max_length=200)
    description: str = Field(min_length=1, max_length=2000)
    action: Action
    base_world_version: int = Field(ge=0)
    created_at: UtcDatetime = Field(default_factory=utc_now)


class EvaluationResult(StrEnum):
    """Outcome supplied by one evaluator, separate from the final decision."""

    PASS = "pass"
    FAIL = "fail"


class IssueSeverity(StrEnum):
    """Machine-readable severity for an evaluation issue."""

    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


class EvaluationIssue(DomainModel):
    """A structured restriction or problem found during evaluation."""

    code: str = Field(min_length=1, max_length=100)
    message: str = Field(min_length=1, max_length=1000)
    severity: IssueSeverity
    details: FrozenJsonObject = Field(default_factory=dict)


class EvaluationRecord(DomainModel):
    """One evaluator's immutable assessment of a proposal."""

    evaluation_id: UUID = Field(default_factory=uuid4)
    proposal_id: UUID
    evaluator: str = Field(min_length=1, max_length=200)
    result: EvaluationResult
    justification: str = Field(min_length=1, max_length=2000)
    issues: tuple[EvaluationIssue, ...] = Field(default_factory=tuple)
    evaluated_at: UtcDatetime = Field(default_factory=utc_now)


class DecisionResult(StrEnum):
    """Final outcome of the decision process."""

    APPROVED = "approved"
    REJECTED = "rejected"


class DecisionRecord(DomainModel):
    """Final decision, later enriched atomically with its successful execution reference."""

    decision_id: UUID = Field(default_factory=uuid4)
    proposal_id: UUID
    result: DecisionResult
    decided_by: str = Field(min_length=1, max_length=200)
    evaluation_ids: tuple[UUID, ...] = Field(min_length=1)
    reason: str = Field(min_length=1, max_length=2000)
    decided_at: UtcDatetime = Field(default_factory=utc_now)
    resulting_world_version: int | None = Field(default=None, ge=1)
    execution_id: UUID | None = None

    @model_validator(mode="after")
    def validate_execution_link(self) -> Self:
        if len(set(self.evaluation_ids)) != len(self.evaluation_ids):
            raise ValueError("evaluation_ids cannot contain duplicates")
        has_version = self.resulting_world_version is not None
        has_execution = self.execution_id is not None
        if has_version != has_execution:
            raise ValueError("resulting_world_version and execution_id must be set together")
        if self.result is DecisionResult.REJECTED and has_execution:
            raise ValueError("a rejected proposal cannot have an execution")
        return self


class ExecutionResult(StrEnum):
    """Persisted execution outcomes; failed attempts currently roll back without a record."""

    SUCCEEDED = "succeeded"


class ExecutionRecord(DomainModel):
    """Self-contained evidence of a successful atomic state transition."""

    execution_id: UUID = Field(default_factory=uuid4)
    world_id: UUID
    proposal_id: UUID
    decision_id: UUID
    previous_state: WorldState
    resulting_state: WorldState
    events: tuple[WorldEvent, ...] = Field(default_factory=tuple)
    result: ExecutionResult = ExecutionResult.SUCCEEDED
    executed_at: UtcDatetime = Field(default_factory=utc_now)

    @model_validator(mode="after")
    def validate_transition(self) -> Self:
        if self.previous_state.world_id != self.world_id:
            raise ValueError("previous_state belongs to a different world")
        if self.resulting_state.world_id != self.world_id:
            raise ValueError("resulting_state belongs to a different world")
        if self.resulting_state.version != self.previous_state.version + 1:
            raise ValueError("resulting state must increment the version exactly once")
        if self.resulting_state.cycle != self.previous_state.cycle:
            raise ValueError("generic actions cannot advance the simulation cycle")
        for event in self.events:
            if event.world_id != self.world_id:
                raise ValueError("event belongs to a different world")
            if event.proposal_id != self.proposal_id or event.execution_id != self.execution_id:
                raise ValueError("event correlation does not match the execution")
        return self


class CycleRecord(DomainModel):
    """Auditable natural-time transition, independent of proposals and human decisions."""

    cycle_id: UUID = Field(default_factory=uuid4)
    world_id: UUID
    engine: str = Field(min_length=1, max_length=100)
    seed: int
    previous_state: WorldState
    resulting_state: WorldState
    events: tuple[WorldEvent, ...] = Field(default_factory=tuple)
    result: ExecutionResult = ExecutionResult.SUCCEEDED
    executed_at: UtcDatetime = Field(default_factory=utc_now)

    @model_validator(mode="after")
    def validate_transition(self) -> Self:
        if self.previous_state.world_id != self.world_id:
            raise ValueError("previous_state belongs to a different world")
        if self.resulting_state.world_id != self.world_id:
            raise ValueError("resulting_state belongs to a different world")
        if self.resulting_state.version != self.previous_state.version + 1:
            raise ValueError("cycle must increment the version exactly once")
        if self.resulting_state.cycle != self.previous_state.cycle + 1:
            raise ValueError("cycle must increment time exactly once")
        for event in self.events:
            if event.world_id != self.world_id or event.cycle_id != self.cycle_id:
                raise ValueError("event correlation does not match the cycle")
            if event.cycle != self.resulting_state.cycle:
                raise ValueError("event cycle must match the resulting state")
        return self


class WorldHistory(DomainModel):
    """Complete current and historical evidence needed to audit one world."""

    world: World
    state: WorldState
    proposals: tuple[ActionProposal, ...]
    evaluations: tuple[EvaluationRecord, ...]
    decisions: tuple[DecisionRecord, ...]
    executions: tuple[ExecutionRecord, ...]
    cycles: tuple[CycleRecord, ...] = Field(default_factory=tuple)
    events: tuple[WorldEvent, ...]


# =============================================================================
# Paso 5A: Topología 2D y reglas de comportamiento declarativas
# =============================================================================


class BehaviorMetric(StrEnum):
    """Métrica interna evaluada por una regla de comportamiento."""

    THIRST = "thirst"
    HUNGER = "hunger"
    ENERGY = "energy"
    PREDATOR_DISTANCE = "predator_distance"
    PREY_DISTANCE = "prey_distance"
    ALWAYS = "always"


class BehaviorOperator(StrEnum):
    """Operador de comparación para la condición de una regla."""

    GT = ">"
    LT = "<"
    GTE = ">="
    LTE = "<="


class BehaviorAction(StrEnum):
    """Acción resultante de una regla de comportamiento."""

    SEEK_WATER = "seek_water"
    GRAZE = "graze"
    HUNT_PREY = "hunt_prey"
    FLEE_PREDATOR = "flee_predator"
    REST = "rest"
    WANDER = "wander"


class BehaviorRule(DomainModel):
    """Una regla declarativa de comportamiento para una especie.

    Si se cumple la condición (métrica operador umbral), el individuo
    ejecuta la acción asociada. Las reglas se evalúan por prioridad
    descendente y la primera que coincida define el estado de comportamiento.
    """

    priority: int = Field(ge=0, description="Prioridad; menor número = mayor prioridad")
    metric: BehaviorMetric = Field(description="Métrica interna a evaluar")
    operator: BehaviorOperator = Field(description="Operador de comparación")
    threshold: float = Field(description="Umbral de activación")
    action: BehaviorAction = Field(description="Acción a ejecutar si se cumple la condición")
    target_biome: str | None = Field(
        default=None,
        description="Bioma objetivo opcional (ej. 'forest' para huir, región con más recursos)",
    )


class SpeciesBehaviorProfile(DomainModel):
    """Perfil de comportamiento declarativo y determinista para una especie."""

    speed: float = Field(ge=0, description="Unidades de movimiento por ciclo")
    vision_radius: float = Field(ge=0, description="Radio de detección en unidades del plano 2D")
    diet: str = Field(description="Tipo de dieta: 'herbivore', 'carnivore' o 'none'")
    pack_hunting: bool = Field(
        default=False, description="Si cazan en manada con bonifico de éxito"
    )
    energy_cost_move: float = Field(ge=0, description="Costo energético por unidad de movimiento")
    rules: tuple[BehaviorRule, ...] = Field(
        description="Lista ordenada de reglas de comportamiento"
    )


# =============================================================================
# Perfiles de comportamiento por defecto (deterministas, por semilla)
# =============================================================================

DEFAULT_DEER_BEHAVIOR = SpeciesBehaviorProfile(
    speed=12.0,
    vision_radius=90.0,
    diet="herbivore",
    pack_hunting=False,
    energy_cost_move=0.5,
    rules=(
        BehaviorRule(
            priority=1,
            metric=BehaviorMetric.PREDATOR_DISTANCE,
            operator=BehaviorOperator.LT,
            threshold=90.0,
            action=BehaviorAction.FLEE_PREDATOR,
            target_biome="forest",
        ),
        BehaviorRule(
            priority=2,
            metric=BehaviorMetric.THIRST,
            operator=BehaviorOperator.GT,
            threshold=0.6,
            action=BehaviorAction.SEEK_WATER,
            target_biome=None,
        ),
        BehaviorRule(
            priority=3,
            metric=BehaviorMetric.HUNGER,
            operator=BehaviorOperator.GT,
            threshold=0.35,
            action=BehaviorAction.GRAZE,
            target_biome=None,
        ),
        BehaviorRule(
            priority=4,
            metric=BehaviorMetric.ALWAYS,
            operator=BehaviorOperator.GTE,
            threshold=0.0,
            action=BehaviorAction.WANDER,
            target_biome=None,
        ),
    ),
)

DEFAULT_WOLF_BEHAVIOR = SpeciesBehaviorProfile(
    speed=15.0,
    vision_radius=110.0,
    diet="carnivore",
    pack_hunting=True,
    energy_cost_move=0.7,
    rules=(
        BehaviorRule(
            priority=1,
            metric=BehaviorMetric.THIRST,
            operator=BehaviorOperator.GT,
            threshold=0.65,
            action=BehaviorAction.SEEK_WATER,
            target_biome=None,
        ),
        BehaviorRule(
            priority=2,
            metric=BehaviorMetric.HUNGER,
            operator=BehaviorOperator.GT,
            threshold=0.4,
            action=BehaviorAction.HUNT_PREY,
            target_biome=None,
        ),
        BehaviorRule(
            priority=3,
            metric=BehaviorMetric.ENERGY,
            operator=BehaviorOperator.LT,
            threshold=0.25,
            action=BehaviorAction.REST,
            target_biome=None,
        ),
        BehaviorRule(
            priority=4,
            metric=BehaviorMetric.ALWAYS,
            operator=BehaviorOperator.GTE,
            threshold=0.0,
            action=BehaviorAction.WANDER,
            target_biome=None,
        ),
    ),
)

DEFAULT_GRASS_BEHAVIOR = SpeciesBehaviorProfile(
    speed=0.0,
    vision_radius=0.0,
    diet="none",
    pack_hunting=False,
    energy_cost_move=0.0,
    rules=(
        BehaviorRule(
            priority=1,
            metric=BehaviorMetric.ALWAYS,
            operator=BehaviorOperator.GTE,
            threshold=0.0,
            action=BehaviorAction.REST,
            target_biome=None,
        ),
    ),
)
