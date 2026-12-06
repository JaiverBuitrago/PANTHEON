"""Default experimental ecosystem and deterministic initial-state construction."""

import random
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import NAMESPACE_OID, NAMESPACE_URL, UUID, uuid5

from pantheon.simulation.models import (
    RegionConfig,
    SettlementConfig,
    SimulationScenario,
    SpeciesConfig,
    SpeciesKind,
    Terrain,
)
from pantheon.simulation.statistics import compute_ecology_totals, ecology_resources
from pantheon.world.actions import EntityCategory
from pantheon.world.models import (
    DEFAULT_DEER_BEHAVIOR,
    DEFAULT_GRASS_BEHAVIOR,
    DEFAULT_WOLF_BEHAVIOR,
    Entity,
    WorldState,
)

SIMULATION_NAMESPACE = uuid5(NAMESPACE_URL, "https://pantheon.local/simulation")
SIMULATION_EPOCH = datetime(2000, 1, 1, tzinfo=UTC)


def simulation_time(scenario: SimulationScenario, cycle: int) -> datetime:
    """Return a deterministic logical timestamp, independent from the wall clock."""
    return SIMULATION_EPOCH + timedelta(seconds=scenario.cycle_duration_seconds * cycle)


def scenario_world_id(scenario: SimulationScenario) -> UUID:
    """Return the stable public identity shared by independent runs of one scenario and seed."""
    return uuid5(NAMESPACE_OID, f"{scenario.scenario_id}:{scenario.seed}")


def region_entity_id(world_id: UUID, region_id: str) -> UUID:
    return uuid5(SIMULATION_NAMESPACE, f"{world_id}:region:{region_id}")


def population_entity_id(world_id: UUID, species_id: str, region_id: str) -> UUID:
    return uuid5(SIMULATION_NAMESPACE, f"{world_id}:population:{species_id}:{region_id}")


def individual_entity_id(
    world_id: UUID, species_id: str, region_id: str, cycle: int, index: int
) -> UUID:
    return uuid5(
        SIMULATION_NAMESPACE,
        f"{world_id}:individual:{species_id}:{region_id}:{cycle}:{index}",
    )


def settlement_entity_id(world_id: UUID, settlement_id: str) -> UUID:
    return uuid5(SIMULATION_NAMESPACE, f"{world_id}:settlement:{settlement_id}")


def default_scenario(seed: int = 2026) -> SimulationScenario:
    """Return a small, explicit ecosystem with forests, grassland, water, and a settlement."""
    return SimulationScenario(
        scenario_id="green_valley",
        name="Green Valley",
        seed=seed,
        cycle_duration_seconds=3600,
        map_width=1000,
        map_height=1000,
        regions=(
            RegionConfig(
                region_id="north_forest",
                name="North Forest",
                x=0,
                y=0,
                width=500,
                height=500,
                terrain=Terrain.FOREST,
                water_capacity=100,
                initial_water=82,
                water_replenishment=0.08,
                plant_capacity=1200,
                initial_plant_biomass=920,
                bounds={"x_min": 0.0, "y_min": 0.0, "x_max": 500.0, "y_max": 500.0},
                water_sources=[
                    {"x": 250.0, "y": 100.0, "radius": 40.0},
                    {"x": 100.0, "y": 400.0, "radius": 30.0},
                ],
            ),
            RegionConfig(
                region_id="south_grassland",
                name="South Grassland",
                x=500,
                y=0,
                width=500,
                height=500,
                terrain=Terrain.GRASSLAND,
                water_capacity=80,
                initial_water=54,
                water_replenishment=0.06,
                plant_capacity=900,
                initial_plant_biomass=610,
                bounds={"x_min": 500.0, "y_min": 0.0, "x_max": 1000.0, "y_max": 500.0},
                water_sources=[
                    {"x": 750.0, "y": 150.0, "radius": 35.0},
                ],
            ),
            RegionConfig(
                region_id="lake",
                name="Mirror Lake",
                x=0,
                y=500,
                width=500,
                height=500,
                terrain=Terrain.WATER,
                water_capacity=100,
                initial_water=100,
                water_replenishment=0.2,
                plant_capacity=0,
                initial_plant_biomass=0,
                bounds={"x_min": 0.0, "y_min": 500.0, "x_max": 500.0, "y_max": 1000.0},
                water_sources=[
                    {"x": 250.0, "y": 750.0, "radius": 200.0},
                ],
            ),
            RegionConfig(
                region_id="east_plains",
                name="East Plains",
                x=500,
                y=500,
                width=500,
                height=500,
                terrain=Terrain.OPEN,
                water_capacity=70,
                initial_water=38,
                water_replenishment=0.05,
                plant_capacity=720,
                initial_plant_biomass=410,
                bounds={"x_min": 500.0, "y_min": 500.0, "x_max": 1000.0, "y_max": 1000.0},
                water_sources=[
                    {"x": 900.0, "y": 600.0, "radius": 45.0},
                ],
            ),
        ),
        species=(
            SpeciesConfig(
                species_id="grass",
                name="Grass",
                kind=SpeciesKind.PLANT,
                color="#4f9d45",
                reproduction_rate=0.22,
                mortality_rate=0.015,
                max_age=1000,
                behavior_profile=DEFAULT_GRASS_BEHAVIOR.model_dump(mode="json"),
            ),
            SpeciesConfig(
                species_id="deer",
                name="Deer",
                kind=SpeciesKind.HERBIVORE,
                color="#b07a4f",
                initial_population=120,
                max_population=140,
                reproduction_rate=0.16,
                mortality_rate=0.045,
                consumption_rate=1.6,
                energy_gain=16,
                energy_cost=7,
                starvation_threshold=28,
                initial_energy=68,
                max_age=24,
                individualize_below=10,
                max_individuals=18,
                behavior_profile=DEFAULT_DEER_BEHAVIOR.model_dump(mode="json"),
            ),
            SpeciesConfig(
                species_id="wolf",
                name="Wolf",
                kind=SpeciesKind.PREDATOR,
                color="#8c2f39",
                initial_population=18,
                max_population=36,
                reproduction_rate=0.1,
                mortality_rate=0.035,
                consumption_rate=0.55,
                energy_gain=42,
                energy_cost=11,
                starvation_threshold=36,
                initial_energy=72,
                max_age=18,
                individualize_below=3,
                max_individuals=8,
                behavior_profile=DEFAULT_WOLF_BEHAVIOR.model_dump(mode="json"),
            ),
        ),
        settlement=SettlementConfig(
            settlement_id="haven",
            name="Haven",
            region_id="south_grassland",
            population=40,
            x=22,
            y=4,
        ),
    )


def _land_regions(scenario: SimulationScenario) -> tuple[RegionConfig, ...]:
    return tuple(region for region in scenario.regions if region.terrain is not Terrain.WATER)


def _region_entity(world_id: UUID, region: RegionConfig, timestamp: datetime) -> Entity:
    attributes = {
        "region_id": region.region_id,
        "x": float(region.x),
        "y": float(region.y),
        "width": float(region.width),
        "height": float(region.height),
        "terrain": region.terrain.value,
        "water": float(region.initial_water),
        "water_capacity": float(region.water_capacity),
        "water_replenishment": float(region.water_replenishment),
        "plant_capacity": float(region.plant_capacity),
        "vegetation": float(region.initial_plant_biomass),
        "wildlife": 0,
    }
    if region.bounds is not None:
        attributes["bounds"] = region.bounds
    if region.water_sources is not None:
        attributes["water_sources"] = region.water_sources
    return Entity(
        entity_id=region_entity_id(world_id, region.region_id),
        world_id=world_id,
        category=EntityCategory.ENVIRONMENT,
        kind="region",
        name=region.name,
        attributes=attributes,
        created_at=timestamp,
        updated_at=timestamp,
    )


def _plant_population_entity(
    world_id: UUID, scenario: SimulationScenario, region: RegionConfig, timestamp: datetime
) -> Entity | None:
    plant = next(
        (species for species in scenario.species if species.kind is SpeciesKind.PLANT), None
    )
    if plant is None or region.plant_capacity <= 0:
        return None
    return Entity(
        entity_id=population_entity_id(world_id, plant.species_id, region.region_id),
        world_id=world_id,
        category=EntityCategory.PLANT,
        kind="population",
        name=f"{plant.name} @ {region.name}",
        attributes={
            "species_id": plant.species_id,
            "species_kind": plant.kind.value,
            "region_id": region.region_id,
            "count": 0,
            "biomass": float(region.initial_plant_biomass),
            "energy": 0.0,
            "age": 0.0,
        },
        created_at=timestamp,
        updated_at=timestamp,
    )


def _animal_population_entities(
    world_id: UUID, scenario: SimulationScenario, species: SpeciesConfig, timestamp: datetime
) -> tuple[Entity, ...]:
    regions = _land_regions(scenario)
    if not regions or species.initial_population <= 0:
        return ()
    base, remainder = divmod(species.initial_population, len(regions))
    entities: list[Entity] = []
    for index, region in enumerate(regions):
        count = base + (1 if index < remainder else 0)
        if count <= 0:
            continue
        entities.append(
            Entity(
                entity_id=population_entity_id(world_id, species.species_id, region.region_id),
                world_id=world_id,
                category=EntityCategory.ANIMAL,
                kind="population",
                name=f"{species.name} @ {region.name}",
                attributes={
                    "species_id": species.species_id,
                    "species_kind": species.kind.value,
                    "region_id": region.region_id,
                    "count": count,
                    "biomass": 0.0,
                    "energy": float(species.initial_energy),
                    "age": 0.0,
                },
                created_at=timestamp,
                updated_at=timestamp,
            )
        )
    return tuple(entities)


def _individual_entities(
    world_id: UUID,
    scenario: SimulationScenario,
    species: SpeciesConfig,
    timestamp: datetime,
    rng: random.Random,
) -> tuple[Entity, ...]:
    """Crea entidades individuales para cada animal de la especie.

    Solo crea individuos cuando la especie tiene un behavior_profile
    (Paso 5A) o cuando initial_individuals > 0 (compatibilidad legacy).
    """
    regions = _land_regions(scenario)
    has_behavior = species.behavior_profile is not None
    count_source = species.initial_population if has_behavior else species.initial_individuals
    if not regions or count_source <= 0:
        return ()
    from pantheon.world.models import SpeciesBehaviorProfile

    behavior_profile = None
    if species.behavior_profile is not None:
        behavior_profile = SpeciesBehaviorProfile.model_validate(species.behavior_profile)
    entities: list[Entity] = []
    index = 0
    for region in regions:
        region_attrs = _get_region_attributes(region)
        region_bounds = region_attrs.get("bounds")
        # Distribuir la población entre regiones
        count = max(1, count_source // len(regions))
        if count_source % len(regions) > regions.index(region):
            count += 1
        population_id = population_entity_id(world_id, species.species_id, region.region_id)
        for _ in range(count):
            entity_id = individual_entity_id(
                world_id, species.species_id, region.region_id, 0, index
            )
            # Posición determinista dentro de los bounds de la región
            if region_bounds:
                x = rng.uniform(region_bounds["x_min"], region_bounds["x_max"])
                y = rng.uniform(region_bounds["y_min"], region_bounds["y_max"])
            else:
                x = float(region.x + region.width / 2)
                y = float(region.y + region.height / 2)
            # Necesidades fisiológicas iniciales
            initial_hunger = rng.uniform(0.1, 0.4)
            initial_thirst = rng.uniform(0.1, 0.4)
            initial_energy = float(species.initial_energy)
            # Estado de comportamiento inicial desde el perfil
            initial_behavior = "resting"
            if behavior_profile is not None:
                # La primera regla con métrica ALWAYS define el comportamiento por defecto
                for rule in behavior_profile.rules:
                    if rule.metric.value == "always":
                        initial_behavior = rule.action.value
                        break
            entities.append(
                Entity(
                    entity_id=entity_id,
                    world_id=world_id,
                    category=EntityCategory.ANIMAL,
                    kind="individual",
                    name=f"{species.name} #{index + 1}",
                    attributes={
                        "species_id": species.species_id,
                        "species_kind": species.kind.value,
                        "region_id": region.region_id,
                        "population_id": str(population_id),
                        "age": 0,
                        "health": initial_energy,
                        "energy": initial_energy,
                        "hunger": round(initial_hunger, 4),
                        "thirst": round(initial_thirst, 4),
                        "behavior_state": initial_behavior,
                        "target_entity_id": None,
                        "x": round(x, 2),
                        "y": round(y, 2),
                    },
                    created_at=timestamp,
                    updated_at=timestamp,
                )
            )
            index += 1
    return tuple(entities)


def _get_region_attributes(region: RegionConfig) -> dict[str, Any]:
    """Devuelve los atributos geométricos de una región como diccionario."""
    attrs: dict[str, Any] = {
        "x": float(region.x),
        "y": float(region.y),
        "width": float(region.width),
        "height": float(region.height),
    }
    if region.bounds is not None:
        attrs["bounds"] = region.bounds
    if region.water_sources is not None:
        attrs["water_sources"] = region.water_sources
    return attrs


def _settlement_entity(
    world_id: UUID, scenario: SimulationScenario, timestamp: datetime
) -> Entity | None:
    settlement = scenario.settlement
    if settlement is None:
        return None
    return Entity(
        entity_id=settlement_entity_id(world_id, settlement.settlement_id),
        world_id=world_id,
        category=EntityCategory.SETTLEMENT,
        kind="settlement",
        name=settlement.name,
        attributes={
            "settlement_id": settlement.settlement_id,
            "region_id": settlement.region_id,
            "population": settlement.population,
            "x": float(settlement.x),
            "y": float(settlement.y),
            "level": 1,
        },
        created_at=timestamp,
        updated_at=timestamp,
    )


def build_initial_state(world_id: UUID, scenario: SimulationScenario) -> WorldState:
    """Build the deterministic version-zero state for a scenario."""
    timestamp = simulation_time(scenario, 0)
    entities: dict[UUID, Entity] = {}
    # RNG determinista derivada de la seed del mundo para posicionamiento 2D
    rng = random.Random(scenario.seed)
    for region in scenario.regions:
        entity = _region_entity(world_id, region, timestamp)
        entities[entity.entity_id] = entity
        plant = _plant_population_entity(world_id, scenario, region, timestamp)
        if plant is not None:
            entities[plant.entity_id] = plant
    for species in scenario.species:
        if species.kind is SpeciesKind.PLANT:
            continue
        for entity in _animal_population_entities(world_id, scenario, species, timestamp):
            entities[entity.entity_id] = entity
        for entity in _individual_entities(world_id, scenario, species, timestamp, rng):
            entities[entity.entity_id] = entity
    settlement = _settlement_entity(world_id, scenario, timestamp)
    if settlement is not None:
        entities[settlement.entity_id] = settlement

    totals = compute_ecology_totals(entities)
    for region in scenario.regions:
        entity_id = region_entity_id(world_id, region.region_id)
        entity = entities[entity_id]
        attributes = dict(entity.attributes)
        attributes.update(
            {
                "vegetation": totals.vegetation_by_region.get(region.region_id, 0.0),
                "wildlife": totals.wildlife_by_region.get(region.region_id, 0),
            }
        )
        entities[entity_id] = Entity.model_validate(
            {**entity.model_dump(), "attributes": attributes}
        )

    ordered_entities: dict[UUID, Entity] = {}
    for entity_id in sorted(entities, key=str):
        entity = entities[entity_id]
        attributes = {key: entity.attributes[key] for key in sorted(entity.attributes)}
        ordered_entities[entity_id] = Entity.model_validate(
            {**entity.model_dump(), "attributes": attributes}
        )
    return WorldState(
        world_id=world_id,
        cycle=0,
        entities=ordered_entities,
        resources=ecology_resources(totals),
        version=0,
    )
