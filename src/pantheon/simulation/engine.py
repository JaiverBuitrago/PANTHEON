"""Pure deterministic ecosystem engine; it never touches persistence or Godot."""

import hashlib
import math
import random
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import cast
from uuid import UUID, uuid5

from pydantic import JsonValue

from pantheon.simulation.models import (
    CycleStatistics,
    SimulationScenario,
    SpeciesConfig,
    SpeciesKind,
)
from pantheon.simulation.scenario import (
    SIMULATION_NAMESPACE,
    individual_entity_id,
)
from pantheon.simulation.statistics import compute_statistics
from pantheon.simulation.values import integer as _integer
from pantheon.simulation.values import number as _number
from pantheon.simulation.values import text as _text
from pantheon.world.actions import EntityCategory
from pantheon.world.models import Entity, ResourceState, WorldEvent, WorldState

_MAX_ENERGY = 100.0


@dataclass(frozen=True, slots=True)
class EngineResult:
    """New state, produced events, and measurements for one cycle."""

    state: WorldState
    events: tuple[WorldEvent, ...]
    statistics: CycleStatistics


@dataclass
class _RegionState:
    entity: Entity
    region_id: str
    water: float
    water_capacity: float
    water_replenishment: float
    plant_capacity: float
    x: int
    y: int
    width: int
    height: int


@dataclass
class _PopulationState:
    entity: Entity
    species: SpeciesConfig
    region_id: str
    count: int
    biomass: float
    energy: float
    age: float
    removed: bool = False


@dataclass
class _IndividualState:
    entity: Entity
    species: SpeciesConfig
    region_id: str
    energy: float
    age: int
    health: float
    behavior: str
    removed: bool = False


def _clamp(value: float, minimum: float, maximum: float) -> float:
    return max(minimum, min(maximum, value))


def _rng(scenario: SimulationScenario, cycle: int, label: str) -> random.Random:
    digest = hashlib.sha256(f"{scenario.seed}:{cycle}:{label}".encode()).digest()
    return random.Random(int.from_bytes(digest, "big"))


def _stochastic_round(value: float, rng: random.Random) -> int:
    if value <= 0:
        return 0
    base = math.floor(value)
    return base + (1 if rng.random() < (value - base) else 0)


def _updated_entity(
    entity: Entity, attributes: dict[str, JsonValue], timestamp: datetime
) -> Entity:
    return Entity.model_validate(
        {**entity.model_dump(), "attributes": attributes, "updated_at": timestamp}
    )


def _consume_plants(plants: list[_PopulationState], amount: float) -> float:
    total = sum(plant.biomass for plant in plants)
    if total <= 0 or amount <= 0:
        return 0.0
    consumed = min(amount, total)
    for plant in plants:
        share = plant.biomass / total
        plant.biomass = max(0.0, plant.biomass - consumed * share)
    return consumed


def _consume_prey(
    prey: list[_PopulationState], amount: float, rng: random.Random
) -> dict[UUID, int]:
    total = sum(population.count for population in prey)
    if total <= 0 or amount <= 0:
        return {}
    target = min(total, _stochastic_round(amount, rng))
    if target <= 0:
        return {}
    raw = [target * population.count / total for population in prey]
    allocation = [math.floor(value) for value in raw]
    remainder = target - sum(allocation)
    order = sorted(
        range(len(prey)),
        key=lambda index: (-(raw[index] - allocation[index]), str(prey[index].entity.entity_id)),
    )
    for index in order[:remainder]:
        allocation[index] += 1
    deaths: dict[UUID, int] = {}
    for population, take in zip(prey, allocation, strict=True):
        actual = min(take, population.count)
        population.count -= actual
        if actual > 0:
            deaths[population.entity.entity_id] = actual
    return deaths


class EcosystemEngine:
    """Apply one explicit, reproducible ecological cycle to an isolated state."""

    engine_id = "ecosystem-v1"

    def advance(
        self,
        *,
        state: WorldState,
        scenario: SimulationScenario,
        cycle_id: UUID,
        logical_time: datetime,
    ) -> EngineResult:
        next_cycle = state.cycle + 1
        next_version = state.version + 1
        world_id = state.world_id
        species_by_id = {species.species_id: species for species in scenario.species}

        region_states: dict[str, _RegionState] = {}
        populations: list[_PopulationState] = []
        individuals: list[_IndividualState] = []
        for entity in state.entities.values():
            attributes = entity.attributes
            if entity.kind == "region":
                region_id = _text(attributes.get("region_id"))
                if not region_id:
                    continue
                region_states[region_id] = _RegionState(
                    entity=entity,
                    region_id=region_id,
                    water=_number(attributes.get("water")),
                    water_capacity=_number(attributes.get("water_capacity")),
                    water_replenishment=_number(attributes.get("water_replenishment")),
                    plant_capacity=_number(attributes.get("plant_capacity")),
                    x=_integer(attributes.get("x")),
                    y=_integer(attributes.get("y")),
                    width=_integer(attributes.get("width"), 1),
                    height=_integer(attributes.get("height"), 1),
                )
            elif entity.kind == "population":
                species = species_by_id.get(_text(attributes.get("species_id")))
                region_id = _text(attributes.get("region_id"))
                if species is None or region_id not in region_states:
                    continue
                populations.append(
                    _PopulationState(
                        entity=entity,
                        species=species,
                        region_id=region_id,
                        count=_integer(attributes.get("count")),
                        biomass=_number(attributes.get("biomass")),
                        energy=_number(attributes.get("energy"), species.initial_energy),
                        age=_number(attributes.get("age")),
                    )
                )
            elif entity.kind == "individual":
                species = species_by_id.get(_text(attributes.get("species_id")))
                region_id = _text(attributes.get("region_id"))
                if species is None or region_id not in region_states:
                    continue
                individuals.append(
                    _IndividualState(
                        entity=entity,
                        species=species,
                        region_id=region_id,
                        energy=_number(attributes.get("energy"), species.initial_energy),
                        age=_integer(attributes.get("age")),
                        health=_number(attributes.get("health"), species.initial_energy),
                        behavior=_text(attributes.get("behavior"), "resting"),
                    )
                )
        populations.sort(key=lambda population: str(population.entity.entity_id))
        individuals.sort(key=lambda individual: str(individual.entity.entity_id))

        events: list[WorldEvent] = []
        event_sequence = 0

        def emit(
            event_type: str,
            *,
            entity_ids: tuple[UUID, ...] = (),
            data: dict[str, JsonValue] | None = None,
        ) -> None:
            nonlocal event_sequence
            events.append(
                WorldEvent(
                    event_id=uuid5(
                        SIMULATION_NAMESPACE,
                        f"{world_id}:event:{next_cycle}:{event_sequence}",
                    ),
                    world_id=world_id,
                    cycle=next_cycle,
                    event_type=event_type,
                    entity_ids=entity_ids,
                    data=data or {},
                    recorded_at=logical_time,
                    cycle_id=cycle_id,
                )
            )
            event_sequence += 1

        births_total = 0
        deaths_total = 0
        predation_total = 0
        extinctions_total = 0

        # 1. Water replenishment and plant regeneration.
        for region in region_states.values():
            if region.water_capacity > 0:
                region.water = min(
                    region.water_capacity,
                    region.water
                    + region.water_replenishment * (region.water_capacity - region.water),
                )
            else:
                region.water = 0.0
        for population in populations:
            if population.species.kind is not SpeciesKind.PLANT:
                continue
            region = region_states[population.region_id]
            if region.plant_capacity <= 0:
                population.biomass = 0.0
                continue
            water_factor = (
                0.25 + 0.75 * region.water / region.water_capacity
                if region.water_capacity > 0
                else 1.0
            )
            relative = _clamp(population.biomass / region.plant_capacity, 0.0, 1.0)
            growth = (
                population.biomass
                * population.species.reproduction_rate
                * (1.0 - relative)
                * water_factor
            )
            seed_growth = 0.01 * region.plant_capacity * water_factor * (1.0 - relative)
            mortality = population.biomass * population.species.mortality_rate
            population.biomass = _clamp(
                population.biomass + growth + seed_growth - mortality,
                0.0,
                region.plant_capacity,
            )

        # 2. Aggregate feeding: herbivores consume plants, predators consume herbivores.
        predation_events: dict[tuple[UUID, str], int] = {}
        for region_id in sorted(region_states):
            plants = [
                population
                for population in populations
                if population.region_id == region_id
                and population.species.kind is SpeciesKind.PLANT
                and not population.removed
            ]
            herbivores = [
                population
                for population in populations
                if population.region_id == region_id
                and population.species.kind is SpeciesKind.HERBIVORE
                and population.count > 0
                and not population.removed
            ]
            predators = [
                population
                for population in populations
                if population.region_id == region_id
                and population.species.kind is SpeciesKind.PREDATOR
                and population.count > 0
                and not population.removed
            ]
            for herbivore in herbivores:
                demand = herbivore.count * herbivore.species.consumption_rate
                consumed = _consume_plants(plants, demand)
                satisfaction = consumed / demand if demand > 0 else 0.0
                herbivore.energy = _clamp(
                    herbivore.energy
                    + satisfaction * herbivore.species.energy_gain
                    - herbivore.species.energy_cost,
                    0.0,
                    _MAX_ENERGY,
                )
            for predator in predators:
                prey = [population for population in herbivores if population.count > 0]
                demand = predator.count * predator.species.consumption_rate
                prey_deaths = _consume_prey(
                    prey,
                    demand,
                    _rng(scenario, next_cycle, f"predation:{predator.entity.entity_id}"),
                )
                consumed = sum(prey_deaths.values())
                satisfaction = consumed / demand if demand > 0 else 0.0
                predator.energy = _clamp(
                    predator.energy
                    + satisfaction * predator.species.energy_gain
                    - predator.species.energy_cost,
                    0.0,
                    _MAX_ENERGY,
                )
                for prey_id, count in prey_deaths.items():
                    predation_key = (prey_id, predator.species.species_id)
                    predation_events[predation_key] = predation_events.get(predation_key, 0) + count

        # 3. Individual feeding, with the same resource constraints.
        for individual in individuals:
            if individual.removed:
                continue
            species = individual.species
            individual.energy = _clamp(individual.energy - species.energy_cost, 0.0, _MAX_ENERGY)
            region_id = individual.region_id
            if species.kind is SpeciesKind.HERBIVORE:
                plants = [
                    population
                    for population in populations
                    if population.region_id == region_id
                    and population.species.kind is SpeciesKind.PLANT
                    and not population.removed
                ]
                demand = species.consumption_rate
                consumed = _consume_plants(plants, demand)
                satisfaction = consumed / demand if demand > 0 else 0.0
                individual.energy += satisfaction * species.energy_gain
            elif species.kind is SpeciesKind.PREDATOR:
                prey = [
                    population
                    for population in populations
                    if population.region_id == region_id
                    and population.species.kind is SpeciesKind.HERBIVORE
                    and population.count > 0
                    and not population.removed
                ]
                demand = species.consumption_rate
                individual_prey_deaths = _consume_prey(
                    prey,
                    demand,
                    _rng(
                        scenario, next_cycle, f"individual-predation:{individual.entity.entity_id}"
                    ),
                )
                consumed = sum(individual_prey_deaths.values())
                satisfaction = consumed / demand if demand > 0 else 0.0
                individual.energy += satisfaction * species.energy_gain
                for prey_id, count in individual_prey_deaths.items():
                    predation_key = (prey_id, species.species_id)
                    predation_events[predation_key] = predation_events.get(predation_key, 0) + count
            individual.energy = _clamp(individual.energy, 0.0, _MAX_ENERGY)

        population_by_id = {population.entity.entity_id: population for population in populations}
        for (prey_id, predator_species_id), count in sorted(
            predation_events.items(), key=lambda item: (str(item[0][0]), item[0][1])
        ):
            prey_population = population_by_id.get(prey_id)
            if prey_population is None:
                continue
            predation_total += count
            emit(
                "population.predation",
                entity_ids=(prey_id,),
                data={
                    "species_id": prey_population.species.species_id,
                    "region_id": prey_population.region_id,
                    "deaths": count,
                    "predator_species_id": predator_species_id,
                },
            )

        # 4. Aggregate mortality and reproduction, constrained by carrying capacity.
        for population in populations:
            if population.species.kind is SpeciesKind.PLANT or population.removed:
                continue
            if population.count <= 0:
                population.removed = True
                extinctions_total += 1
                emit(
                    "population.extinct",
                    entity_ids=(population.entity.entity_id,),
                    data={
                        "species_id": population.species.species_id,
                        "region_id": population.region_id,
                        "last_population": 0,
                    },
                )
                continue
            rng = _rng(scenario, next_cycle, f"population:{population.entity.entity_id}")
            threshold = population.species.starvation_threshold
            natural = population.count * population.species.mortality_rate
            starvation = (
                0.0
                if population.energy >= threshold or threshold <= 0
                else population.count * 0.5 * (1.0 - population.energy / threshold)
            )
            old_age = (
                population.count * 0.05
                if population.age > population.species.max_age * 0.8
                else 0.0
            )
            mortality_deaths = min(
                population.count,
                _stochastic_round(natural + starvation + old_age, rng),
            )
            births = 0
            if (
                population.count >= 2
                and population.energy > threshold
                and population.count < population.species.max_population
            ):
                condition = min(
                    1.0,
                    (population.energy - threshold) / max(1.0, _MAX_ENERGY - threshold),
                )
                capacity_factor = max(
                    0.0, 1.0 - population.count / population.species.max_population
                )
                births = min(
                    population.species.max_population - population.count,
                    _stochastic_round(
                        population.count
                        * population.species.reproduction_rate
                        * condition
                        * capacity_factor,
                        rng,
                    ),
                )
            new_count = max(0, population.count + births - mortality_deaths)
            population.age += 1.0
            population.energy = _clamp(population.energy, 0.0, _MAX_ENERGY)
            births_total += births
            deaths_total += mortality_deaths
            if births > 0:
                emit(
                    "population.births",
                    entity_ids=(population.entity.entity_id,),
                    data={
                        "species_id": population.species.species_id,
                        "region_id": population.region_id,
                        "births": births,
                        "population": new_count,
                    },
                )
            if mortality_deaths > 0:
                emit(
                    "population.deaths",
                    entity_ids=(population.entity.entity_id,),
                    data={
                        "species_id": population.species.species_id,
                        "region_id": population.region_id,
                        "deaths": mortality_deaths,
                        "natural": round(natural, 4),
                        "starvation": round(starvation, 4),
                        "old_age": round(old_age, 4),
                        "population": new_count,
                    },
                )
            if new_count <= 0:
                population.removed = True
                extinctions_total += 1
                emit(
                    "population.extinct",
                    entity_ids=(population.entity.entity_id,),
                    data={
                        "species_id": population.species.species_id,
                        "region_id": population.region_id,
                        "last_population": population.count,
                    },
                )
            else:
                population.count = new_count

        # 5. Individual aging and mortality.
        for individual in individuals:
            if individual.removed:
                continue
            individual.age += 1
            cause: str | None = None
            if individual.energy <= 0:
                cause = "starvation"
            elif individual.age > individual.species.max_age:
                cause = "age"
            if cause is not None:
                individual.removed = True
                deaths_total += 1
                emit(
                    "individual.died",
                    entity_ids=(individual.entity.entity_id,),
                    data={
                        "species_id": individual.species.species_id,
                        "region_id": individual.region_id,
                        "individual_id": str(individual.entity.entity_id),
                        "cause": cause,
                        "age": individual.age,
                    },
                )
            else:
                individual.health = _clamp(individual.energy, 0.0, _MAX_ENERGY)
                if individual.energy < individual.species.starvation_threshold:
                    individual.behavior = "foraging"
                elif individual.species.kind is SpeciesKind.PREDATOR:
                    individual.behavior = "hunting"
                else:
                    individual.behavior = "resting"

        # 6. Optional individualization of small populations.
        individual_counts: dict[tuple[str, str], int] = {}
        for individual in individuals:
            if individual.removed:
                continue
            individual_key = (individual.species.species_id, individual.region_id)
            individual_counts[individual_key] = individual_counts.get(individual_key, 0) + 1
        individual_sequence = 0
        entities = dict(state.entities)
        for population in populations:
            if population.species.kind is SpeciesKind.PLANT or population.removed:
                continue
            species = population.species
            if (
                species.individualize_below <= 0
                or species.max_individuals <= 0
                or population.count <= 0
                or population.count > species.individualize_below
            ):
                continue
            individual_key = (species.species_id, population.region_id)
            existing = individual_counts.get(individual_key, 0)
            convert = min(population.count, max(0, species.max_individuals - existing))
            if convert <= 0:
                continue
            region = region_states[population.region_id]
            new_ids: list[UUID] = []
            for _ in range(convert):
                entity_id = individual_entity_id(
                    world_id,
                    species.species_id,
                    population.region_id,
                    next_cycle,
                    individual_sequence,
                )
                individual_sequence += 1
                entity = Entity(
                    entity_id=entity_id,
                    world_id=world_id,
                    category=EntityCategory.ANIMAL,
                    kind="individual",
                    name=f"{species.name} #{individual_sequence}",
                    attributes={
                        "species_id": species.species_id,
                        "species_kind": species.kind.value,
                        "region_id": population.region_id,
                        "population_id": str(population.entity.entity_id),
                        "age": 0,
                        "health": population.energy,
                        "energy": population.energy,
                        "x": float(region.x + region.width / 2),
                        "y": float(region.y + region.height / 2),
                        "behavior": "resting",
                    },
                    created_at=logical_time,
                    updated_at=logical_time,
                )
                entities[entity_id] = entity
                individuals.append(
                    _IndividualState(
                        entity=entity,
                        species=species,
                        region_id=population.region_id,
                        energy=population.energy,
                        age=0,
                        health=population.energy,
                        behavior="resting",
                    )
                )
                new_ids.append(entity_id)
            population.count -= convert
            if population.count <= 0:
                population.removed = True
            individual_counts[individual_key] = existing + convert
            emit(
                "population.individualized",
                entity_ids=tuple(new_ids),
                data={
                    "species_id": species.species_id,
                    "region_id": population.region_id,
                    "count": convert,
                    "population_id": str(population.entity.entity_id),
                },
            )

        # 7. Materialize the resulting entities.
        for region in region_states.values():
            vegetation = sum(
                population.biomass
                for population in populations
                if population.region_id == region.region_id
                and population.species.kind is SpeciesKind.PLANT
                and not population.removed
            )
            wildlife = sum(
                population.count
                for population in populations
                if population.region_id == region.region_id
                and population.species.kind is not SpeciesKind.PLANT
                and not population.removed
            ) + sum(
                1
                for individual in individuals
                if individual.region_id == region.region_id and not individual.removed
            )
            attributes = dict(region.entity.attributes)
            attributes.update(
                {
                    "water": round(region.water, 6),
                    "vegetation": round(vegetation, 6),
                    "wildlife": wildlife,
                }
            )
            entities[region.entity.entity_id] = _updated_entity(
                region.entity, attributes, logical_time
            )
        for population in populations:
            if population.removed:
                entities.pop(population.entity.entity_id, None)
                continue
            attributes = dict(population.entity.attributes)
            attributes.update(
                {
                    "count": population.count,
                    "biomass": round(population.biomass, 6),
                    "energy": round(population.energy, 6),
                    "age": round(population.age, 6),
                }
            )
            entities[population.entity.entity_id] = _updated_entity(
                population.entity, attributes, logical_time
            )
        for individual in individuals:
            if individual.removed:
                entities.pop(individual.entity.entity_id, None)
                continue
            attributes = dict(individual.entity.attributes)
            attributes.update(
                {
                    "age": individual.age,
                    "health": round(individual.health, 6),
                    "energy": round(individual.energy, 6),
                    "behavior": individual.behavior,
                }
            )
            entities[individual.entity.entity_id] = _updated_entity(
                individual.entity, attributes, logical_time
            )

        # 8. Recompute global resources from the resulting regions and populations.
        total_vegetation = sum(
            population.biomass
            for population in populations
            if population.species.kind is SpeciesKind.PLANT and not population.removed
        )
        total_water = sum(region.water for region in region_states.values())
        total_wildlife = sum(
            population.count
            for population in populations
            if population.species.kind is not SpeciesKind.PLANT and not population.removed
        ) + sum(1 for individual in individuals if not individual.removed)
        resources = {
            "vegetation": ResourceState(
                resource_type="vegetation",
                quantity=Decimal(str(round(total_vegetation, 6))),
                unit="biomass",
            ),
            "water": ResourceState(
                resource_type="water",
                quantity=Decimal(str(round(total_water, 6))),
                unit="volume",
            ),
            "wildlife": ResourceState(
                resource_type="wildlife",
                quantity=Decimal(total_wildlife),
                unit="individuals",
            ),
        }

        # 9. Species statistics and the closing cycle event.
        resulting_state = WorldState(
            world_id=world_id,
            cycle=next_cycle,
            entities=entities,
            resources=resources,
            version=next_version,
        )
        statistics = compute_statistics(
            resulting_state,
            scenario,
            events=len(events) + 1,
            births=births_total,
            deaths=deaths_total,
            predation_deaths=predation_total,
            extinctions=extinctions_total,
        )
        emit(
            "cycle.completed",
            data=cast(dict[str, JsonValue], statistics.model_dump(mode="json")),
        )

        return EngineResult(
            state=resulting_state,
            events=tuple(events),
            statistics=statistics,
        )
