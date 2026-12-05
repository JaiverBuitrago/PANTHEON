"""Pure engine tests: resources, feeding, demography, extinction, and determinism."""

import json
from uuid import UUID, uuid5

from pantheon.simulation.engine import EcosystemEngine, EngineResult
from pantheon.simulation.models import (
    RegionConfig,
    SimulationScenario,
    SpeciesConfig,
    SpeciesKind,
    Terrain,
)
from pantheon.simulation.scenario import (
    SIMULATION_NAMESPACE,
    build_initial_state,
    simulation_time,
)
from pantheon.simulation.statistics import compute_statistics
from pantheon.world.models import WorldEvent, WorldState

WORLD_ID = UUID("00000000-0000-0000-0000-000000000001")


def field_region(**overrides: object) -> RegionConfig:
    values: dict[str, object] = {
        "region_id": "field",
        "name": "Field",
        "x": 0,
        "y": 0,
        "width": 10,
        "height": 10,
        "terrain": Terrain.GRASSLAND,
        "water_capacity": 100,
        "initial_water": 50,
        "water_replenishment": 0.1,
        "plant_capacity": 1000,
        "initial_plant_biomass": 800,
    }
    values.update(overrides)
    return RegionConfig.model_validate(values)


def grass(**overrides: object) -> SpeciesConfig:
    values: dict[str, object] = {
        "species_id": "grass",
        "name": "Grass",
        "kind": SpeciesKind.PLANT,
        "reproduction_rate": 0.2,
        "mortality_rate": 0.01,
        "max_age": 1000,
    }
    values.update(overrides)
    return SpeciesConfig.model_validate(values)


def deer(**overrides: object) -> SpeciesConfig:
    values: dict[str, object] = {
        "species_id": "deer",
        "name": "Deer",
        "kind": SpeciesKind.HERBIVORE,
        "initial_population": 10,
        "max_population": 20,
        "reproduction_rate": 0.5,
        "mortality_rate": 0.01,
        "consumption_rate": 0.5,
        "energy_gain": 10,
        "energy_cost": 2,
        "starvation_threshold": 20,
        "initial_energy": 80,
        "max_age": 50,
    }
    values.update(overrides)
    return SpeciesConfig.model_validate(values)


def scenario(*species: SpeciesConfig, seed: int = 7) -> SimulationScenario:
    return SimulationScenario(
        scenario_id="test_scenario",
        name="Test scenario",
        seed=seed,
        cycle_duration_seconds=3600,
        map_width=10,
        map_height=10,
        regions=(field_region(),),
        species=species,
    )


def advance(state: WorldState, active: SimulationScenario) -> tuple[WorldState, EngineResult]:
    cycle = state.cycle + 1
    cycle_id = uuid5(SIMULATION_NAMESPACE, f"{state.world_id}:cycle:{cycle}")
    result = EcosystemEngine().advance(
        state=state,
        scenario=active,
        cycle_id=cycle_id,
        logical_time=simulation_time(active, cycle),
    )
    return result.state, result


def run_cycles(state: WorldState, active: SimulationScenario, cycles: int) -> WorldState:
    for _ in range(cycles):
        state, _ = advance(state, active)
    return state


def run_cycles_with_events(
    state: WorldState, active: SimulationScenario, cycles: int
) -> tuple[WorldState, list[WorldEvent]]:
    events: list[WorldEvent] = []
    for _ in range(cycles):
        state, result = advance(state, active)
        events.extend(result.events)
    return state, events


def population_count(state: WorldState, species_id: str) -> int:
    return sum(
        int(entity.attributes.get("count", 0))
        for entity in state.entities.values()
        if entity.kind == "population" and entity.attributes.get("species_id") == species_id
    )


def test_cycle_advances_time_version_and_emits_audit_events() -> None:
    active = scenario(grass())
    state = build_initial_state(WORLD_ID, active)

    next_state, result = advance(state, active)

    assert next_state.cycle == 1
    assert next_state.version == 1
    assert result.statistics.cycle == 1
    assert result.statistics.version == 1
    assert result.statistics.events == len(result.events)
    assert result.events[-1].event_type == "cycle.completed"
    assert all(event.cycle_id == result.events[-1].cycle_id for event in result.events)


def test_plants_regenerate_and_water_replenishes_without_consumers() -> None:
    active = scenario(grass())
    state = build_initial_state(WORLD_ID, active)
    initial_vegetation = float(state.resources["vegetation"].quantity)
    initial_water = float(state.resources["water"].quantity)

    next_state, _ = advance(state, active)

    assert float(next_state.resources["vegetation"].quantity) > initial_vegetation
    assert float(next_state.resources["water"].quantity) > initial_water


def test_herbivores_consume_vegetation_and_gain_energy() -> None:
    plant_only = scenario(grass())
    with_deer = scenario(grass(), deer())
    plant_state = build_initial_state(WORLD_ID, plant_only)
    deer_state = build_initial_state(WORLD_ID, with_deer)

    plant_next, _ = advance(plant_state, plant_only)
    deer_next, result = advance(deer_state, with_deer)

    assert float(deer_next.resources["vegetation"].quantity) < float(
        plant_next.resources["vegetation"].quantity
    )
    deer_population = next(
        entity
        for entity in deer_next.entities.values()
        if entity.kind == "population" and entity.attributes.get("species_id") == "deer"
    )
    assert float(deer_population.attributes["energy"]) > 80
    assert result.statistics.births + result.statistics.deaths >= 0


def test_reproduction_is_bounded_by_carrying_capacity() -> None:
    active = scenario(grass(), deer(initial_population=10, max_population=20))
    state = build_initial_state(WORLD_ID, active)

    final_state = run_cycles(state, active, 30)
    final_count = population_count(final_state, "deer")

    assert 10 < final_count <= 20
    assert final_count <= 20


def test_starvation_leads_to_extinction_without_food() -> None:
    active = scenario(
        deer(
            initial_population=10,
            max_population=20,
            consumption_rate=1,
            energy_gain=10,
            energy_cost=10,
            starvation_threshold=20,
            initial_energy=30,
            mortality_rate=0,
        )
    )
    active = active.model_copy(
        update={"regions": (field_region(plant_capacity=0, initial_plant_biomass=0),)}
    )
    state = build_initial_state(WORLD_ID, active)

    final_state, events = run_cycles_with_events(state, active, 40)

    assert population_count(final_state, "deer") == 0
    assert any(event.event_type == "population.extinct" for event in events)


def test_individualization_preserves_population_relation() -> None:
    active = scenario(
        grass(),
        deer(
            initial_population=5,
            max_population=50,
            individualize_below=10,
            max_individuals=10,
        ),
    )
    state = build_initial_state(WORLD_ID, active)

    next_state, result = advance(state, active)

    individuals = [entity for entity in next_state.entities.values() if entity.kind == "individual"]
    assert individuals
    assert any(event.event_type == "population.individualized" for event in result.events)
    assert all(entity.attributes.get("population_id") for entity in individuals)
    assert all(entity.attributes.get("species_id") == "deer" for entity in individuals)


def test_same_seed_and_sequence_are_deterministic() -> None:
    active = scenario(grass(), deer(), seed=99)
    first = build_initial_state(WORLD_ID, active)
    second = build_initial_state(WORLD_ID, active)

    first_final = run_cycles(first, active, 12)
    second_final = run_cycles(second, active, 12)

    first_json = json.dumps(first_final.model_dump(mode="json"), sort_keys=True)
    second_json = json.dumps(second_final.model_dump(mode="json"), sort_keys=True)
    assert first_json == second_json


def test_statistics_are_derived_from_the_current_state() -> None:
    active = scenario(grass(), deer())
    state = build_initial_state(WORLD_ID, active)

    stats = compute_statistics(state, active)

    assert stats.cycle == 0
    assert stats.version == 0
    assert stats.region_count == 1
    assert stats.total_vegetation > 0
    assert stats.total_water > 0
    assert stats.species_count == 2
    assert {item.species_id for item in stats.populations} == {"grass", "deer"}
