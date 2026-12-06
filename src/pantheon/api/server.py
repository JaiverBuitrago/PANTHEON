"""Servidor HTTP ligero de gobernanza para el sistema PANTHEON.

Sirve JSON sobre el estado de mundos, simulaciones y gobernanza de los Kamis
para consumo por el visualizador Godot u otros clientes. Usa solo la librería
estándar de Python (http.server) y lee SQLite en modo lectura, creando una
nueva conexión por petición para evitar problemas de hilos.
"""

from __future__ import annotations

import argparse
import json
import threading
from collections.abc import Mapping
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from uuid import UUID

from pantheon.memory.sqlite import SQLiteWorldRepository
from pantheon.world.models import ResourceState


def _to_float(value: Any) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    return 0.0


def _to_int(value: Any) -> int:
    if isinstance(value, (int, float)):
        return int(value)
    return 0


def _get_resource_quantity(resources: Mapping[str, Any], key: str) -> float:
    val = resources.get(key, 0)
    if isinstance(val, ResourceState):
        return float(val.quantity)
    if isinstance(val, (int, float)):
        return float(val)
    return 0.0


class _Handler(BaseHTTPRequestHandler):
    """Manejador de peticiones HTTP para la API de gobernanza."""

    repository_path: str

    def _send_json(self, status: int, payload: dict[str, Any] | list[Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_error_json(self, status: int, message: str) -> None:
        self._send_json(status, {"error": message})

    def _get_world_state_at_cycle(self, world_id: UUID, cycle: int | None) -> dict[str, Any] | None:
        """Obtiene el estado del mundo en un ciclo dado."""
        repository = SQLiteWorldRepository(self.repository_path)
        state = repository.get_world_state(world_id)
        if state is None:
            return None
        entities = state.entities.values()
        regions: list[dict[str, Any]] = []
        resources: dict[str, Any] = {}
        populations: list[dict[str, Any]] = []
        for entity in entities:
            if entity.kind == "region":
                regions.append(
                    {
                        "region_id": str(entity.attributes.get("region_id", "")),
                        "name": entity.name,
                        "vegetation": _to_float(entity.attributes.get("vegetation", 0)),
                        "water": _to_float(entity.attributes.get("water", 0)),
                        "wildlife": _to_int(entity.attributes.get("wildlife", 0)),
                        "terrain": str(entity.attributes.get("terrain", "")),
                    }
                )
            elif entity.kind == "population":
                attr = entity.attributes
                populations.append(
                    {
                        "species_id": str(attr.get("species_id", "")),
                        "species_kind": str(attr.get("species_kind", "")),
                        "region_id": str(attr.get("region_id", "")),
                        "count": _to_int(attr.get("count", 0)),
                        "biomass": _to_float(attr.get("biomass", 0)),
                    }
                )
            elif entity.kind == "resource":
                resources[str(entity.attributes.get("resource_type", entity.kind))] = _to_float(
                    entity.attributes.get("quantity", 0)
                )
        return {
            "cycle": state.cycle,
            "version": state.version,
            "regions": regions,
            "populations": populations,
            "resources": resources,
        }

    def do_GET(self) -> None:
        path = self.path.split("?")[0]
        query = self.path.split("?")[1] if "?" in self.path else ""
        params: dict[str, str] = {}
        for part in query.split("&"):
            if "=" in part:
                k, v = part.split("=", 1)
                params[k] = v

        if path == "/health":
            self._send_json(200, {"status": "ok"})
            return

        if path == "/worlds":
            repository = SQLiteWorldRepository(self.repository_path)
            with repository.read_transaction():
                worlds = repository.list_worlds()
            self._send_json(
                200,
                [
                    {
                        "world_id": str(w.world_id),
                        "name": w.name,
                        "state_version": w.state_version,
                        "created_at": w.created_at.isoformat(),
                    }
                    for w in worlds
                ],
            )
            return

        if path.startswith("/worlds/"):
            prefix = "/worlds/"
            rest = path[len(prefix) :]
            slash_idx = rest.find("/")
            if slash_idx == -1:
                world_id_str = rest
                suffix = ""
            else:
                world_id_str = rest[:slash_idx]
                suffix = rest[slash_idx:]

            try:
                world_id = UUID(world_id_str)
            except ValueError:
                self._send_error_json(400, "invalid world_id")
                return

            if suffix == "/state":
                cycle = int(params.get("cycle", "-1")) if params.get("cycle") else None
                state = self._get_world_state_at_cycle(world_id, cycle)
                if state is None:
                    self._send_error_json(404, "world state not found")
                    return
                self._send_json(200, state)
                return

            if suffix == "/timeline":
                repository = SQLiteWorldRepository(self.repository_path)
                with repository.read_transaction():
                    ws = repository.get_world_state(world_id)
                    cycles = repository.list_cycles(world_id)
                if ws is None:
                    self._send_error_json(404, "world state not found")
                    return
                timeline: list[dict[str, Any]] = []
                timeline.append(
                    {
                        "cycle": ws.cycle,
                        "version": ws.version,
                        "vegetation": _get_resource_quantity(ws.resources, "vegetation"),
                        "water": _get_resource_quantity(ws.resources, "water"),
                        "wildlife": _to_int(_get_resource_quantity(ws.resources, "wildlife")),
                        "species_count": sum(
                            1
                            for e in ws.entities.values()
                            if e.kind == "population"
                            and e.attributes.get("species_kind") != "plant"
                        ),
                    }
                )
                for cycle_record in cycles:
                    rs = cycle_record.resulting_state
                    timeline.append(
                        {
                            "cycle": rs.cycle,
                            "version": rs.version,
                            "vegetation": _get_resource_quantity(rs.resources, "vegetation"),
                            "water": _get_resource_quantity(rs.resources, "water"),
                            "wildlife": _to_int(_get_resource_quantity(rs.resources, "wildlife")),
                            "species_count": sum(
                                1
                                for e in rs.entities.values()
                                if e.kind == "population"
                                and e.attributes.get("species_kind") != "plant"
                            ),
                        }
                    )
                self._send_json(200, {"world_id": str(world_id), "timeline": timeline})
                return

            if suffix == "/governance":
                repository = SQLiteWorldRepository(self.repository_path)
                with repository.read_transaction():
                    proposals = repository.list_proposals(world_id)
                    evaluations = repository.list_world_evaluations(world_id)
                    decisions = repository.list_decisions(world_id)
                    executions = repository.list_executions(world_id)
                self._send_json(
                    200,
                    {
                        "world_id": str(world_id),
                        "proposals": [
                            {
                                "proposal_id": str(p.proposal_id),
                                "proposer": p.proposer,
                                "action_type": p.action.action_type.value,
                                "description": p.description,
                                "base_world_version": p.base_world_version,
                                "created_at": p.created_at.isoformat(),
                            }
                            for p in proposals
                        ],
                        "evaluations": [
                            {
                                "evaluation_id": str(e.evaluation_id),
                                "proposal_id": str(e.proposal_id),
                                "evaluator": e.evaluator,
                                "result": e.result.value,
                                "justification": e.justification,
                                "created_at": e.evaluated_at.isoformat()
                                if e.evaluated_at is not None
                                else "",
                            }
                            for e in evaluations
                        ],
                        "decisions": [
                            {
                                "decision_id": str(d.decision_id),
                                "proposal_id": str(d.proposal_id),
                                "decider": d.decided_by,
                                "result": d.result.value,
                                "reason": d.reason,
                                "resulting_world_version": d.resulting_world_version,
                                "created_at": d.decided_at.isoformat()
                                if d.decided_at is not None
                                else "",
                            }
                            for d in decisions
                        ],
                        "executions": [
                            {
                                "execution_id": str(e.execution_id),
                                "proposal_id": str(e.proposal_id),
                                "decision_id": str(e.decision_id),
                                "result": e.result.value,
                                "resulting_cycle": e.resulting_state.cycle,
                                "resulting_version": e.resulting_state.version,
                                "executed_at": e.executed_at.isoformat()
                                if e.executed_at is not None
                                else "",
                            }
                            for e in executions
                        ],
                    },
                )
                return

        self._send_error_json(404, "not found")

    def log_message(self, format: str, *args: Any) -> None:
        """Suprime logs de acceso para mantener el salida limpia."""
        pass


class GovernanceServer:
    """Servidor HTTP que expone el estado de gobernanza de PANTHEON."""

    def __init__(self, repository: SQLiteWorldRepository, host: str = "0.0.0.0", port: int = 8765):
        self._repository_path = str(repository._database_path)
        self._host = host
        self._port = port
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        _Handler.repository_path = self._repository_path
        self._server = ThreadingHTTPServer((self._host, self._port), _Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        if self._port == 0:
            self._port = self._server.server_address[1]

    def stop(self) -> None:
        if self._server:
            self._server.shutdown()
            self._server.server_close()
            if self._thread:
                self._thread.join()


def main() -> None:
    parser = argparse.ArgumentParser(description="PANTHEON Governance API server")
    parser.add_argument("--db", default="data/pantheon.db", help="SQLite database path")
    parser.add_argument("--host", default="0.0.0.0", help="Host to bind to")
    parser.add_argument("--port", type=int, default=8765, help="Port to listen on")
    args = parser.parse_args()

    repository = SQLiteWorldRepository(args.db)
    server = GovernanceServer(repository, host=args.host, port=args.port)
    print(f"PANTHEON Governance API listening on http://{args.host}:{args.port}")
    try:
        server.start()
        while True:
            import time as _time

            _time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        server.stop()


if __name__ == "__main__":
    main()
