"""Persistence, atomicity, history, snapshot, and bridge tests for Phase 2."""

import json
from collections.abc import Iterator
from pathlib import Path

import pytest

from pantheon.memory import SQLiteWorldRepository
from pantheon.simulation import SimulationService, default_scenario
from pantheon.simulation.cli import main as cli_main
from pantheon.world import WorldService
from pantheon.world.errors import StaleWorldStateError


@pytest.fixture
def repository(tmp_path: Path) -> Iterator[SQLiteWorldRepository]:
    with SQLiteWorldRepository(tmp_path / "simulation.db") as instance:
        yield instance


@pytest.fixture
def service(repository: SQLiteWorldRepository) -> SimulationService:
    return SimulationService(repository)


def create_simulation_world(service: SimulationService):
    return service.create_world(name="Green Valley", scenario=default_scenario(seed=11))


def test_create_world_persists_scenario_and_initial_ecosystem(
    service: SimulationService, repository: SQLiteWorldRepository
) -> None:
    world = create_simulation_world(service)

    state = repository.get_world_state(world.world_id)
    assert state is not None
    assert state.version == 0
    assert state.cycle == 0
    assert any(entity.kind == "region" for entity in state.entities.values())
    assert any(
        entity.kind == "population" and entity.attributes.get("species_id") == "grass"
        for entity in state.entities.values()
    )
    assert any(entity.kind == "settlement" for entity in state.entities.values())
    assert service.load_scenario(world.world_id) == default_scenario(seed=11)
    assert WorldService(repository).get_history(world.world_id).cycles == ()


def test_advance_cycle_persists_version_cycle_and_audit_events(
    service: SimulationService, repository: SQLiteWorldRepository
) -> None:
    world = create_simulation_world(service)

    cycle = service.advance_cycle(world.world_id)

    assert cycle.previous_state.version == 0
    assert cycle.resulting_state.version == 1
    assert cycle.resulting_state.cycle == 1
    assert cycle.events[-1].event_type == "cycle.completed"
    stored_world = repository.get_world(world.world_id)
    stored_state = repository.get_world_state(world.world_id)
    assert stored_world is not None
    assert stored_world.state_version == 1
    assert stored_state is not None
    assert stored_state.version == 1
    assert stored_state.cycle == 1
    history = WorldService(repository).get_history(world.world_id)
    assert history.cycles == (cycle,)
    assert history.events == cycle.events


def test_simulate_and_reopen_preserves_every_cycle(tmp_path: Path) -> None:
    database = tmp_path / "persistent-simulation.db"
    with SQLiteWorldRepository(database) as repository:
        service = SimulationService(repository)
        world = create_simulation_world(service)
        world_id = world.world_id
        service.simulate(world_id, 5)

    with SQLiteWorldRepository(database) as reopened:
        history = WorldService(reopened).get_history(world_id)
        assert history.state.version == 5
        assert history.state.cycle == 5
        assert [cycle.resulting_state.cycle for cycle in history.cycles] == [1, 2, 3, 4, 5]
        snapshot = SimulationService(reopened).snapshot(world_id)
        assert snapshot["state"]["cycle"] == 5
        assert snapshot["statistics"]["cycle"] == 5
        assert snapshot["world"]["state_version"] == 5


class FailingCycleRepository(SQLiteWorldRepository):
    """Fail after version updates to exercise rollback of a cycle."""

    def _sync_entities(self, previous, current) -> None:  # type: ignore[no-untyped-def]
        raise RuntimeError("forced cycle persistence failure")


def test_cycle_rolls_back_completely_on_persistence_failure(tmp_path: Path) -> None:
    with FailingCycleRepository(tmp_path / "cycle-rollback.db") as repository:
        service = SimulationService(repository)
        world = create_simulation_world(service)
        initial_state = repository.get_world_state(world.world_id)
        assert initial_state is not None

        with pytest.raises(RuntimeError, match="forced cycle persistence failure"):
            service.advance_cycle(world.world_id)

        stored_world = repository.get_world(world.world_id)
        assert stored_world is not None
        assert stored_world.state_version == 0
        assert repository.get_world_state(world.world_id) == initial_state
        assert repository.list_cycles(world.world_id) == ()
        assert repository.list_events(world.world_id) == ()


def test_stale_cycle_is_rejected_without_mutating_history(
    service: SimulationService, repository: SQLiteWorldRepository
) -> None:
    world = create_simulation_world(service)
    cycle = service.advance_cycle(world.world_id)

    with pytest.raises(StaleWorldStateError), repository.transaction():
        repository.save_cycle(
            world.model_copy(update={"state_version": cycle.resulting_state.version}),
            cycle.resulting_state,
            cycle,
        )

    stored_world = repository.get_world(world.world_id)
    assert stored_world is not None
    assert stored_world.state_version == 1
    assert repository.list_cycles(world.world_id) == (cycle,)
    assert repository.list_events(world.world_id) == cycle.events


def test_two_connections_advance_sequentially_without_losing_versions(tmp_path: Path) -> None:
    database = tmp_path / "concurrent-simulation.db"
    with (
        SQLiteWorldRepository(database) as first_repository,
        SQLiteWorldRepository(database) as second_repository,
    ):
        first_service = SimulationService(first_repository)
        second_service = SimulationService(second_repository)
        world = create_simulation_world(first_service)

        first_cycle = first_service.advance_cycle(world.world_id)
        second_cycle = second_service.advance_cycle(world.world_id)

        assert first_cycle.resulting_state.version == 1
        assert second_cycle.previous_state.version == 1
        assert second_cycle.resulting_state.version == 2
        history = WorldService(first_repository).get_history(world.world_id)
        assert [cycle.resulting_state.version for cycle in history.cycles] == [1, 2]
        assert history.state.version == 2


def test_snapshot_contains_real_entities_and_updates_after_a_cycle(
    service: SimulationService,
) -> None:
    world = create_simulation_world(service)
    service.advance_cycle(world.world_id)

    snapshot = service.snapshot(world.world_id)
    json.dumps(snapshot, sort_keys=True)

    assert snapshot["world"]["world_id"] == str(world.world_id)
    assert snapshot["scenario"]["scenario_id"] == "green_valley"
    assert snapshot["state"]["cycle"] == 1
    assert snapshot["statistics"]["cycle"] == 1
    assert snapshot["regions"]
    assert snapshot["populations"]
    assert snapshot["settlements"]
    assert snapshot["events"]
    assert snapshot["last_cycle"]["resulting_state"]["cycle"] == 1
    species = {population["attributes"]["species_id"] for population in snapshot["populations"]}
    assert {"grass", "deer", "wolf"} <= species

    service.advance_cycle(world.world_id)
    updated = service.snapshot(world.world_id)
    assert updated["state"]["cycle"] == 2
    assert updated["statistics"]["cycle"] == 2
    assert updated["last_cycle"]["resulting_state"]["cycle"] == 2


def test_cli_bridge_round_trip(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    database = tmp_path / "bridge.db"

    assert cli_main(["--db", str(database), "init"]) == 0
    initialized = json.loads(capsys.readouterr().out)
    assert initialized["status"] == "ok"
    assert initialized["snapshot"]["state"]["cycle"] == 0
    world_id = initialized["world_id"]

    assert cli_main(["--db", str(database), "step", "--world-id", world_id]) == 0
    stepped = json.loads(capsys.readouterr().out)
    assert stepped["snapshot"]["state"]["cycle"] == 1

    assert cli_main(["--db", str(database), "run", "--world-id", world_id, "--cycles", "3"]) == 0
    ran = json.loads(capsys.readouterr().out)
    assert ran["cycles_advanced"] == 3
    assert ran["snapshot"]["state"]["cycle"] == 4

    assert cli_main(["--db", str(database), "list"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert len(listed["worlds"]) == 1
    assert listed["worlds"][0]["world_id"] == world_id
