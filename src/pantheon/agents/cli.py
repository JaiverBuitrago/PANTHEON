"""Command-line interface for Kami governance.

Usage:

    python -m pantheon.agents.cli govern --world-id <UUID>
    python -m pantheon.agents.cli govern --world-id <UUID> --fake
    python -m pantheon.agents.cli autonomous --world-id <UUID> --cycles 100 --govern-every 25 --fake
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any
from uuid import UUID

from dotenv import load_dotenv

from pantheon.agents.autonomous import run_autonomous_simulation
from pantheon.agents.config import AgentConfig
from pantheon.agents.service import KamiGovernanceService
from pantheon.common.settings import Settings
from pantheon.memory import SQLiteWorldRepository


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pantheon-agents",
        description="PANTHEON Kami governance CLI.",
    )
    parser.add_argument(
        "--db",
        default="data/pantheon.db",
        help="SQLite database path (default: data/pantheon.db)",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    govern = subparsers.add_parser("govern", help="Run one governance turn")
    govern.add_argument("--world-id", type=UUID, required=True)
    govern.add_argument(
        "--fake",
        action="store_true",
        help="Use FakeKamiLLM (offline, no network or API key)",
    )
    govern.add_argument(
        "--summary-file",
        type=Path,
        default=None,
        help="JSON file with world_summary context",
    )

    autonomous = subparsers.add_parser(
        "autonomous", help="Run autonomous simulation with Kami governance"
    )
    autonomous.add_argument("--world-id", type=UUID, required=True)
    autonomous.add_argument(
        "--cycles",
        type=int,
        default=100,
        help="Total number of deterministic cycles to run",
    )
    autonomous.add_argument(
        "--govern-every",
        type=int,
        default=None,
        help="Run governance every N cycles (disabled if not set)",
    )
    autonomous.add_argument(
        "--govern-on-alert",
        action="store_true",
        default=True,
        help="Trigger governance on critical ecological events (default: enabled)",
    )
    autonomous.add_argument(
        "--no-govern-on-alert",
        action="store_false",
        dest="govern_on_alert",
        help="Disable governance on critical ecological events",
    )
    autonomous.add_argument(
        "--max-turns",
        type=int,
        default=10,
        help="Maximum number of governance turns (safety budget)",
    )
    autonomous.add_argument(
        "--cooldown",
        type=int,
        default=5,
        help="Minimum cycles between governance turns",
    )
    autonomous.add_argument(
        "--fake",
        action="store_true",
        help="Use FakeKamiLLM (offline, no network or API key)",
    )
    return parser


async def _run_governance(args: argparse.Namespace) -> dict[str, Any]:
    load_dotenv()
    settings = Settings.from_env()
    config = AgentConfig.from_settings(settings)

    with SQLiteWorldRepository(args.db) as repository:
        if args.fake:
            service = KamiGovernanceService.with_fake_llm(repository, config)
        else:
            service = KamiGovernanceService(repository, config)

        summary: dict[str, Any] = {}
        if args.summary_file is not None:
            summary = json.loads(args.summary_file.read_text(encoding="utf-8"))

        report = await service.run_governance_turn(
            world_id=args.world_id,
            cycle=0,
            version=0,
            world_summary=summary,
        )
        return report


async def _run_autonomous(args: argparse.Namespace) -> dict[str, Any]:
    load_dotenv()
    settings = Settings.from_env()
    config = AgentConfig.from_settings(settings)

    with SQLiteWorldRepository(args.db) as repository:
        if args.fake:
            service = KamiGovernanceService.with_fake_llm(repository, config)
        else:
            service = KamiGovernanceService(repository, config)

        report = await run_autonomous_simulation(
            service,
            world_id=args.world_id,
            total_cycles=args.cycles,
            govern_every=args.govern_every,
            govern_on_alert=args.govern_on_alert,
            max_governance_turns=args.max_turns,
            cooldown_cycles=args.cooldown,
        )
        return report


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        if args.command == "govern":
            report = asyncio.run(_run_governance(args))
            print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
            return 0
        if args.command == "autonomous":
            report = asyncio.run(_run_autonomous(args))
            print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
            return 0
    except Exception as exc:
        print(
            json.dumps({"status": "error", "error": str(exc)}, ensure_ascii=False),
            file=sys.stderr,
        )
        return 1
    raise ValueError(f"unsupported command: {args.command}")


if __name__ == "__main__":
    raise SystemExit(main())
