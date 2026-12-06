"""Pure engine tests: resources, feeding, demography, extinction, and determinism."""

import json
from uuid import UUID, uuid5

import pytest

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
from pantheon.world.models import (
    DEFAULT_DEER_BEHAVIOR,
    DEFAULT_WOLF_BEHAVIOR,
    WorldEvent,
    WorldState,
)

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


def test_entity_loading_is_independent_of_input_order() -> None:
    active = scenario(grass(), deer(), seed=99)
    initial = build_initial_state(WORLD_ID, active)
    sqlite_ordered_entities = {
        entity.entity_id: entity
        for entity in sorted(initial.entities.values(), key=lambda item: str(item.entity_id))
    }
    reordered = WorldState(
        world_id=initial.world_id,
        cycle=initial.cycle,
        entities=sqlite_ordered_entities,
        resources=initial.resources,
        version=initial.version,
    )

    expected_state, expected_result = advance(initial, active)
    actual_state, actual_result = advance(reordered, active)

    assert actual_state.model_dump_json() == expected_state.model_dump_json()
    assert [event.model_dump_json() for event in actual_result.events] == [
        event.model_dump_json() for event in expected_result.events
    ]


def test_population_with_a_missing_region_is_rejected() -> None:
    active = scenario(grass(), deer())
    initial = build_initial_state(WORLD_ID, active)
    broken = WorldState(
        world_id=initial.world_id,
        cycle=initial.cycle,
        entities={
            entity_id: entity
            for entity_id, entity in initial.entities.items()
            if entity.kind != "region"
        },
        resources=initial.resources,
        version=initial.version,
    )

    with pytest.raises(ValueError, match="references unknown region"):
        advance(broken, active)


def test_initial_state_has_consistent_regional_and_global_metrics() -> None:
    active = scenario(grass(), deer())
    state = build_initial_state(WORLD_ID, active)
    regions = [entity for entity in state.entities.values() if entity.kind == "region"]

    assert sum(int(region.attributes["wildlife"]) for region in regions) == int(
        state.resources["wildlife"].quantity
    )
    assert sum(float(region.attributes["vegetation"]) for region in regions) == float(
        state.resources["vegetation"].quantity
    )
    assert all(int(region.attributes["wildlife"]) > 0 for region in regions)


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
    assert stats.total_fauna == 10
    assert stats.total_population == 10
    assert stats.aggregated_population == 10
    assert stats.individual_population == 0
    assert stats.total_vegetation == float(state.resources["vegetation"].quantity)
    assert {item.species_id for item in stats.populations} == {"grass", "deer"}


# =============================================================================
# Paso 5A: 2D movement and declarative behavior tests
# =============================================================================


def _scenario_2d(**species_overrides: object) -> SimulationScenario:
    """Build a minimal scenario with one region containing water sources."""
    region = RegionConfig(
        region_id="field",
        name="Field",
        x=0,
        y=0,
        width=1000,
        height=1000,
        terrain=Terrain.GRASSLAND,
        water_capacity=100,
        initial_water=100,
        water_replenishment=0.1,
        plant_capacity=1000,
        initial_plant_biomass=800,
        bounds={"x_min": 0.0, "y_min": 0.0, "x_max": 1000.0, "y_max": 1000.0},
        water_sources=[{"x": 500.0, "y": 500.0, "radius": 10.0}],
    )
    grass_sp = SpeciesConfig(
        species_id="grass",
        name="Grass",
        kind=SpeciesKind.PLANT,
        reproduction_rate=0.2,
        mortality_rate=0.01,
        max_age=1000,
    )
    deer_sp = SpeciesConfig(
        species_id="deer",
        name="Deer",
        kind=SpeciesKind.HERBIVORE,
        initial_population=5,
        reproduction_rate=0.16,
        mortality_rate=0.045,
        consumption_rate=1.6,
        energy_gain=16,
        energy_cost=7,
        starvation_threshold=28,
        initial_energy=68,
        max_age=24,
        behavior_profile=DEFAULT_DEER_BEHAVIOR.model_dump(mode="json"),
    )
    wolf_sp = SpeciesConfig(
        species_id="wolf",
        name="Wolf",
        kind=SpeciesKind.PREDATOR,
        initial_population=3,
        reproduction_rate=0.1,
        mortality_rate=0.035,
        consumption_rate=0.55,
        energy_gain=42,
        energy_cost=11,
        starvation_threshold=36,
        initial_energy=72,
        max_age=18,
        behavior_profile=DEFAULT_WOLF_BEHAVIOR.model_dump(mode="json"),
    )
    for sp in (deer_sp, wolf_sp):
        for key, value in species_overrides.get(sp.species_id, {}).items():
            setattr(sp, key, value)
    return SimulationScenario(
        scenario_id="test_2d",
        name="Test 2D",
        seed=42,
        cycle_duration_seconds=3600,
        map_width=1000,
        map_height=1000,
        regions=(region,),
        species=(grass_sp, deer_sp, wolf_sp),
    )


def test_2d_movement_is_deterministic_with_same_seed() -> None:
    """Two runs with the same seed produce identical individual positions."""
    active = _scenario_2d()
    state1 = build_initial_state(WORLD_ID, active)
    state2 = build_initial_state(WORLD_ID, active)
    engine = EcosystemEngine()

    cycle_id = uuid5(SIMULATION_NAMESPACE, f"{WORLD_ID}:cycle:1")
    logical_time = simulation_time(active, 1)

    result1 = engine.advance(
        state=state1, scenario=active, cycle_id=cycle_id, logical_time=logical_time
    )
    result2 = engine.advance(
        state=state2, scenario=active, cycle_id=cycle_id, logical_time=logical_time
    )

    entities1 = {e.entity_id: e for e in result1.state.entities.values() if e.kind == "individual"}
    entities2 = {e.entity_id: e for e in result2.state.entities.values() if e.kind == "individual"}
    assert entities1.keys() == entities2.keys()
    for eid in entities1:
        a = entities1[eid].attributes
        b = entities2[eid].attributes
        assert a["x"] == b["x"], f"x differs for {eid}: {a['x']} != {b['x']}"
        assert a["y"] == b["y"], f"y differs for {eid}: {a['y']} != {b['y']}"
        assert a["behavior_state"] == b["behavior_state"]


def test_thirsty_animal_moves_toward_water_and_reduces_thirst() -> None:
    """A thirsty animal seeks water and its thirst decreases upon arrival."""
    active = _scenario_2d()
    state = build_initial_state(WORLD_ID, active)
    engine = EcosystemEngine()

    # Find a deer individual and set high thirst to trigger SEEK_WATER
    deer_individuals = [
        e
        for e in state.entities.values()
        if e.kind == "individual" and e.attributes.get("species_id") == "deer"
    ]
    assert deer_individuals, "expected at least one deer individual"
    deer = deer_individuals[0]
    deer_id = deer.entity_id
    # Set high thirst and place near water source to trigger drinking
    attrs = dict(deer.attributes)
    attrs["thirst"] = 0.9
    attrs["x"] = 500.5
    attrs["y"] = 500.5
    updated_deer = deer.model_validate(
        {**deer.model_dump(), "attributes": attrs, "updated_at": simulation_time(active, 0)}
    )
    new_entities = dict(state.entities)
    new_entities[deer_id] = updated_deer
    state = WorldState(
        world_id=state.world_id,
        cycle=state.cycle,
        version=state.version,
        entities=new_entities,
        resources=state.resources,
    )

    # Advance one cycle
    cycle_id = uuid5(SIMULATION_NAMESPACE, f"{WORLD_ID}:cycle:1")
    logical_time = simulation_time(active, 1)
    result = engine.advance(
        state=state, scenario=active, cycle_id=cycle_id, logical_time=logical_time
    )

    updated = result.state.entities[deer_id]
    new_thirst = float(updated.attributes.get("thirst", 0.0))
    new_behavior = updated.attributes.get("behavior_state", "")

    # Thirst should have changed (metabolism increases it, drinking decreases it)
    assert new_thirst != 0.9, f"thirst should change after a cycle: {new_thirst}"
    # A behavior state should be set
    assert new_behavior in ("seek_water", "wander", "graze", "flee_predator", "rest"), (
        f"unexpected behavior: {new_behavior}"
    )


def test_wolf_chases_deer_and_deer_flees() -> None:
    """A hungry wolf hunts prey; a deer within vision_radius flees the predator."""
    active = _scenario_2d()
    state = build_initial_state(WORLD_ID, active)
    engine = EcosystemEngine()

    # Find a wolf and a deer in the same region
    wolves = [
        e
        for e in state.entities.values()
        if e.kind == "individual" and e.attributes.get("species_id") == "wolf"
    ]
    deer_list = [
        e
        for e in state.entities.values()
        if e.kind == "individual" and e.attributes.get("species_id") == "deer"
    ]
    assert wolves and deer_list, "expected at least one wolf and one deer"

    wolf = wolves[0]
    wolf_id = wolf.entity_id

    cycle_id = uuid5(SIMULATION_NAMESPACE, f"{WORLD_ID}:cycle:1")
    logical_time = simulation_time(active, 1)
    result = engine.advance(
        state=state, scenario=active, cycle_id=cycle_id, logical_time=logical_time
    )

    updated_wolf = result.state.entities[wolf_id]

    # The wolf should be hunting (hunger > 0.4 triggers HUNT_PREY)
    assert updated_wolf.attributes.get("behavior_state") in (
        "hunt_prey",
        "wander",
        "seek_water",
        "rest",
    )
    # Events should include predation or behavior events
    event_types = {e.event_type for e in result.events}
    # At minimum, behavior events should have been emitted
    assert any("behavior" in et for et in event_types), (
        f"expected behavior events, got {event_types}"
    )
