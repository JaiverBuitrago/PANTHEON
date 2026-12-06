"""Reproducible Phase 2 benchmarks for the pure engine and SQLite persistence."""

import argparse
import json
import os
import platform
import statistics as stdlib_statistics
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path
from uuid import UUID, uuid5

from pantheon.memory import SQLiteWorldRepository
from pantheon.simulation.engine import EcosystemEngine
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
from pantheon.simulation.service import SimulationService
from pantheon.simulation.statistics import compute_statistics
from pantheon.world import WorldService
from pantheon.world.models import WorldState

BENCHMARK_WORLD_ID = UUID("00000000-0000-0000-0000-000000000002")


def _terrain_for(column: int, row: int) -> Terrain:
    if (column + row) % 7 == 0:
        return Terrain.WATER
    if (column * 3 + row) % 5 == 0:
        return Terrain.FOREST
    if (column + row) % 3 == 0:
        return Terrain.OPEN
    return Terrain.GRASSLAND


def build_scale(scale: str, seed: int = 2026) -> SimulationScenario:
    """Build a regular grid whose size changes while the ecological rules stay fixed."""
    if scale == "small":
        columns, rows, cell = 2, 2, 16
    elif scale == "medium":
        columns, rows, cell = 4, 4, 16
    elif scale == "large":
        columns, rows, cell = 8, 8, 16
    else:
        raise ValueError(f"unknown scale: {scale}")

    regions: list[RegionConfig] = []
    for row in range(rows):
        for column in range(columns):
            terrain = _terrain_for(column, row)
            is_water = terrain is Terrain.WATER
            regions.append(
                RegionConfig(
                    region_id=f"r{column}_{row}",
                    name=f"Region {column}-{row}",
                    x=column * cell,
                    y=row * cell,
                    width=cell,
                    height=cell,
                    terrain=terrain,
                    water_capacity=100,
                    initial_water=100 if is_water else 70,
                    water_replenishment=0.2 if is_water else 0.07,
                    plant_capacity=0 if is_water else 900,
                    initial_plant_biomass=0 if is_water else 600,
                )
            )
    land_regions = sum(1 for region in regions if region.terrain is not Terrain.WATER)
    species = (
        SpeciesConfig(
            species_id="grass",
            name="Grass",
            kind=SpeciesKind.PLANT,
            color="#4f9d45",
            reproduction_rate=0.22,
            mortality_rate=0.015,
            max_age=1000,
        ),
        SpeciesConfig(
            species_id="deer",
            name="Deer",
            kind=SpeciesKind.HERBIVORE,
            color="#b07a4f",
            initial_population=land_regions * 10,
            max_population=140,
            reproduction_rate=0.16,
            mortality_rate=0.045,
            consumption_rate=1.6,
            energy_gain=16,
            energy_cost=7,
            starvation_threshold=28,
            initial_energy=68,
            max_age=24,
        ),
        SpeciesConfig(
            species_id="wolf",
            name="Wolf",
            kind=SpeciesKind.PREDATOR,
            color="#8c2f39",
            initial_population=land_regions * 2,
            max_population=36,
            reproduction_rate=0.1,
            mortality_rate=0.035,
            consumption_rate=0.55,
            energy_gain=42,
            energy_cost=11,
            starvation_threshold=36,
            initial_energy=72,
            max_age=18,
        ),
    )
    return SimulationScenario(
        scenario_id=f"benchmark_{scale}",
        name=f"Benchmark {scale}",
        seed=seed,
        cycle_duration_seconds=3600,
        map_width=columns * cell,
        map_height=rows * cell,
        regions=tuple(regions),
        species=species,
    )


def _measurements(times: list[float]) -> dict[str, float]:
    ordered = sorted(times)
    p95_index = max(0, min(len(ordered) - 1, int(len(ordered) * 0.95) - 1))
    return {
        "total_seconds": round(sum(times), 6),
        "average_ms": round(stdlib_statistics.fmean(times) * 1000.0, 4),
        "minimum_ms": round(ordered[0] * 1000.0, 4),
        "maximum_ms": round(ordered[-1] * 1000.0, 4),
        "p95_ms": round(ordered[p95_index] * 1000.0, 4),
    }


def _state_metrics(state: WorldState, scenario: SimulationScenario) -> dict[str, object]:
    stats = compute_statistics(state, scenario)
    populations = [entity for entity in state.entities.values() if entity.kind == "population"]
    individuals = [entity for entity in state.entities.values() if entity.kind == "individual"]
    regions = [entity for entity in state.entities.values() if entity.kind == "region"]
    return {
        "cycle": state.cycle,
        "version": state.version,
        "regions": len(regions),
        "populations": len(populations),
        "individuals": len(individuals),
        "aggregated_organisms": stats.aggregated_population,
        "individual_organisms": stats.individual_population,
        "species": stats.model_dump(mode="json"),
    }


def run_engine_benchmark(scale: str, cycles: int) -> dict[str, object]:
    scenario = build_scale(scale)
    state = build_initial_state(BENCHMARK_WORLD_ID, scenario)
    engine = EcosystemEngine()
    times: list[float] = []
    events_total = 0
    tracemalloc.start()
    started = time.perf_counter()
    for _ in range(cycles):
        next_cycle = state.cycle + 1
        cycle_id = uuid5(SIMULATION_NAMESPACE, f"{state.world_id}:cycle:{next_cycle}")
        cycle_started = time.perf_counter()
        result = engine.advance(
            state=state,
            scenario=scenario,
            cycle_id=cycle_id,
            logical_time=simulation_time(scenario, next_cycle),
        )
        times.append(time.perf_counter() - cycle_started)
        state = result.state
        events_total += len(result.events)
    wall_seconds = time.perf_counter() - started
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    measurements = _measurements(times)
    measurements["wall_seconds"] = round(wall_seconds, 6)
    measurements["peak_python_heap_mb"] = round(peak / (1024 * 1024), 4)
    metrics = _state_metrics(state, scenario)
    metrics["events_total"] = events_total
    return {
        "scale": scale,
        "mode": "engine",
        "cycles": cycles,
        **measurements,
        **metrics,
    }


def run_persistence_benchmark(scale: str, cycles: int) -> dict[str, object]:
    scenario = build_scale(scale)
    times: list[float] = []
    with tempfile.TemporaryDirectory(prefix="pantheon-benchmark-") as directory:
        database = Path(directory) / "benchmark.db"
        with SQLiteWorldRepository(database) as repository:
            service = SimulationService(repository)
            world = service.create_world(
                name=f"Benchmark {scale}", scenario=scenario, world_id=BENCHMARK_WORLD_ID
            )
            tracemalloc.start()
            started = time.perf_counter()
            for _ in range(cycles):
                cycle_started = time.perf_counter()
                service.advance_cycle(world.world_id)
                times.append(time.perf_counter() - cycle_started)
            wall_seconds = time.perf_counter() - started
            _, peak = tracemalloc.get_traced_memory()
            tracemalloc.stop()
            history = WorldService(repository).get_history(world.world_id)
            state = history.state
            events_total = len(history.events)
            measurements = _measurements(times)
            measurements["wall_seconds"] = round(wall_seconds, 6)
            measurements["peak_python_heap_mb"] = round(peak / (1024 * 1024), 4)
            metrics = _state_metrics(state, scenario)
            metrics["events_total"] = events_total
            metrics["cycles_persisted"] = len(history.cycles)
            return {
                "scale": scale,
                "mode": "persistence",
                "cycles": cycles,
                **measurements,
                **metrics,
            }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scale", choices=("small", "medium", "large"), default="small")
    parser.add_argument("--cycles", type=int, nargs="+", default=[100])
    parser.add_argument(
        "--mode",
        choices=("engine", "persistence", "both"),
        default="engine",
    )
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args(argv)

    results: list[dict[str, object]] = []
    for cycles in args.cycles:
        if args.mode in {"engine", "both"}:
            print(f"engine scale={args.scale} cycles={cycles}", file=sys.stderr)
            results.append(run_engine_benchmark(args.scale, cycles))
        if args.mode in {"persistence", "both"}:
            print(f"persistence scale={args.scale} cycles={cycles}", file=sys.stderr)
            results.append(run_persistence_benchmark(args.scale, cycles))

    payload = {
        "environment": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "processor": platform.processor(),
            "logical_cpus": os.cpu_count(),
        },
        "results": results,
    }
    rendered = json.dumps(payload, indent=2, sort_keys=True)
    print(rendered)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
