"""JSON bridge used by the Godot visualizer and by manual simulation runs."""

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any
from uuid import UUID

from pantheon.memory import SQLiteWorldRepository
from pantheon.simulation.models import SimulationScenario
from pantheon.simulation.scenario import default_scenario
from pantheon.simulation.service import SimulationService
from pantheon.world.errors import WorldDomainError


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pantheon-simulation",
        description="Deterministic ecosystem bridge; stdout is always JSON.",
    )
    parser.add_argument(
        "--db",
        default="data/pantheon.db",
        help="SQLite database path (default: data/pantheon.db)",
    )
    parser.add_argument("--pretty", action="store_true", help="Indent JSON output")
    subparsers = parser.add_subparsers(dest="command", required=True)

    init = subparsers.add_parser("init", help="Create a new scenario world")
    init.add_argument("--name", default="Green Valley")
    init.add_argument("--description", default=None)
    init.add_argument("--seed", type=int, default=2026)
    init.add_argument("--scenario-file", type=Path, default=None)
    init_identity = init.add_mutually_exclusive_group()
    init_identity.add_argument("--world-id", type=UUID, default=None)
    init_identity.add_argument(
        "--random-id",
        action="store_true",
        help="Generate a random identity instead of a stable one",
    )

    reset = subparsers.add_parser("reset", help="Create a fresh world and keep the old one")
    reset.add_argument("--name", default="Green Valley")
    reset.add_argument("--description", default=None)
    reset.add_argument("--seed", type=int, default=2026)
    reset.add_argument("--scenario-file", type=Path, default=None)
    reset_identity = reset.add_mutually_exclusive_group()
    reset_identity.add_argument("--world-id", type=UUID, default=None)
    reset_identity.add_argument(
        "--random-id",
        action="store_true",
        help="Generate a random identity instead of a stable one",
    )

    for name, help_text in (
        ("step", "Advance exactly one cycle"),
        ("snapshot", "Return the current visualizer snapshot"),
        ("stats", "Return current statistics"),
        ("scenario", "Return the stored scenario"),
    ):
        command = subparsers.add_parser(name, help=help_text)
        command.add_argument("--world-id", type=UUID, required=True)

    run = subparsers.add_parser("run", help="Advance several cycles")
    run.add_argument("--world-id", type=UUID, required=True)
    run.add_argument("--cycles", type=int, required=True)

    subparsers.add_parser("list", help="List worlds in the database")
    return parser


def _scenario_from_args(args: argparse.Namespace) -> SimulationScenario:
    if args.scenario_file is not None:
        return SimulationScenario.model_validate_json(
            args.scenario_file.read_text(encoding="utf-8")
        )
    return default_scenario(seed=args.seed)


def _dispatch(
    args: argparse.Namespace,
    repository: SQLiteWorldRepository,
    service: SimulationService,
) -> dict[str, Any]:
    if args.command in {"init", "reset"}:
        scenario = _scenario_from_args(args)
        world = service.create_world(
            name=args.name,
            description=args.description,
            scenario=scenario,
            world_id=args.world_id,
            random_id=args.random_id,
        )
        return {
            "status": "ok",
            "command": args.command,
            "world_id": str(world.world_id),
            "snapshot": service.snapshot(world.world_id),
        }
    if args.command == "step":
        cycle = service.advance_cycle(args.world_id)
        return {
            "status": "ok",
            "command": "step",
            "world_id": str(args.world_id),
            "cycle_id": str(cycle.cycle_id),
            "cycle": cycle.resulting_state.cycle,
            "snapshot": service.snapshot(args.world_id),
        }
    if args.command == "run":
        cycles = service.simulate(args.world_id, args.cycles)
        return {
            "status": "ok",
            "command": "run",
            "world_id": str(args.world_id),
            "cycles_advanced": len(cycles),
            "snapshot": service.snapshot(args.world_id),
        }
    if args.command == "snapshot":
        return {
            "status": "ok",
            "command": "snapshot",
            "world_id": str(args.world_id),
            "snapshot": service.snapshot(args.world_id),
        }
    if args.command == "stats":
        return {
            "status": "ok",
            "command": "stats",
            "world_id": str(args.world_id),
            "statistics": service.statistics(args.world_id).model_dump(mode="json"),
        }
    if args.command == "scenario":
        return {
            "status": "ok",
            "command": "scenario",
            "world_id": str(args.world_id),
            "scenario": service.load_scenario(args.world_id).model_dump(mode="json"),
        }
    if args.command == "list":
        return {
            "status": "ok",
            "command": "list",
            "worlds": [world.model_dump(mode="json") for world in repository.list_worlds()],
        }
    raise ValueError(f"unsupported command: {args.command}")


def main(argv: list[str] | None = None) -> int:
    """Run one bridge command and print a single JSON document."""
    args = _build_parser().parse_args(argv)
    try:
        with SQLiteWorldRepository(args.db) as repository:
            service = SimulationService(repository)
            payload = _dispatch(args, repository, service)
    except (OSError, RuntimeError, sqlite3.Error, ValueError, WorldDomainError) as exc:
        print(
            json.dumps({"status": "error", "error": str(exc)}, ensure_ascii=False),
            file=sys.stderr,
        )
        return 1

    if args.pretty:
        output = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True)
    else:
        output = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
