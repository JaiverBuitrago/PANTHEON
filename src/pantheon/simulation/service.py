"""Application service turning pure cycles into auditable world transitions."""

from collections.abc import Mapping
from typing import Any, cast
from uuid import UUID, uuid4, uuid5

from pantheon.simulation.engine import EcosystemEngine
from pantheon.simulation.errors import ScenarioNotFoundError
from pantheon.simulation.models import CycleStatistics, SimulationScenario
from pantheon.simulation.scenario import (
    SIMULATION_NAMESPACE,
    build_initial_state,
    default_scenario,
    scenario_world_id,
    simulation_time,
)
from pantheon.simulation.statistics import compute_statistics
from pantheon.world.errors import StaleWorldStateError, WorldDomainError, WorldNotFoundError
from pantheon.world.immutable import thaw_value
from pantheon.world.models import (
    CycleRecord,
    World,
    WorldConfiguration,
    WorldEvent,
    WorldState,
    utc_now,
)
from pantheon.world.repository import WorldRepository


class SimulationService:
    """Coordinate deterministic cycles without bypassing the Phase 1 domain port."""

    def __init__(
        self,
        repository: WorldRepository,
        engine: EcosystemEngine | None = None,
    ) -> None:
        self._repository = repository
        self._engine = engine or EcosystemEngine()

    def create_world(
        self,
        *,
        name: str,
        scenario: SimulationScenario | None = None,
        description: str | None = None,
        world_id: UUID | None = None,
        random_id: bool = False,
    ) -> World:
        """Create a world with a reproducible identity unless randomness is explicitly requested."""
        if world_id is not None and random_id:
            raise ValueError("world_id and random_id are mutually exclusive")
        active_scenario = scenario or default_scenario()
        if world_id is not None:
            selected_world_id = world_id
        elif random_id:
            selected_world_id = uuid4()
        else:
            selected_world_id = scenario_world_id(active_scenario)
        world = World(
            world_id=selected_world_id,
            name=name,
            description=description,
            created_at=utc_now(),
            configuration=WorldConfiguration(
                time_unit="cycle",
                settings={"simulation": active_scenario.model_dump(mode="json")},
            ),
        )
        state = build_initial_state(selected_world_id, active_scenario)
        with self._repository.transaction():
            if self._repository.get_world(selected_world_id) is not None:
                raise WorldDomainError(f"world {selected_world_id} already exists")
            self._repository.create_world(world, state)
        return world

    def load_scenario(self, world_id: UUID) -> SimulationScenario:
        """Return the typed scenario stored with the world."""
        return self._scenario_from_world(self._require_world(world_id))

    def advance_cycle(self, world_id: UUID) -> CycleRecord:
        """Compute and atomically persist exactly one natural-time transition."""
        with self._repository.transaction():
            world = self._require_world(world_id)
            scenario = self._scenario_from_world(world)
            previous_state = self._repository.get_world_state(world_id)
            if previous_state is None:
                raise WorldDomainError("world state is missing")
            if previous_state.version != world.state_version:
                raise StaleWorldStateError("world metadata and state versions are inconsistent")
            next_cycle = previous_state.cycle + 1
            cycle_id = uuid5(SIMULATION_NAMESPACE, f"{world_id}:cycle:{next_cycle}")
            logical_time = simulation_time(scenario, next_cycle)
            result = self._engine.advance(
                state=previous_state,
                scenario=scenario,
                cycle_id=cycle_id,
                logical_time=logical_time,
            )
            cycle = CycleRecord(
                cycle_id=cycle_id,
                world_id=world_id,
                engine=self._engine.engine_id,
                seed=scenario.seed,
                previous_state=previous_state,
                resulting_state=result.state,
                events=result.events,
                executed_at=logical_time,
            )
            updated_world = world.model_copy(update={"state_version": result.state.version})
            self._repository.save_cycle(updated_world, result.state, cycle)
            return cycle

    def simulate(self, world_id: UUID, cycles: int) -> tuple[CycleRecord, ...]:
        """Advance a world by several independently atomic cycles."""
        if cycles < 0:
            raise ValueError("cycles cannot be negative")
        return tuple(self.advance_cycle(world_id) for _ in range(cycles))

    def statistics(self, world_id: UUID) -> CycleStatistics:
        """Return measurements for the current state from one read snapshot."""
        with self._repository.read_transaction():
            world = self._require_world(world_id)
            state = self._repository.get_world_state(world_id)
            if state is None:
                raise WorldDomainError("world state is missing")
            scenario = self._scenario_from_world(world)
            last_cycle = self._repository.get_cycle(world_id, state.cycle)
            return self._statistics_for_state(state, scenario, last_cycle)

    def snapshot(self, world_id: UUID) -> dict[str, Any]:
        """Return the JSON-compatible payload consumed by the Godot visualizer."""
        with self._repository.read_transaction():
            world = self._require_world(world_id)
            state = self._repository.get_world_state(world_id)
            if state is None:
                raise WorldDomainError("world state is missing")
            scenario = self._scenario_from_world(world)
            last_cycle = self._repository.get_cycle(world_id, state.cycle)
            events: tuple[WorldEvent, ...] = last_cycle.events if last_cycle else ()
            statistics = self._statistics_for_state(state, scenario, last_cycle)
            entities = state.entities.values()
            regions = [
                entity.model_dump(mode="json") for entity in entities if entity.kind == "region"
            ]
            populations = [
                entity.model_dump(mode="json") for entity in entities if entity.kind == "population"
            ]
            individuals = [
                entity.model_dump(mode="json") for entity in entities if entity.kind == "individual"
            ]
            settlements = [
                entity.model_dump(mode="json") for entity in entities if entity.kind == "settlement"
            ]
            return {
                "world": world.model_dump(mode="json"),
                "scenario": scenario.model_dump(mode="json"),
                "state": {
                    "cycle": state.cycle,
                    "version": state.version,
                    "resources": {
                        resource_type: {
                            "quantity": float(resource.quantity),
                            "unit": resource.unit,
                            "attributes": dict(resource.attributes),
                        }
                        for resource_type, resource in state.resources.items()
                    },
                },
                "statistics": statistics.model_dump(mode="json"),
                "regions": sorted(
                    regions, key=lambda item: str(item["attributes"].get("region_id"))
                ),
                "populations": sorted(
                    populations,
                    key=lambda item: (
                        str(item["attributes"].get("species_id")),
                        str(item["attributes"].get("region_id")),
                    ),
                ),
                "individuals": sorted(individuals, key=lambda item: str(item["entity_id"])),
                "settlements": sorted(settlements, key=lambda item: str(item["entity_id"])),
                "events": [event.model_dump(mode="json") for event in events],
                "last_cycle": last_cycle.model_dump(mode="json") if last_cycle else None,
            }

    def _statistics_for_state(
        self,
        state: WorldState,
        scenario: SimulationScenario,
        last_cycle: CycleRecord | None,
    ) -> CycleStatistics:
        if last_cycle is not None:
            completed = next(
                (event for event in last_cycle.events if event.event_type == "cycle.completed"),
                None,
            )
            if completed is not None:
                recorded = CycleStatistics.model_validate(thaw_value(completed.data))
                return compute_statistics(
                    state,
                    scenario,
                    events=recorded.events,
                    births=recorded.births,
                    deaths=recorded.deaths,
                    predation_deaths=recorded.predation_deaths,
                    extinctions=recorded.extinctions,
                )
        return compute_statistics(state, scenario)

    def _scenario_from_world(self, world: World) -> SimulationScenario:
        raw = world.configuration.settings.get("simulation")
        if not isinstance(raw, Mapping):
            raise ScenarioNotFoundError(
                f"world {world.world_id} has no simulation scenario configuration"
            )
        return SimulationScenario.model_validate(thaw_value(cast(Mapping[str, Any], raw)))

    def _require_world(self, world_id: UUID) -> World:
        world = self._repository.get_world(world_id)
        if world is None:
            raise WorldNotFoundError(f"world {world_id} does not exist")
        return world
