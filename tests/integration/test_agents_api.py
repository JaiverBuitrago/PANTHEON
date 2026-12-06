"""Integration tests for the Kami governance API server."""

from __future__ import annotations

import json
from http.client import HTTPConnection
from uuid import uuid4

from pantheon.api.server import GovernanceServer
from pantheon.memory.sqlite import SQLiteWorldRepository
from pantheon.simulation.models import RegionConfig, SpeciesConfig, SpeciesKind, Terrain
from pantheon.simulation.scenario import SimulationScenario, build_initial_state
from pantheon.world.models import World, WorldConfiguration


def _create_world(repository: SQLiteWorldRepository) -> str:
    """Create a world and return its ID as string."""
    world_id = uuid4()
    scenario = SimulationScenario(
        scenario_id="test_scenario",
        name="Test Scenario",
        seed=11,
        cycle_duration_seconds=3600,
        map_width=16,
        map_height=16,
        regions=(
            RegionConfig(
                region_id="south_grassland",
                name="South Grassland",
                x=0,
                y=0,
                width=16,
                height=16,
                terrain=Terrain.GRASSLAND,
                water_capacity=100,
                initial_water=50,
                water_replenishment=0.1,
                plant_capacity=900,
                initial_plant_biomass=600,
            ),
        ),
        species=(
            SpeciesConfig(
                species_id="grass",
                name="Grass",
                kind=SpeciesKind.PLANT,
                reproduction_rate=0.22,
                mortality_rate=0.015,
                max_age=1000,
            ),
            SpeciesConfig(
                species_id="deer",
                name="Deer",
                kind=SpeciesKind.HERBIVORE,
                initial_population=10,
                max_population=100,
                reproduction_rate=0.16,
                mortality_rate=0.045,
                consumption_rate=1.6,
                energy_gain=16,
                energy_cost=7,
                starvation_threshold=28,
                initial_energy=68,
                max_age=24,
            ),
        ),
    )
    world = World(
        world_id=world_id,
        name="Test World",
        configuration=WorldConfiguration(settings={"simulation": scenario.model_dump(mode="json")}),
    )
    state = build_initial_state(world_id, scenario)
    repository.create_world(world, state)
    return str(world_id)


def _get_json(conn: HTTPConnection, path: str) -> tuple[int, dict]:
    conn.request("GET", path)
    resp = conn.getresponse()
    return resp.status, json.loads(resp.read().decode("utf-8"))


def test_api_health(tmp_path):
    """Test the /health endpoint."""
    repository = SQLiteWorldRepository(tmp_path / "test_api_health.db")
    server = GovernanceServer(repository, port=0)
    server.start()
    try:
        conn = HTTPConnection("127.0.0.1", server._port)
        status, body = _get_json(conn, "/health")
        conn.close()
        assert status == 200
        assert body["status"] == "ok"
    finally:
        server.stop()


def test_api_worlds(tmp_path):
    """Test the /worlds endpoint."""
    repository = SQLiteWorldRepository(tmp_path / "test_api_worlds.db")
    world_id = _create_world(repository)
    server = GovernanceServer(repository, port=0)
    server.start()
    try:
        conn = HTTPConnection("127.0.0.1", server._port)
        status, body = _get_json(conn, "/worlds")
        conn.close()
        assert status == 200
        assert len(body) == 1
        assert body[0]["world_id"] == world_id
    finally:
        server.stop()


def test_api_world_state(tmp_path):
    """Test the /worlds/{world_id}/state endpoint."""
    repository = SQLiteWorldRepository(tmp_path / "test_api_state.db")
    world_id = _create_world(repository)
    server = GovernanceServer(repository, port=0)
    server.start()
    try:
        conn = HTTPConnection("127.0.0.1", server._port)
        status, body = _get_json(conn, f"/worlds/{world_id}/state")
        conn.close()
        assert status == 200
        assert body["cycle"] == 0
        assert body["version"] == 0
        assert len(body["regions"]) == 1
        assert body["regions"][0]["region_id"] == "south_grassland"
    finally:
        server.stop()


def test_api_worlds_nonexistent(tmp_path):
    """Test requesting a nonexistent world returns 404."""
    repository = SQLiteWorldRepository(tmp_path / "test_api_nonexistent.db")
    server = GovernanceServer(repository, port=0)
    server.start()
    try:
        conn = HTTPConnection("127.0.0.1", server._port)
        conn.request("GET", "/worlds/00000000-0000-0000-0000-000000000000/state")
        resp = conn.getresponse()
        conn.close()
        assert resp.status == 404
    finally:
        server.stop()


def test_api_governance(tmp_path):
    """Test the /worlds/{world_id}/governance endpoint."""
    repository = SQLiteWorldRepository(tmp_path / "test_api_governance.db")
    world_id = _create_world(repository)
    server = GovernanceServer(repository, port=0)
    server.start()
    try:
        conn = HTTPConnection("127.0.0.1", server._port)
        status, body = _get_json(conn, f"/worlds/{world_id}/governance")
        conn.close()
        assert status == 200
        assert body["world_id"] == world_id
        assert body["proposals"] == []
        assert body["evaluations"] == []
        assert body["decisions"] == []
        assert body["executions"] == []
    finally:
        server.stop()


def test_api_timeline(tmp_path):
    """Test the /worlds/{world_id}/timeline endpoint."""
    repository = SQLiteWorldRepository(tmp_path / "test_api_timeline.db")
    world_id = _create_world(repository)
    server = GovernanceServer(repository, port=0)
    server.start()
    try:
        conn = HTTPConnection("127.0.0.1", server._port)
        status, body = _get_json(conn, f"/worlds/{world_id}/timeline")
        conn.close()
        assert status == 200
        assert body["world_id"] == world_id
        assert len(body["timeline"]) == 1  # initial state
        assert body["timeline"][0]["cycle"] == 0
    finally:
        server.stop()
