"""Application service enforcing proposal, decision, and execution invariants."""

from collections.abc import Iterable
from datetime import datetime
from typing import Any, cast
from uuid import UUID, uuid4

from pantheon.simulation.models import SimulationScenario, SpeciesConfig, SpeciesKind
from pantheon.world.actions import (
    ActionContext,
    ActionExecutor,
    ActionResult,
    ActionType,
    CreateEntityAction,
    EntityActionExecutor,
    EntityCategory,
    UpdateEntityAttributesAction,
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
    BehaviorAction,
    BehaviorMetric,
    BehaviorOperator,
    BehaviorRule,
    DecisionRecord,
    DecisionResult,
    Entity,
    EvaluationRecord,
    EvaluationResult,
    ExecutionRecord,
    ResourceState,
    SpeciesBehaviorProfile,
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
            # Use logical simulation time so that entities created by agent
            # actions have created_at/updated_at consistent with the simulation
            # timeline, avoiding updated_at < created_at validation errors.
            # Import locally to avoid circular dependency with pantheon.simulation.
            from pantheon.simulation.scenario import simulation_time
            from pantheon.world.immutable import thaw_value

            raw_scenario = world.configuration.settings.get("simulation")
            if raw_scenario is not None:
                scenario = SimulationScenario.model_validate(thaw_value(raw_scenario))
                executed_at = simulation_time(scenario, previous_state.cycle + 1)
            else:
                scenario = None
                executed_at = utc_now()

            # Resolve region_id from changes dict for adjust_region_resource.
            # tune_species_traits y relocate_population se resuelven aquí mismo
            # porque operan sobre la configuración del mundo o varias entidades,
            # no sobre una sola entidad de región.
            skip_executor = False
            if isinstance(proposal.action, UpdateEntityAttributesAction):
                changes = dict(proposal.action.changes)
                governance_action = changes.pop("_governance_action", None)
                if governance_action == "tune_species_traits":
                    resulting_state, events, updated_world = self._tune_species_traits(
                        world, scenario, previous_state, changes, executed_at
                    )
                    action_result = ActionResult(state=resulting_state, events=events)
                    world = updated_world
                    skip_executor = True
                elif governance_action == "relocate_population":
                    resulting_state, events, updated_world = self._relocate_population(
                        world,
                        scenario,
                        previous_state,
                        changes,
                        executed_at,
                        proposal.proposal_id,
                        execution_id,
                    )
                    action_result = ActionResult(state=resulting_state, events=events)
                    world = updated_world
                    skip_executor = True
                elif governance_action == "program_species_behavior":
                    resulting_state, events, updated_world = self._program_species_behavior(
                        world,
                        scenario,
                        previous_state,
                        changes,
                        executed_at,
                        proposal.proposal_id,
                        execution_id,
                    )
                    action_result = ActionResult(state=resulting_state, events=events)
                    world = updated_world
                    skip_executor = True
                else:
                    region_id = changes.pop("_region_id", None)
                    if region_id is not None:
                        # Find the region entity_id from previous_state.entities
                        found_entity_id = None
                        for entity in previous_state.entities.values():
                            if (
                                entity.kind == "region"
                                and entity.attributes.get("region_id") == region_id
                            ):
                                found_entity_id = entity.entity_id
                                break
                        if found_entity_id is not None:
                            # Rebuild proposal with correct entity_id
                            proposal = ActionProposal(
                                proposal_id=proposal.proposal_id,
                                world_id=proposal.world_id,
                                proposer=proposal.proposer,
                                description=proposal.description,
                                action=UpdateEntityAttributesAction(
                                    action_type=ActionType.UPDATE_ENTITY_ATTRIBUTES,
                                    entity_id=found_entity_id,
                                    changes=changes,
                                ),
                                base_world_version=proposal.base_world_version,
                            )
            # Paso 5B: introduce_population / create_species para especies animales
            # crean entidades individuales (kind="individual") con coordenadas 2D
            # dentro de los bounds de la región, en lugar de una entidad population.
            if isinstance(proposal.action, CreateEntityAction) and not skip_executor:
                entity_draft = proposal.action.entity
                attributes = entity_draft.attributes
                species_id = str(attributes.get("species_id", ""))
                species_kind = str(attributes.get("species_kind", ""))
                region_id = str(attributes.get("region_id", ""))
                count_val = attributes.get("count", 0)
                count = int(count_val) if isinstance(count_val, (int, float)) else 1
                if count <= 0:
                    count = 1
                if scenario is not None and species_kind in ("herbivore", "predator") and count > 0:
                    resulting_state, events, updated_world = self._introduce_population_individuals(
                        world,
                        scenario,
                        previous_state,
                        species_id,
                        species_kind,
                        region_id,
                        count,
                        executed_at,
                        proposal.proposal_id,
                        execution_id,
                    )
                    action_result = ActionResult(state=resulting_state, events=events)
                    world = updated_world
                    skip_executor = True
            if not skip_executor:
                action_result = self._action_executor.execute(
                    ActionContext(
                        state=previous_state,
                        proposal=proposal,
                        execution_id=execution_id,
                        executed_at=executed_at,
                    )
                )
            # For create_species, register the new species in world configuration
            if isinstance(proposal.action, CreateEntityAction):
                entity_draft = proposal.action.entity
                attributes = entity_draft.attributes
                species_id = str(attributes.get("species_id", ""))
                if species_id:
                    raw_scenario = world.configuration.settings.get("simulation")
                    if raw_scenario is not None:
                        scenario = SimulationScenario.model_validate(thaw_value(raw_scenario))
                        existing_species_ids = {s.species_id for s in scenario.species}
                        if species_id not in existing_species_ids:
                            rr = attributes.get("reproduction_rate")
                            mr = attributes.get("mortality_rate")
                            cr = attributes.get("consumption_rate")
                            eg = attributes.get("energy_gain")
                            ec = attributes.get("energy_cost")
                            st = attributes.get("starvation_threshold")
                            ie = attributes.get("initial_energy")
                            ma = attributes.get("max_age")
                            new_species = SpeciesConfig(
                                species_id=species_id,
                                name=str(attributes.get("name", species_id)),
                                kind=SpeciesKind(str(attributes.get("species_kind", "herbivore"))),
                                reproduction_rate=float(rr)
                                if isinstance(rr, (int, float))
                                else 0.1,
                                mortality_rate=float(mr) if isinstance(mr, (int, float)) else 0.05,
                                consumption_rate=float(cr) if isinstance(cr, (int, float)) else 1.0,
                                energy_gain=float(eg) if isinstance(eg, (int, float)) else 16.0,
                                energy_cost=float(ec) if isinstance(ec, (int, float)) else 7.0,
                                starvation_threshold=float(st)
                                if isinstance(st, (int, float))
                                else 28.0,
                                initial_energy=float(ie) if isinstance(ie, (int, float)) else 68.0,
                                max_age=int(ma) if isinstance(ma, (int, float)) else 24,
                            )
                            new_species_list = [*list(scenario.species), new_species]
                            new_settings = dict(world.configuration.settings)
                            new_settings["simulation"] = scenario.model_copy(
                                update={"species": tuple(new_species_list)}
                            ).model_dump(mode="json")
                            world = world.model_copy(
                                update={
                                    "configuration": world.configuration.model_copy(
                                        update={"settings": new_settings}
                                    )
                                }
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

    def _tune_species_traits(
        self,
        world: World,
        scenario: SimulationScenario | None,
        previous_state: WorldState,
        changes: dict[str, Any],
        executed_at: datetime,
    ) -> tuple[WorldState, tuple[WorldEvent, ...], World]:
        """Ajusta reproduction_rate / mortality_rate / food_requirement de una especie en la configuración del mundo."""
        species_id = str(changes.get("species_id", ""))
        new_reproduction_rate = changes.get("new_reproduction_rate")
        new_mortality_rate = changes.get("new_mortality_rate")
        new_food_requirement = changes.get("new_food_requirement")

        if scenario is None or not species_id:
            raise WorldDomainError("no se pueden ajustar rasgos sin configuración de simulación")

        species_list = list(scenario.species)
        target_index = None
        for index, species in enumerate(species_list):
            if species.species_id == species_id:
                target_index = index
                break
        if target_index is None:
            raise WorldDomainError(
                f"especie {species_id} no encontrada en la configuración del mundo"
            )

        species = species_list[target_index]
        update: dict[str, Any] = {}
        if new_reproduction_rate is not None:
            value = float(new_reproduction_rate)
            if not 0.01 <= value <= 0.95:
                raise WorldDomainError("new_reproduction_rate debe estar entre 0.01 y 0.95")
            update["reproduction_rate"] = value
        if new_mortality_rate is not None:
            value = float(new_mortality_rate)
            if not 0.01 <= value <= 0.95:
                raise WorldDomainError("new_mortality_rate debe estar entre 0.01 y 0.95")
            update["mortality_rate"] = value
        if new_food_requirement is not None:
            value = float(new_food_requirement)
            if value < 0:
                raise WorldDomainError("food_requirement no puede ser negativo")
            update["food_requirement"] = value

        updated_species = species.model_copy(update=update)
        species_list[target_index] = updated_species
        new_settings = dict(world.configuration.settings)
        new_settings["simulation"] = scenario.model_copy(
            update={"species": tuple(species_list)}
        ).model_dump(mode="json")
        updated_world = world.model_copy(
            update={
                "configuration": world.configuration.model_copy(update={"settings": new_settings})
            }
        )

        resulting_state = WorldState(
            world_id=previous_state.world_id,
            cycle=previous_state.cycle,
            entities=previous_state.entities,
            resources=previous_state.resources,
            version=previous_state.version + 1,
        )
        return resulting_state, (), updated_world

    def _relocate_population(
        self,
        world: World,
        scenario: SimulationScenario | None,
        previous_state: WorldState,
        changes: dict[str, Any],
        executed_at: datetime,
        proposal_id: UUID,
        execution_id: UUID,
    ) -> tuple[WorldState, tuple[WorldEvent, ...], World]:
        """Traslada count individuos de una especie de una región origen a una región destino.

        Busca la población origen directamente entre las entidades activas del
        WorldState por ``species_id`` + ``region_id`` (sin depender de un
        entity_id determinista precalculado). Si hay menos individuos de los
        solicitados pero al menos uno, traslada los disponibles en lugar de
        fallar.
        """
        # Import locally to avoid circular dependency with pantheon.simulation.
        from pantheon.simulation.scenario import population_entity_id

        species_id = str(changes.get("relocate_species_id", ""))
        source_region_id = str(changes.get("relocate_source_region_id", ""))
        target_region_id = str(changes.get("relocate_target_region_id", ""))
        count = int(changes.get("relocate_count", 0))

        if not species_id or not source_region_id or not target_region_id or count <= 0:
            raise WorldDomainError("parámetros de relocate_population incompletos")
        if source_region_id == target_region_id:
            raise WorldDomainError("la región origen y la región destino deben ser distintas")

        target_entity_id = population_entity_id(world.world_id, species_id, target_region_id)

        entities = dict(previous_state.entities)

        # Buscar población origen por species_id + region_id (no por entity_id fijo).
        source_entity = None
        for entity in entities.values():
            if (
                entity.kind == "population"
                and entity.attributes.get("species_id") == species_id
                and entity.attributes.get("region_id") == source_region_id
                and cast(int, entity.attributes.get("count", 0)) > 0
            ):
                source_entity = entity
                break

        if source_entity is None:
            raise WorldDomainError(
                f"no hay población activa de {species_id} en la región origen {source_region_id}"
            )

        source_count = cast(int, source_entity.attributes.get("count", 0))
        actual_moved = min(count, source_count)
        if actual_moved <= 0:
            raise WorldDomainError(
                f"población insuficiente en {source_region_id} para relocalizar {count} individuos"
            )

        # Descontar en la región origen.
        new_source_count = source_count - actual_moved
        new_source_attrs = dict(source_entity.attributes)
        new_source_attrs["count"] = new_source_count
        new_source_attrs = {key: new_source_attrs[key] for key in sorted(new_source_attrs)}
        updated_source = Entity.model_validate(
            {
                **source_entity.model_dump(),
                "attributes": new_source_attrs,
                "updated_at": executed_at,
            }
        )
        entities[source_entity.entity_id] = updated_source

        # Sumar (o crear) en la región destino.
        target_entity = entities.get(target_entity_id)
        if target_entity is not None and target_entity.kind == "population":
            target_count = cast(int, target_entity.attributes.get("count", 0)) + actual_moved
            new_target_attrs = dict(target_entity.attributes)
            new_target_attrs["count"] = target_count
            new_target_attrs = {key: new_target_attrs[key] for key in sorted(new_target_attrs)}
            updated_target = Entity.model_validate(
                {
                    **target_entity.model_dump(),
                    "attributes": new_target_attrs,
                    "updated_at": executed_at,
                }
            )
            entities[target_entity.entity_id] = updated_target
        else:
            base_attrs = dict(source_entity.attributes) if source_entity else {}
            new_target_attrs = {
                "species_id": species_id,
                "species_kind": base_attrs.get("species_kind", "herbivore"),
                "region_id": target_region_id,
                "count": actual_moved,
                "biomass": float(cast(float, base_attrs.get("biomass", 0.0))),
                "energy": float(cast(float, base_attrs.get("energy", 60.0))),
                "age": float(cast(float, base_attrs.get("age", 0.0))),
            }
            new_target_attrs = {key: new_target_attrs[key] for key in sorted(new_target_attrs)}
            new_entity = Entity(
                entity_id=target_entity_id,
                world_id=world.world_id,
                category=source_entity.category,
                kind="population",
                name=f"{species_id} @ {target_region_id}",
                attributes=new_target_attrs,
                created_at=executed_at,
                updated_at=executed_at,
            )
            entities[new_entity.entity_id] = new_entity

        # Evento de auditoría con correlación de ejecución (cuenta real movida).
        event = WorldEvent(
            world_id=world.world_id,
            cycle=previous_state.cycle,
            event_type="population.relocated",
            entity_ids=(source_entity.entity_id, target_entity_id),
            data={
                "species_id": species_id,
                "source_region_id": source_region_id,
                "target_region_id": target_region_id,
                "count": actual_moved,
                "requested_count": count,
            },
            recorded_at=executed_at,
            proposal_id=proposal_id,
            execution_id=execution_id,
        )

        ordered_entities: dict[UUID, Entity] = {}
        for entity_id in sorted(entities, key=str):
            entity = entities[entity_id]
            ordered_entities[entity_id] = Entity.model_validate(
                {
                    **entity.model_dump(),
                    "attributes": {k: entity.attributes[k] for k in sorted(entity.attributes)},
                }
            )

        resulting_state = WorldState(
            world_id=previous_state.world_id,
            cycle=previous_state.cycle,
            entities=ordered_entities,
            resources=previous_state.resources,
            version=previous_state.version + 1,
        )
        return resulting_state, (event,), world

    def _introduce_population_individuals(
        self,
        world: World,
        scenario: SimulationScenario | None,
        previous_state: WorldState,
        species_id: str,
        species_kind: str,
        region_id: str,
        count: int,
        executed_at: datetime,
        proposal_id: UUID,
        execution_id: UUID,
    ) -> tuple[WorldState, tuple[WorldEvent, ...], World]:
        """Crea entidades individuales (kind='individual') con coordenadas 2D
        dentro de los bounds de la región objetivo, para especies animales."""
        # Import locally to avoid circular dependency with pantheon.simulation.
        from pantheon.simulation.scenario import individual_entity_id

        if scenario is None:
            raise WorldDomainError("no se pueden crear individuos sin configuración de simulación")

        # Buscar la región objetivo y sus bounds
        region_entity = None
        for entity in previous_state.entities.values():
            if entity.kind == "region" and entity.attributes.get("region_id") == region_id:
                region_entity = entity
                break
        if region_entity is None:
            raise WorldDomainError(f"región {region_id} no encontrada")

        region_attrs = dict(region_entity.attributes)
        bounds = region_attrs.get("bounds")
        if bounds is None:
            # Fallback: construir bounds desde x, y, width, height
            bounds = {
                "x_min": float(cast(float, region_attrs.get("x", 0))),
                "y_min": float(cast(float, region_attrs.get("y", 0))),
                "x_max": float(cast(float, region_attrs.get("x", 0))) + float(cast(float, region_attrs.get("width", 0))),
                "y_max": float(cast(float, region_attrs.get("y", 0))) + float(cast(float, region_attrs.get("height", 0))),
            }
        bounds_dict = cast(dict[str, Any], bounds)

        x_min = float(cast(float, bounds_dict.get("x_min", 0)))
        y_min = float(cast(float, bounds_dict.get("y_min", 0)))
        x_max = float(cast(float, bounds_dict.get("x_max", 1000)))
        y_max = float(cast(float, bounds_dict.get("y_max", 1000)))

        # Obtener la configuración de la especie para energía inicial, etc.
        species_cfg = None
        for s in scenario.species:
            if s.species_id == species_id:
                species_cfg = s
                break

        # RNG determinista basado en el mundo, ciclo y especie
        import hashlib

        digest = hashlib.sha256(
            f"{world.world_id}:{species_id}:{region_id}:{previous_state.cycle + 1}".encode()
        ).digest()
        rng_seed = int.from_bytes(digest[:8], "big")
        import random

        rng = random.Random(rng_seed)

        entities = dict(previous_state.entities)
        created_entity_ids = []

        for i in range(count):
            entity_id = individual_entity_id(
                world.world_id, species_id, region_id, previous_state.cycle + 1, i
            )
            x = rng.uniform(x_min, x_max)
            y = rng.uniform(y_min, y_max)
            initial_energy = (
                float(species_cfg.initial_energy)
                if species_cfg
                else 68.0
                if species_kind == "herbivore"
                else 72.0
            )
            attrs = {
                "species_id": species_id,
                "species_kind": species_kind,
                "region_id": region_id,
                "age": 0,
                "health": initial_energy,
                "energy": initial_energy,
                "hunger": round(rng.uniform(0.1, 0.4), 4),
                "thirst": round(rng.uniform(0.1, 0.4), 4),
                "behavior_state": "wander",
                "target_entity_id": None,
                "x": round(x, 2),
                "y": round(y, 2),
            }
            attrs = {k: attrs[k] for k in sorted(attrs)}
            new_entity = Entity(
                entity_id=entity_id,
                world_id=world.world_id,
                category=EntityCategory.ANIMAL,
                kind="individual",
                name=f"{species_id} #{i + 1} @ {region_id}",
                attributes=attrs,
                created_at=executed_at,
                updated_at=executed_at,
            )
            entities[entity_id] = new_entity
            created_entity_ids.append(entity_id)

        # Evento de auditoría
        event = WorldEvent(
            world_id=world.world_id,
            cycle=previous_state.cycle,
            event_type="population.introduced",
            entity_ids=tuple(created_entity_ids),
            data={
                "species_id": species_id,
                "species_kind": species_kind,
                "region_id": region_id,
                "count": count,
            },
            recorded_at=executed_at,
            proposal_id=proposal_id,
            execution_id=execution_id,
        )

        ordered_entities: dict[UUID, Entity] = {}
        for entity_id in sorted(entities, key=str):
            entity = entities[entity_id]
            ordered_entities[entity_id] = Entity.model_validate(
                {
                    **entity.model_dump(),
                    "attributes": {k: entity.attributes[k] for k in sorted(entity.attributes)},
                }
            )

        resulting_state = WorldState(
            world_id=previous_state.world_id,
            cycle=previous_state.cycle,
            entities=ordered_entities,
            resources=previous_state.resources,
            version=previous_state.version + 1,
        )
        return resulting_state, (event,), world

    def _program_species_behavior(
        self,
        world: World,
        scenario: SimulationScenario | None,
        previous_state: WorldState,
        changes: dict[str, Any],
        executed_at: datetime,
        proposal_id: UUID,
        execution_id: UUID,
    ) -> tuple[WorldState, tuple[WorldEvent, ...], World]:
        """Actualiza el behavior_profile de una especie en la configuración del mundo."""
        if scenario is None:
            raise WorldDomainError(
                "no se puede programar comportamiento sin configuración de simulación"
            )

        species_id = str(changes.get("species_id", ""))
        if not species_id:
            raise WorldDomainError("species_id es requerido para program_species_behavior")

        species_list = list(scenario.species)
        target_index = None
        for index, species in enumerate(species_list):
            if species.species_id == species_id:
                target_index = index
                break
        if target_index is None:
            raise WorldDomainError(
                f"especie {species_id} no encontrada en la configuración del mundo"
            )

        species = species_list[target_index]

        # Construir el nuevo behavior_profile a partir del actual y los cambios
        current_bp: dict[str, Any] = {}
        if species.behavior_profile is not None:
            current_bp = dict(species.behavior_profile)

        bp_update: dict[str, Any] = {}
        speed = changes.get("speed")
        if speed is not None:
            value = float(speed)
            if not 2.0 <= value <= 40.0:
                raise WorldDomainError("speed debe estar entre 2.0 y 40.0")
            bp_update["speed"] = value
        vision_radius = changes.get("vision_radius")
        if vision_radius is not None:
            value = float(vision_radius)
            if not 20.0 <= value <= 250.0:
                raise WorldDomainError("vision_radius debe estar entre 20.0 y 250.0")
            bp_update["vision_radius"] = value
        pack_hunting = changes.get("pack_hunting")
        if pack_hunting is not None:
            bp_update["pack_hunting"] = bool(pack_hunting)
        energy_cost_move = changes.get("energy_cost_move")
        if energy_cost_move is not None:
            value = float(energy_cost_move)
            if not 0.005 <= value <= 0.1:
                raise WorldDomainError("energy_cost_move debe estar entre 0.005 y 0.1")
            bp_update["energy_cost_move"] = value
        rules = changes.get("rules")
        if rules is not None:
            validated_rules = []
            for rule_dict in rules:
                rule = BehaviorRule(
                    priority=int(rule_dict["priority"]),
                    metric=BehaviorMetric(rule_dict["metric"]),
                    operator=BehaviorOperator(rule_dict["operator"]),
                    threshold=float(rule_dict["threshold"]),
                    action=BehaviorAction(rule_dict["action"]),
                    target_biome=rule_dict.get("target_biome"),
                )
                validated_rules.append(rule)
            bp_update["rules"] = tuple(validated_rules)

        new_bp = {**current_bp, **bp_update}
        new_profile = SpeciesBehaviorProfile.model_validate(new_bp)

        updated_species = species.model_copy(update={"behavior_profile": new_profile})
        species_list[target_index] = updated_species
        new_settings = dict(world.configuration.settings)
        new_settings["simulation"] = scenario.model_copy(
            update={"species": tuple(species_list)}
        ).model_dump(mode="json")
        updated_world = world.model_copy(
            update={
                "configuration": world.configuration.model_copy(update={"settings": new_settings})
            }
        )

        # Evento de auditoría
        event = WorldEvent(
            world_id=world.world_id,
            cycle=previous_state.cycle,
            event_type="species.behavior_programmed",
            entity_ids=(),
            data={
                "species_id": species_id,
                "changes": bp_update,
            },
            recorded_at=executed_at,
            proposal_id=proposal_id,
            execution_id=execution_id,
        )

        resulting_state = WorldState(
            world_id=previous_state.world_id,
            cycle=previous_state.cycle,
            entities=previous_state.entities,
            resources=previous_state.resources,
            version=previous_state.version + 1,
        )
        return resulting_state, (event,), updated_world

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
