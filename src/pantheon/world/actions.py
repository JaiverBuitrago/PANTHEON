"""Controlled generic actions and their pure state-transition executor."""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Annotated, Literal, Protocol
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from pantheon.world.errors import ActionValidationError, EntityNotFoundError
from pantheon.world.immutable import FrozenJsonObject

if TYPE_CHECKING:
    from pantheon.world.models import ActionProposal, WorldEvent, WorldState


class ActionType(StrEnum):
    """Small set of structurally supported world mutations."""

    CREATE_ENTITY = "entity.create"
    UPDATE_ENTITY_ATTRIBUTES = "entity.update_attributes"
    DELETE_ENTITY = "entity.delete"


class EntityCategory(StrEnum):
    """Broad categories supported without assigning category-specific behavior."""

    ORGANISM = "organism"
    SPECIES = "species"
    PLANT = "plant"
    ANIMAL = "animal"
    RESOURCE = "resource"
    SETTLEMENT = "settlement"
    ENVIRONMENT = "environment"
    OTHER = "other"


class ActionModel(BaseModel):
    """Base configuration for discriminated action parameters."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class EntityDraft(ActionModel):
    """Entity data supplied at proposal time, excluding world and execution timestamps."""

    entity_id: UUID = Field(default_factory=uuid4)
    category: EntityCategory
    kind: str = Field(min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=200)
    attributes: FrozenJsonObject = Field(default_factory=dict)


class CreateEntityAction(ActionModel):
    """Add a new, explicitly identified entity."""

    action_type: Literal[ActionType.CREATE_ENTITY] = ActionType.CREATE_ENTITY
    entity: EntityDraft


class UpdateEntityAttributesAction(ActionModel):
    """Merge changes only into the extensible attributes of an existing entity."""

    action_type: Literal[ActionType.UPDATE_ENTITY_ATTRIBUTES] = ActionType.UPDATE_ENTITY_ATTRIBUTES
    entity_id: UUID
    changes: FrozenJsonObject = Field(min_length=1)


class DeleteEntityAction(ActionModel):
    """Remove an existing entity from current state; audit snapshots remain available."""

    action_type: Literal[ActionType.DELETE_ENTITY] = ActionType.DELETE_ENTITY
    entity_id: UUID


Action = Annotated[
    CreateEntityAction | UpdateEntityAttributesAction | DeleteEntityAction,
    Field(discriminator="action_type"),
]


@dataclass(frozen=True, slots=True)
class ActionContext:
    """Input supplied by the application service to the controlled executor."""

    state: "WorldState"
    proposal: "ActionProposal"
    execution_id: UUID
    executed_at: datetime


@dataclass(frozen=True, slots=True)
class ActionResult:
    """New state and events, with no persistence side effects."""

    state: "WorldState"
    events: tuple["WorldEvent", ...]


class ActionExecutor(Protocol):
    """Boundary for controlled action execution, replaceable without changing persistence."""

    def execute(self, context: ActionContext) -> ActionResult:
        """Validate and apply one proposal to an isolated state copy."""
        ...


class EntityActionExecutor:
    """Pure executor for the three generic entity actions."""

    def execute(self, context: ActionContext) -> ActionResult:
        from pantheon.world.models import Entity, WorldEvent, WorldState

        proposal = context.proposal
        state = context.state
        action = proposal.action
        next_version = state.version + 1
        event_data: dict[str, JsonValue]

        if isinstance(action, CreateEntityAction):
            draft = action.entity
            if draft.entity_id in state.entities:
                raise ActionValidationError(
                    f"entity {draft.entity_id} already exists in world {state.world_id}"
                )
            entity = Entity(
                entity_id=draft.entity_id,
                world_id=state.world_id,
                category=draft.category,
                kind=draft.kind,
                name=draft.name,
                attributes=draft.attributes,
                created_at=context.executed_at,
                updated_at=context.executed_at,
            )
            entities = {**state.entities, entity.entity_id: entity}
            event_type = "entity.created"
            event_data = {"entity": entity.model_dump(mode="json")}
        elif isinstance(action, UpdateEntityAttributesAction):
            existing_entity = state.entities.get(action.entity_id)
            if existing_entity is None:
                raise EntityNotFoundError(
                    f"entity {action.entity_id} does not exist in world {state.world_id}"
                )
            updated_entity = Entity.model_validate(
                {
                    **existing_entity.model_dump(),
                    "attributes": {**existing_entity.attributes, **action.changes},
                    "updated_at": context.executed_at,
                }
            )
            entities = {**state.entities, existing_entity.entity_id: updated_entity}
            entity = updated_entity
            event_type = "entity.attributes_updated"
            event_data = {
                "entity_id": str(entity.entity_id),
                "changes": dict(action.changes),
            }
        elif isinstance(action, DeleteEntityAction):
            existing_entity = state.entities.get(action.entity_id)
            if existing_entity is None:
                raise EntityNotFoundError(
                    f"entity {action.entity_id} does not exist in world {state.world_id}"
                )
            entity = existing_entity
            entities = {
                key: value for key, value in state.entities.items() if key != entity.entity_id
            }
            event_type = "entity.deleted"
            event_data = {"entity": entity.model_dump(mode="json")}
        else:
            raise ActionValidationError("unsupported action structure")

        new_state = WorldState(
            world_id=state.world_id,
            cycle=state.cycle,
            entities=entities,
            resources=state.resources,
            version=next_version,
        )
        event = WorldEvent(
            world_id=state.world_id,
            cycle=state.cycle,
            event_type=event_type,
            entity_ids=(entity.entity_id,),
            data=event_data,
            recorded_at=context.executed_at,
            proposal_id=proposal.proposal_id,
            execution_id=context.execution_id,
        )
        return ActionResult(state=new_state, events=(event,))
