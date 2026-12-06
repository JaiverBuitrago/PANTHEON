"""Pure deterministic ecosystem engine; it never touches persistence or Godot."""

import hashlib
import math
import random
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, cast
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
from pantheon.simulation.statistics import (
    compute_ecology_totals,
    compute_statistics,
    ecology_resources,
)
from pantheon.simulation.values import integer as _integer
from pantheon.simulation.values import number as _number
from pantheon.simulation.values import text as _text
from pantheon.world.actions import EntityCategory
from pantheon.world.models import (
    BehaviorAction,
    BehaviorMetric,
    BehaviorOperator,
    Entity,
    SpeciesBehaviorProfile,
    WorldEvent,
    WorldState,
)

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


def _distance(x1: float, y1: float, x2: float, y2: float) -> float:
    """Distancia euclidiana entre dos puntos en el plano 2D."""
    return math.hypot(x2 - x1, y2 - y1)


def _clamp01(value: float) -> float:
    """Clampa un valor al rango [0, 1]."""
    return max(0.0, min(1.0, value))


# =============================================================================
# Paso 5A: Intérprete declarativo de comportamiento
# =============================================================================


def _eval_condition(
    metric: BehaviorMetric,
    operator: BehaviorOperator,
    threshold: float,
    individual: _IndividualState,
    predators: list[_IndividualState],
    prey: list[_IndividualState],
    water_sources: list[dict[str, float]],
    individual_x: float,
    individual_y: float,
) -> bool:
    """Evalúa si se cumple la condición de una BehaviorRule."""
    # Obtener el valor de la métrica para este individuo
    if metric is BehaviorMetric.THIRST:
        value = _number(individual.entity.attributes.get("thirst", individual.health / _MAX_ENERGY))
    elif metric is BehaviorMetric.HUNGER:
        value = _number(individual.entity.attributes.get("hunger", 0.0))
    elif metric is BehaviorMetric.ENERGY:
        value = individual.energy / _MAX_ENERGY
    elif metric is BehaviorMetric.PREDATOR_DISTANCE:
        if not predators:
            return False  # No hay depredadores, distancia infinita
        min_dist = min(
            _distance(
                individual_x,
                individual_y,
                _number(p.entity.attributes.get("x"), 0),
                _number(p.entity.attributes.get("y"), 0),
            )
            for p in predators
        )
        value = min_dist
    elif metric is BehaviorMetric.PREY_DISTANCE:
        if not prey:
            return False  # No hay presa, distancia infinita
        min_dist = min(
            _distance(
                individual_x,
                individual_y,
                _number(p.entity.attributes.get("x"), 0),
                _number(p.entity.attributes.get("y"), 0),
            )
            for p in prey
        )
        value = min_dist
    if metric is BehaviorMetric.ALWAYS:
        return True
    if operator is BehaviorOperator.GT:
        return value > threshold
    if operator is BehaviorOperator.LT:
        return value < threshold
    if operator is BehaviorOperator.GTE:
        return value >= threshold
    if operator is BehaviorOperator.LTE:
        return value <= threshold
    return False  # type: ignore[unreachable]  # all operators covered above


def _select_behavior(
    individual: _IndividualState,
    species_profile: SpeciesBehaviorProfile | None,
    predators: list[_IndividualState],
    prey: list[_IndividualState],
    water_sources: list[dict[str, float]],
    individual_x: float,
    individual_y: float,
) -> BehaviorAction | None:
    """Selecciona el comportamiento evaluando reglas en orden de prioridad."""
    if species_profile is None:
        return None
    # Ordenar reglas por prioridad ascendente (menor número = mayor prioridad)
    sorted_rules = sorted(species_profile.rules, key=lambda r: r.priority)
    for rule in sorted_rules:
        if _eval_condition(
            rule.metric,
            rule.operator,
            rule.threshold,
            individual,
            predators,
            prey,
            water_sources,
            individual_x,
            individual_y,
        ):
            return rule.action
    return None


def _move_toward(
    x: float, y: float, target_x: float, target_y: float, speed: float
) -> tuple[float, float]:
    """Mueve un punto hacia otro a lo sumo `speed` unidades."""
    dist = _distance(x, y, target_x, target_y)
    if dist <= 0:
        return x, y
    ratio = min(1.0, speed / dist)
    return x + (target_x - x) * ratio, y + (target_y - y) * ratio


def _move_away(
    x: float, y: float, from_x: float, from_y: float, speed: float
) -> tuple[float, float]:
    """Se aleja de un punto a lo sumo `speed` unidades."""
    dist = _distance(x, y, from_x, from_y)
    if dist <= 0:
        return x, y
    ratio = min(1.0, speed / dist)
    return x - (from_x - x) * ratio, y - (from_y - y) * ratio


def _clamp_to_map(x: float, y: float, map_width: int, map_height: int) -> tuple[float, float]:
    """Clampa coordenadas dentro de los límites del mapa [0, 1000]."""
    return _clamp01(x / map_width) * map_width, _clamp01(y / map_height) * map_height


def _clean_attributes(attributes: Mapping[str, Any]) -> dict[str, Any]:
    """Redondea todos los valores float de los atributos a 6 decimales y ordena
    las claves recursivamente para garantizar que la serialización JSON sea
    determinista ante round-trips SQLite/JSON."""
    cleaned: dict[str, Any] = {}
    for key in sorted(attributes):
        value = attributes[key]
        if isinstance(value, float):
            cleaned[key] = float(f"{value:.6f}")
        elif isinstance(value, Mapping):
            cleaned[key] = _clean_attributes(dict(value))
        elif isinstance(value, (list, tuple)):
            cleaned[key] = [
                _clean_attributes(item) if isinstance(item, Mapping) else item for item in value
            ]
        else:
            cleaned[key] = value
    return cleaned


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

        # Regions must be complete before any entity that references them is loaded.
        for entity in state.entities.values():
            if entity.kind != "region":
                continue
            attributes = entity.attributes
            region_id = _text(attributes.get("region_id"))
            if not region_id:
                raise ValueError(f"region entity {entity.entity_id} is missing region_id")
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

        for entity in state.entities.values():
            attributes = entity.attributes
            if entity.kind == "population":
                species_id = _text(attributes.get("species_id"))
                species = species_by_id.get(species_id)
                if species is None:
                    raise ValueError(
                        f"population {entity.entity_id} references unknown species {species_id!r}"
                    )
                region_id = _text(attributes.get("region_id"))
                if region_id not in region_states:
                    raise ValueError(
                        f"population {entity.entity_id} references unknown region {region_id!r}"
                    )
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
                species_id = _text(attributes.get("species_id"))
                species = species_by_id.get(species_id)
                if species is None:
                    raise ValueError(
                        f"individual {entity.entity_id} references unknown species {species_id!r}"
                    )
                region_id = _text(attributes.get("region_id"))
                if region_id not in region_states:
                    raise ValueError(
                        f"individual {entity.entity_id} references unknown region {region_id!r}"
                    )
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

        predation_events: dict[tuple[UUID, str], int] = {}

        # =====================================================================
        # Paso 5A: Procesamiento de comportamiento individual (declarativo + 2D)
        # =====================================================================
        behavior_profiles: dict[str, SpeciesBehaviorProfile | None] = {}
        for species in scenario.species:
            if species.behavior_profile is not None:
                behavior_profiles[species.species_id] = SpeciesBehaviorProfile.model_validate(
                    species.behavior_profile
                )
            else:
                behavior_profiles[species.species_id] = None

        # RNG determinista por ciclo para movimientos aleatorios (wander)
        cycle_rng = _rng(scenario, next_cycle, "behavior")

        # Agrupar individuos por región para evaluar depredadores/presas cercanas
        individuals_by_region: dict[str, list[_IndividualState]] = {}
        for individual in individuals:
            individuals_by_region.setdefault(individual.region_id, []).append(individual)

        # Recopilar fuentes de agua por región
        water_sources_by_region: dict[str, list[dict[str, float]]] = {}
        for region in region_states.values():
            attrs = region.entity.attributes
            sources = attrs.get("water_sources")
            if isinstance(sources, list):
                water_sources_by_region[region.region_id] = cast(list[dict[str, float]], sources)
            else:
                water_sources_by_region[region.region_id] = []

        # Procesar cada individuo: necesidades, reglas de comportamiento, movimiento
        for individual in individuals:
            if individual.removed:
                continue
            attributes = dict(individual.entity.attributes)
            x = _number(
                attributes.get("x"),
                region_states[individual.region_id].x
                + region_states[individual.region_id].width / 2,
            )
            y = _number(
                attributes.get("y"),
                region_states[individual.region_id].y
                + region_states[individual.region_id].height / 2,
            )
            hunger = _number(attributes.get("hunger", 0.0))
            thirst = _number(attributes.get("thirst", 0.0))
            energy = individual.energy
            age = individual.age

            # --- 1. Actualizar necesidades fisiológicas ---
            species = individual.species
            profile = behavior_profiles.get(species.species_id)

            # El hambre y la sed aumentan con el metabolismo
            hunger = _clamp01(hunger + 0.02)
            thirst = _clamp01(thirst + 0.03)
            # La energía se gasta por movimiento y metabolismo base
            energy_cost = profile.energy_cost_move if profile else 0.5
            energy = _clamp01(energy - energy_cost * 0.1 - species.energy_cost / _MAX_ENERGY)
            age = int(age) + 1

            # --- 2. Evaluar reglas de comportamiento ---
            region_individuals = individuals_by_region.get(individual.region_id, [])
            predators = [
                ind
                for ind in region_individuals
                if ind.species.kind is SpeciesKind.PREDATOR
                and not ind.removed
                and ind.entity.entity_id != individual.entity.entity_id
            ]
            prey = [
                ind
                for ind in region_individuals
                if ind.species.kind is SpeciesKind.HERBIVORE
                and not ind.removed
                and ind.entity.entity_id != individual.entity.entity_id
            ]
            water_sources = water_sources_by_region.get(individual.region_id, [])

            action = _select_behavior(individual, profile, predators, prey, water_sources, x, y)

            # --- 3. Ejecutar la acción seleccionada ---
            new_x, new_y = x, y
            hunger_delta = 0.0
            thirst_delta = 0.0
            energy_delta = 0.0
            event_data: dict[str, JsonValue] = {}
            target_entity_id: UUID | None = None

            if action is BehaviorAction.SEEK_WATER:
                # Buscar la fuente de agua más cercana
                if water_sources:
                    nearest = min(
                        water_sources,
                        key=lambda ws: _distance(x, y, ws["x"], ws["y"]),
                    )
                    dist_to_water = _distance(x, y, nearest["x"], nearest["y"])
                    target_entity_id = None  # water source is not an entity
                    if dist_to_water <= 5.0:
                        # Llegó al agua: reducir thirst
                        thirst_delta = -0.4
                        event_data = {
                            "species_id": species.species_id,
                            "region_id": individual.region_id,
                            "water_source": {
                                "x": nearest["x"],
                                "y": nearest["y"],
                                "radius": nearest.get("radius", 0),
                            },
                        }
                    else:
                        # Mover hacia el agua
                        speed = profile.speed if profile else 10.0
                        new_x, new_y = _move_toward(x, y, nearest["x"], nearest["y"], speed)
                        event_data = {
                            "species_id": species.species_id,
                            "region_id": individual.region_id,
                            "target": {"x": nearest["x"], "y": nearest["y"]},
                        }

            elif action is BehaviorAction.GRAZE:
                # Consumir vegetación local y reducir hambre
                hunger_delta = -0.15
                energy_delta = 0.05
                event_data = {
                    "species_id": species.species_id,
                    "region_id": individual.region_id,
                }

            elif action is BehaviorAction.HUNT_PREY:
                if prey:
                    nearest_prey = min(
                        prey,
                        key=lambda p: _distance(
                            x,
                            y,
                            _number(p.entity.attributes.get("x"), 0),
                            _number(p.entity.attributes.get("y"), 0),
                        ),
                    )
                    prey_x = _number(nearest_prey.entity.attributes.get("x"), 0)
                    prey_y = _number(nearest_prey.entity.attributes.get("y"), 0)
                    dist_to_prey = _distance(x, y, prey_x, prey_y)
                    target_entity_id = nearest_prey.entity.entity_id
                    if dist_to_prey <= 5.0:
                        # Alcanzó la presa: reducir hambre, emitir depredación
                        hunger_delta = -0.3
                        energy_delta = 0.1
                        # Bonificación de caza en manada
                        pack_bonus = 1.0
                        if profile and profile.pack_hunting:
                            pack_mates = [
                                ind
                                for ind in region_individuals
                                if ind.species.species_id == species.species_id
                                and not ind.removed
                                and ind.entity.entity_id != individual.entity.entity_id
                            ]
                            if len(pack_mates) >= 1:
                                pack_bonus = 1.3
                        predation_events_key = (nearest_prey.entity.entity_id, species.species_id)
                        predation_events[predation_events_key] = int(
                            (predation_events.get(predation_events_key, 0) + 1) * pack_bonus
                        )
                        event_data = {
                            "species_id": species.species_id,
                            "region_id": individual.region_id,
                            "prey_species_id": nearest_prey.species.species_id,
                            "prey_entity_id": str(nearest_prey.entity.entity_id),
                        }
                    else:
                        # Mover hacia la presa
                        speed = profile.speed if profile else 10.0
                        new_x, new_y = _move_toward(x, y, prey_x, prey_y, speed)
                        event_data = {
                            "species_id": species.species_id,
                            "region_id": individual.region_id,
                            "target": {"x": prey_x, "y": prey_y},
                        }

            elif action is BehaviorAction.FLEE_PREDATOR:
                if predators:
                    nearest_predator = min(
                        predators,
                        key=lambda p: _distance(
                            x,
                            y,
                            _number(p.entity.attributes.get("x"), 0),
                            _number(p.entity.attributes.get("y"), 0),
                        ),
                    )
                    pred_x = _number(nearest_predator.entity.attributes.get("x"), 0)
                    pred_y = _number(nearest_predator.entity.attributes.get("y"), 0)
                    # Alejarse del depredador
                    speed = profile.speed if profile else 10.0
                    new_x, new_y = _move_away(x, y, pred_x, pred_y, speed)
                    # Sesgo hacia bioma forestal si el perfil lo indica
                    target_biome = None
                    for rule in profile.rules if profile else []:
                        if rule.action is BehaviorAction.FLEE_PREDATOR and rule.target_biome:
                            target_biome = rule.target_biome
                            break
                    if target_biome == "forest":
                        # Mover ligeramente hacia el centro del bosque (north_forest en este escenario)
                        new_x = _move_toward(new_x, new_y, 250.0, 250.0, speed * 0.3)[0]
                        new_y = _move_toward(new_x, new_y, 250.0, 250.0, speed * 0.3)[1]
                    event_data = {
                        "species_id": species.species_id,
                        "region_id": individual.region_id,
                        "predator_species_id": nearest_predator.species.species_id,
                    }

            elif action is BehaviorAction.REST:
                energy_delta = 0.15
                event_data = {
                    "species_id": species.species_id,
                    "region_id": individual.region_id,
                }

            elif action is BehaviorAction.WANDER:
                # Movimiento aleatorio determinista
                speed = profile.speed if profile else 10.0
                angle = cycle_rng.uniform(0, 2 * math.pi)
                new_x = x + math.cos(angle) * speed * 0.5
                new_y = y + math.sin(angle) * speed * 0.5
                event_data = {
                    "species_id": species.species_id,
                    "region_id": individual.region_id,
                }

            # --- 4. Aplicar cambios y limpiar al mapa ---
            new_x, new_y = _clamp_to_map(new_x, new_y, scenario.map_width, scenario.map_height)
            hunger = _clamp01(hunger + hunger_delta)
            thirst = _clamp01(thirst + thirst_delta)
            energy = _clamp01(energy + energy_delta)

            attributes["x"] = round(new_x, 2)
            attributes["y"] = round(new_y, 2)
            attributes["hunger"] = round(hunger, 4)
            attributes["thirst"] = round(thirst, 4)
            attributes["energy"] = round(energy, 6)
            attributes["age"] = round(age, 6)
            attributes["behavior_state"] = action.value if action else "resting"
            if target_entity_id is not None:
                attributes["target_entity_id"] = str(target_entity_id)
            else:
                attributes.pop("target_entity_id", None)

            individual.entity = Entity.model_validate(
                {
                    **individual.entity.model_dump(),
                    "attributes": attributes,
                    "updated_at": logical_time,
                }
            )
            individual.energy = energy
            individual.age = age
            individual.health = energy

            if event_data:
                emit(
                    "individual.behavior",
                    entity_ids=(individual.entity.entity_id,),
                    data=event_data,
                )

        # 2. Aggregate feeding: herbivores consume plants, predators consume herbivores.
        for region_id in sorted(region_states):
            plants = [
                population
                for population in populations
                if population.region_id == region_id
                and population.species.kind is SpeciesKind.PLANT
                and not population.removed
            ]
            herbivores: list[_PopulationState] = [
                population
                for population in populations
                if population.region_id == region_id
                and population.species.kind is SpeciesKind.HERBIVORE
                and population.count > 0
                and not population.removed
            ]
            agg_predators = cast(
                list[_PopulationState],
                [
                    population
                    for population in populations
                    if population.region_id == region_id
                    and population.species.kind is SpeciesKind.PREDATOR
                    and population.count > 0
                    and not population.removed
                ],
            )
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
            for predator in agg_predators:
                agg_prey = [population for population in herbivores if population.count > 0]
                demand = predator.count * predator.species.consumption_rate
                prey_deaths = _consume_prey(
                    agg_prey,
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
                agg_prey = cast(
                    list[_PopulationState],
                    [
                        population
                        for population in populations
                        if population.region_id == region_id
                        and population.species.kind is SpeciesKind.HERBIVORE
                        and population.count > 0
                        and not population.removed
                    ],
                )
                demand = species.consumption_rate
                individual_prey_deaths = _consume_prey(
                    agg_prey,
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

        # 7. Materialize populations and individuals before deriving any ecological totals.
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

        # Water is part of the same entity source of truth used by the shared aggregation.
        for region in region_states.values():
            attributes = dict(region.entity.attributes)
            attributes["water"] = round(region.water, 6)
            entities[region.entity.entity_id] = _updated_entity(
                region.entity, attributes, logical_time
            )

        totals = compute_ecology_totals(entities)
        for region in region_states.values():
            entity = entities[region.entity.entity_id]
            attributes = dict(entity.attributes)
            attributes.update(
                {
                    "vegetation": totals.vegetation_by_region.get(region.region_id, 0.0),
                    "wildlife": totals.wildlife_by_region.get(region.region_id, 0),
                }
            )
            entities[region.entity.entity_id] = _updated_entity(entity, attributes, logical_time)

        # 8. Canonical ordering and shared totals make memory and SQLite round-trips identical.
        ordered_entities: dict[UUID, Entity] = {}
        for entity_id in sorted(entities, key=str):
            entity = entities[entity_id]
            cleaned_attrs = _clean_attributes(entity.attributes)
            attributes = {key: cleaned_attrs[key] for key in sorted(cleaned_attrs)}
            ordered_entities[entity_id] = Entity.model_validate(
                {**entity.model_dump(), "attributes": attributes}
            )
        resources = ecology_resources(totals)

        # 9. Species statistics and the closing cycle event.
        resulting_state = WorldState(
            world_id=world_id,
            cycle=next_cycle,
            entities=ordered_entities,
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
