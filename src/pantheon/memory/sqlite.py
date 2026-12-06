"""SQLite adapter for the domain-owned world repository port."""

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from types import TracebackType
from typing import Any, Self, cast
from uuid import UUID

from pydantic import JsonValue

from pantheon.memory.schema import LATEST_SCHEMA_VERSION, MIGRATIONS
from pantheon.world.errors import (
    ProposalAlreadyExecutedError,
    StaleProposalError,
    StaleWorldStateError,
    WorldDomainError,
)
from pantheon.world.models import (
    ActionProposal,
    CycleRecord,
    DecisionRecord,
    Entity,
    EvaluationRecord,
    ExecutionRecord,
    ResourceState,
    World,
    WorldEvent,
    WorldState,
)


def _sort_dict_keys(value: Any) -> Any:
    """Recursively sort dict keys to guarantee deterministic JSON serialization
    across SQLite round-trips."""
    if isinstance(value, dict):
        return {k: _sort_dict_keys(v) for k, v in sorted(value.items())}
    if isinstance(value, list):
        return [_sort_dict_keys(item) for item in value]
    return value


class SQLiteWorldRepository:
    """Persist structured current state and immutable audit evidence in SQLite."""

    def __init__(self, database: str | Path, *, timeout_seconds: float = 5.0) -> None:
        database_string = str(database)
        self._database_path = database_string
        if database_string != ":memory:":
            Path(database_string).parent.mkdir(parents=True, exist_ok=True)
        self._connection = sqlite3.connect(
            database_string,
            timeout=timeout_seconds,
            isolation_level=None,
        )
        self._connection.row_factory = sqlite3.Row
        self._connection.execute("PRAGMA foreign_keys = ON")
        self._connection.execute("PRAGMA busy_timeout = 5000")
        self._connection.execute("PRAGMA journal_mode = WAL")
        self._migrate()

    def close(self) -> None:
        """Close the underlying connection."""
        self._connection.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Serialize writers and roll back every statement when any step fails."""
        if self._connection.in_transaction:
            raise RuntimeError("nested transactions are not supported by this repository")
        self._connection.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self._connection.rollback()
            raise
        try:
            self._connection.commit()
        except BaseException:
            self._connection.rollback()
            raise

    @contextmanager
    def read_transaction(self) -> Iterator[None]:
        """Keep every read on one WAL snapshot without blocking a concurrent writer."""
        if self._connection.in_transaction:
            raise RuntimeError("nested transactions are not supported by this repository")
        self._connection.execute("BEGIN DEFERRED")
        try:
            yield
        except BaseException:
            self._connection.rollback()
            raise
        try:
            self._connection.commit()
        except BaseException:
            self._connection.rollback()
            raise

    def create_world(self, world: World, state: WorldState) -> None:
        if world.world_id != state.world_id or world.state_version != state.version:
            raise ValueError("world and initial state are inconsistent")
        self._connection.execute(
            """
            INSERT INTO worlds (
                world_id, name, description, created_at, state_version, configuration_json
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                str(world.world_id),
                world.name,
                world.description,
                _datetime(world.created_at),
                world.state_version,
                _json(world.configuration.model_dump(mode="json")),
            ),
        )
        self._connection.execute(
            "INSERT INTO world_states (world_id, cycle, version) VALUES (?, ?, ?)",
            (str(world.world_id), state.cycle, state.version),
        )
        for entity in state.entities.values():
            self._upsert_entity(entity)
        for resource in state.resources.values():
            self._upsert_resource(world.world_id, resource)

    def get_world(self, world_id: UUID) -> World | None:
        row = self._connection.execute(
            "SELECT * FROM worlds WHERE world_id = ?", (str(world_id),)
        ).fetchone()
        return self._world_from_row(row) if row is not None else None

    def list_worlds(self) -> tuple[World, ...]:
        rows = self._connection.execute(
            "SELECT * FROM worlds ORDER BY created_at, world_id"
        ).fetchall()
        return tuple(self._world_from_row(row) for row in rows)

    def get_world_state(self, world_id: UUID) -> WorldState | None:
        state_row = self._connection.execute(
            "SELECT * FROM world_states WHERE world_id = ?", (str(world_id),)
        ).fetchone()
        if state_row is None:
            return None
        entity_rows = self._connection.execute(
            "SELECT * FROM entities WHERE world_id = ? ORDER BY entity_id", (str(world_id),)
        ).fetchall()
        resource_rows = self._connection.execute(
            "SELECT * FROM resources WHERE world_id = ? ORDER BY resource_type",
            (str(world_id),),
        ).fetchall()
        entities = [self._entity_from_row(row) for row in entity_rows]
        resources = [self._resource_from_row(row) for row in resource_rows]
        return WorldState(
            world_id=world_id,
            cycle=state_row["cycle"],
            version=state_row["version"],
            entities={entity.entity_id: entity for entity in entities},
            resources={resource.resource_type: resource for resource in resources},
        )

    def get_entity(self, world_id: UUID, entity_id: UUID) -> Entity | None:
        row = self._connection.execute(
            "SELECT * FROM entities WHERE world_id = ? AND entity_id = ?",
            (str(world_id), str(entity_id)),
        ).fetchone()
        return self._entity_from_row(row) if row is not None else None

    def list_entities(self, world_id: UUID) -> tuple[Entity, ...]:
        rows = self._connection.execute(
            "SELECT * FROM entities WHERE world_id = ? ORDER BY name, entity_id",
            (str(world_id),),
        ).fetchall()
        return tuple(self._entity_from_row(row) for row in rows)

    def add_event(self, event: WorldEvent) -> None:
        self._insert_event(event)

    def list_events(self, world_id: UUID) -> tuple[WorldEvent, ...]:
        rows = self._connection.execute(
            """
            SELECT * FROM world_events
            WHERE world_id = ? ORDER BY recorded_at, rowid
            """,
            (str(world_id),),
        ).fetchall()
        return tuple(self._event_from_row(row) for row in rows)

    def add_proposal(self, proposal: ActionProposal) -> None:
        self._connection.execute(
            """
            INSERT INTO proposals (
                proposal_id, world_id, proposer, description, action_type,
                action_json, base_world_version, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(proposal.proposal_id),
                str(proposal.world_id),
                proposal.proposer,
                proposal.description,
                proposal.action.action_type.value,
                _json(proposal.action.model_dump(mode="json")),
                proposal.base_world_version,
                _datetime(proposal.created_at),
            ),
        )

    def get_proposal(self, proposal_id: UUID) -> ActionProposal | None:
        row = self._connection.execute(
            "SELECT * FROM proposals WHERE proposal_id = ?", (str(proposal_id),)
        ).fetchone()
        return self._proposal_from_row(row) if row is not None else None

    def list_proposals(self, world_id: UUID) -> tuple[ActionProposal, ...]:
        rows = self._connection.execute(
            """
            SELECT * FROM proposals WHERE world_id = ?
            ORDER BY created_at, proposal_id
            """,
            (str(world_id),),
        ).fetchall()
        return tuple(self._proposal_from_row(row) for row in rows)

    def add_evaluation(self, evaluation: EvaluationRecord) -> None:
        self._connection.execute(
            """
            INSERT INTO evaluations (
                evaluation_id, proposal_id, evaluator, result, justification,
                issues_json, evaluated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(evaluation.evaluation_id),
                str(evaluation.proposal_id),
                evaluation.evaluator,
                evaluation.result.value,
                evaluation.justification,
                _json([issue.model_dump(mode="json") for issue in evaluation.issues]),
                _datetime(evaluation.evaluated_at),
            ),
        )

    def get_evaluation(self, evaluation_id: UUID) -> EvaluationRecord | None:
        row = self._connection.execute(
            "SELECT * FROM evaluations WHERE evaluation_id = ?", (str(evaluation_id),)
        ).fetchone()
        return self._evaluation_from_row(row) if row is not None else None

    def list_evaluations_for_proposal(self, proposal_id: UUID) -> tuple[EvaluationRecord, ...]:
        rows = self._connection.execute(
            """
            SELECT * FROM evaluations WHERE proposal_id = ?
            ORDER BY evaluated_at, evaluation_id
            """,
            (str(proposal_id),),
        ).fetchall()
        return tuple(self._evaluation_from_row(row) for row in rows)

    def list_world_evaluations(self, world_id: UUID) -> tuple[EvaluationRecord, ...]:
        rows = self._connection.execute(
            """
            SELECT e.* FROM evaluations AS e
            JOIN proposals AS p ON p.proposal_id = e.proposal_id
            WHERE p.world_id = ? ORDER BY e.evaluated_at, e.evaluation_id
            """,
            (str(world_id),),
        ).fetchall()
        return tuple(self._evaluation_from_row(row) for row in rows)

    def add_decision(self, decision: DecisionRecord) -> None:
        self._connection.execute(
            """
            INSERT INTO decisions (
                decision_id, proposal_id, result, decided_by, evaluation_ids_json,
                reason, decided_at, resulting_world_version, execution_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(decision.decision_id),
                str(decision.proposal_id),
                decision.result.value,
                decision.decided_by,
                _json([str(value) for value in decision.evaluation_ids]),
                decision.reason,
                _datetime(decision.decided_at),
                decision.resulting_world_version,
                _optional_uuid(decision.execution_id),
            ),
        )

    def get_decision(self, decision_id: UUID) -> DecisionRecord | None:
        row = self._connection.execute(
            "SELECT * FROM decisions WHERE decision_id = ?", (str(decision_id),)
        ).fetchone()
        return self._decision_from_row(row) if row is not None else None

    def get_decision_by_proposal(self, proposal_id: UUID) -> DecisionRecord | None:
        row = self._connection.execute(
            "SELECT * FROM decisions WHERE proposal_id = ?", (str(proposal_id),)
        ).fetchone()
        return self._decision_from_row(row) if row is not None else None

    def list_decisions(self, world_id: UUID) -> tuple[DecisionRecord, ...]:
        rows = self._connection.execute(
            """
            SELECT d.* FROM decisions AS d
            JOIN proposals AS p ON p.proposal_id = d.proposal_id
            WHERE p.world_id = ? ORDER BY d.decided_at, d.decision_id
            """,
            (str(world_id),),
        ).fetchall()
        return tuple(self._decision_from_row(row) for row in rows)

    def save_execution(
        self,
        world: World,
        state: WorldState,
        execution: ExecutionRecord,
        decision: DecisionRecord,
    ) -> None:
        previous = execution.previous_state
        expected_version = previous.version
        cursor = self._connection.execute(
            """
            UPDATE worlds SET state_version = ?, configuration_json = ?
            WHERE world_id = ? AND state_version = ?
            """,
            (
                world.state_version,
                _json(world.configuration.model_dump(mode="json")),
                str(world.world_id),
                expected_version,
            ),
        )
        if cursor.rowcount != 1:
            raise StaleProposalError("world changed before the execution could be committed")
        cursor = self._connection.execute(
            """
            UPDATE world_states SET cycle = ?, version = ?
            WHERE world_id = ? AND version = ?
            """,
            (state.cycle, state.version, str(world.world_id), expected_version),
        )
        if cursor.rowcount != 1:
            raise WorldDomainError("current state changed unexpectedly during execution")

        self._sync_entities(previous, state)
        self._sync_resources(previous, state)
        self._connection.execute(
            """
            INSERT INTO executions (
                execution_id, world_id, proposal_id, decision_id,
                previous_state_json, resulting_state_json,
                previous_state_version, resulting_state_version, result, executed_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(execution.execution_id),
                str(execution.world_id),
                str(execution.proposal_id),
                str(execution.decision_id),
                execution.previous_state.model_dump_json(),
                execution.resulting_state.model_dump_json(),
                previous.version,
                state.version,
                execution.result.value,
                _datetime(execution.executed_at),
            ),
        )
        for event in execution.events:
            self._insert_event(event)
        cursor = self._connection.execute(
            """
            UPDATE decisions SET resulting_world_version = ?, execution_id = ?
            WHERE decision_id = ? AND proposal_id = ? AND execution_id IS NULL
            """,
            (
                decision.resulting_world_version,
                _optional_uuid(decision.execution_id),
                str(decision.decision_id),
                str(decision.proposal_id),
            ),
        )
        if cursor.rowcount != 1:
            raise ProposalAlreadyExecutedError("decision was executed by another writer")

    def get_execution(self, execution_id: UUID) -> ExecutionRecord | None:
        row = self._connection.execute(
            "SELECT * FROM executions WHERE execution_id = ?", (str(execution_id),)
        ).fetchone()
        return self._execution_from_row(row) if row is not None else None

    def get_execution_by_proposal(self, proposal_id: UUID) -> ExecutionRecord | None:
        row = self._connection.execute(
            "SELECT * FROM executions WHERE proposal_id = ?", (str(proposal_id),)
        ).fetchone()
        return self._execution_from_row(row) if row is not None else None

    def list_executions(self, world_id: UUID) -> tuple[ExecutionRecord, ...]:
        rows = self._connection.execute(
            """
            SELECT execution_id FROM executions WHERE world_id = ?
            ORDER BY resulting_state_version
            """,
            (str(world_id),),
        ).fetchall()
        executions = (self.get_execution(UUID(row["execution_id"])) for row in rows)
        return tuple(execution for execution in executions if execution is not None)

    def save_cycle(self, world: World, state: WorldState, cycle: CycleRecord) -> None:
        previous = cycle.previous_state
        expected_version = previous.version
        cursor = self._connection.execute(
            """
            UPDATE worlds SET state_version = ?, configuration_json = ?
            WHERE world_id = ? AND state_version = ?
            """,
            (
                world.state_version,
                _json(world.configuration.model_dump(mode="json")),
                str(world.world_id),
                expected_version,
            ),
        )
        if cursor.rowcount != 1:
            raise StaleWorldStateError("world changed before the cycle could be committed")
        cursor = self._connection.execute(
            """
            UPDATE world_states SET cycle = ?, version = ?
            WHERE world_id = ? AND version = ?
            """,
            (state.cycle, state.version, str(world.world_id), expected_version),
        )
        if cursor.rowcount != 1:
            raise WorldDomainError("current state changed unexpectedly during simulation")

        self._sync_entities(previous, state)
        self._sync_resources(previous, state)
        self._connection.execute(
            """
            INSERT INTO simulation_cycles (
                cycle_id, world_id, cycle, engine, seed,
                previous_state_json, resulting_state_json,
                previous_state_version, resulting_state_version, result, executed_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(cycle.cycle_id),
                str(cycle.world_id),
                state.cycle,
                cycle.engine,
                cycle.seed,
                cycle.previous_state.model_dump_json(),
                cycle.resulting_state.model_dump_json(),
                previous.version,
                state.version,
                cycle.result.value,
                _datetime(cycle.executed_at),
            ),
        )
        for event in cycle.events:
            self._insert_event(event)

    def get_cycle(self, world_id: UUID, cycle: int) -> CycleRecord | None:
        row = self._connection.execute(
            "SELECT * FROM simulation_cycles WHERE world_id = ? AND cycle = ?",
            (str(world_id), cycle),
        ).fetchone()
        return self._cycle_from_row(row) if row is not None else None

    def list_cycles(self, world_id: UUID) -> tuple[CycleRecord, ...]:
        rows = self._connection.execute(
            """
            SELECT * FROM simulation_cycles WHERE world_id = ?
            ORDER BY cycle
            """,
            (str(world_id),),
        ).fetchall()
        return tuple(self._cycle_from_row(row) for row in rows)

    def _migrate(self) -> None:
        current_version = self._connection.execute("PRAGMA user_version").fetchone()[0]
        if current_version > LATEST_SCHEMA_VERSION:
            raise RuntimeError("database schema is newer than this application")
        for version, statements in MIGRATIONS.items():
            with self.transaction():
                # Re-read under the write lock: another connection may have migrated already.
                current_version = self._connection.execute("PRAGMA user_version").fetchone()[0]
                if version <= current_version:
                    continue
                for statement in statements:
                    self._connection.execute(statement)
                self._connection.execute(f"PRAGMA user_version = {version}")

    def _sync_entities(self, previous: WorldState, current: WorldState) -> None:
        removed = set(previous.entities) - set(current.entities)
        for entity_id in removed:
            self._connection.execute(
                "DELETE FROM entities WHERE world_id = ? AND entity_id = ?",
                (str(current.world_id), str(entity_id)),
            )
        for entity in current.entities.values():
            self._upsert_entity(entity)

    def _sync_resources(self, previous: WorldState, current: WorldState) -> None:
        removed = set(previous.resources) - set(current.resources)
        for resource_type in removed:
            self._connection.execute(
                "DELETE FROM resources WHERE world_id = ? AND resource_type = ?",
                (str(current.world_id), resource_type),
            )
        for resource in current.resources.values():
            self._upsert_resource(current.world_id, resource)

    def _upsert_entity(self, entity: Entity) -> None:
        cursor = self._connection.execute(
            """
            INSERT INTO entities (
                entity_id, world_id, category, kind, name, attributes_json,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(entity_id) DO UPDATE SET
                category = excluded.category,
                kind = excluded.kind,
                name = excluded.name,
                attributes_json = excluded.attributes_json,
                updated_at = excluded.updated_at
            WHERE entities.world_id = excluded.world_id
            """,
            (
                str(entity.entity_id),
                str(entity.world_id),
                entity.category.value,
                entity.kind,
                entity.name,
                _json(_sort_dict_keys(entity.model_dump(mode="json")["attributes"])),
                _datetime(entity.created_at),
                _datetime(entity.updated_at),
            ),
        )
        if cursor.rowcount != 1:
            raise WorldDomainError("entity identifier is already used by another world")

    def _upsert_resource(self, world_id: UUID, resource: ResourceState) -> None:
        self._connection.execute(
            """
            INSERT INTO resources (world_id, resource_type, quantity, unit, attributes_json)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(world_id, resource_type) DO UPDATE SET
                quantity = excluded.quantity,
                unit = excluded.unit,
                attributes_json = excluded.attributes_json
            """,
            (
                str(world_id),
                resource.resource_type,
                str(resource.quantity),
                resource.unit,
                _json(resource.model_dump(mode="json")["attributes"]),
            ),
        )

    def _insert_event(self, event: WorldEvent) -> None:
        self._connection.execute(
            """
            INSERT INTO world_events (
                event_id, world_id, cycle, event_type, entity_ids_json, data_json,
                recorded_at, proposal_id, execution_id, cycle_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(event.event_id),
                str(event.world_id),
                event.cycle,
                event.event_type,
                _json([str(value) for value in event.entity_ids]),
                _json(event.model_dump(mode="json")["data"]),
                _datetime(event.recorded_at),
                _optional_uuid(event.proposal_id),
                _optional_uuid(event.execution_id),
                _optional_uuid(event.cycle_id),
            ),
        )

    @staticmethod
    def _world_from_row(row: sqlite3.Row) -> World:
        return World.model_validate(
            {
                "world_id": row["world_id"],
                "name": row["name"],
                "description": row["description"],
                "created_at": row["created_at"],
                "state_version": row["state_version"],
                "configuration": _load_json(row["configuration_json"]),
            }
        )

    @staticmethod
    def _entity_from_row(row: sqlite3.Row) -> Entity:
        return Entity.model_validate(
            {
                "entity_id": row["entity_id"],
                "world_id": row["world_id"],
                "category": row["category"],
                "kind": row["kind"],
                "name": row["name"],
                "attributes": _load_json(row["attributes_json"]),
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
            }
        )

    @staticmethod
    def _resource_from_row(row: sqlite3.Row) -> ResourceState:
        return ResourceState.model_validate(
            {
                "resource_type": row["resource_type"],
                "quantity": row["quantity"],
                "unit": row["unit"],
                "attributes": _load_json(row["attributes_json"]),
            }
        )

    @staticmethod
    def _event_from_row(row: sqlite3.Row) -> WorldEvent:
        return WorldEvent.model_validate(
            {
                "event_id": row["event_id"],
                "world_id": row["world_id"],
                "cycle": row["cycle"],
                "event_type": row["event_type"],
                "entity_ids": _load_json(row["entity_ids_json"]),
                "data": _load_json(row["data_json"]),
                "recorded_at": row["recorded_at"],
                "proposal_id": row["proposal_id"],
                "execution_id": row["execution_id"],
                "cycle_id": row["cycle_id"],
            }
        )

    @staticmethod
    def _proposal_from_row(row: sqlite3.Row) -> ActionProposal:
        return ActionProposal.model_validate(
            {
                "proposal_id": row["proposal_id"],
                "world_id": row["world_id"],
                "proposer": row["proposer"],
                "description": row["description"],
                "action": _load_json(row["action_json"]),
                "base_world_version": row["base_world_version"],
                "created_at": row["created_at"],
            }
        )

    @staticmethod
    def _evaluation_from_row(row: sqlite3.Row) -> EvaluationRecord:
        return EvaluationRecord.model_validate(
            {
                "evaluation_id": row["evaluation_id"],
                "proposal_id": row["proposal_id"],
                "evaluator": row["evaluator"],
                "result": row["result"],
                "justification": row["justification"],
                "issues": _load_json(row["issues_json"]),
                "evaluated_at": row["evaluated_at"],
            }
        )

    @staticmethod
    def _decision_from_row(row: sqlite3.Row) -> DecisionRecord:
        return DecisionRecord.model_validate(
            {
                "decision_id": row["decision_id"],
                "proposal_id": row["proposal_id"],
                "result": row["result"],
                "decided_by": row["decided_by"],
                "evaluation_ids": _load_json(row["evaluation_ids_json"]),
                "reason": row["reason"],
                "decided_at": row["decided_at"],
                "resulting_world_version": row["resulting_world_version"],
                "execution_id": row["execution_id"],
            }
        )

    def _execution_from_row(self, row: sqlite3.Row) -> ExecutionRecord:
        event_rows = self._connection.execute(
            """
            SELECT * FROM world_events WHERE execution_id = ?
            ORDER BY recorded_at, rowid
            """,
            (row["execution_id"],),
        ).fetchall()
        return ExecutionRecord.model_validate(
            {
                "execution_id": row["execution_id"],
                "world_id": row["world_id"],
                "proposal_id": row["proposal_id"],
                "decision_id": row["decision_id"],
                "previous_state": WorldState.model_validate_json(row["previous_state_json"]),
                "resulting_state": WorldState.model_validate_json(row["resulting_state_json"]),
                "events": [self._event_from_row(event) for event in event_rows],
                "result": row["result"],
                "executed_at": row["executed_at"],
            }
        )

    def _cycle_from_row(self, row: sqlite3.Row) -> CycleRecord:
        event_rows = self._connection.execute(
            """
            SELECT * FROM world_events WHERE cycle_id = ?
            ORDER BY recorded_at, rowid
            """,
            (row["cycle_id"],),
        ).fetchall()
        return CycleRecord.model_validate(
            {
                "cycle_id": row["cycle_id"],
                "world_id": row["world_id"],
                "engine": row["engine"],
                "seed": row["seed"],
                "previous_state": WorldState.model_validate_json(row["previous_state_json"]),
                "resulting_state": WorldState.model_validate_json(row["resulting_state_json"]),
                "events": [self._event_from_row(event) for event in event_rows],
                "result": row["result"],
                "executed_at": row["executed_at"],
            }
        )


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def _load_json(value: str) -> JsonValue:
    return cast(JsonValue, json.loads(value))


def _datetime(value: datetime) -> str:
    return value.isoformat()


def _optional_uuid(value: UUID | None) -> str | None:
    return str(value) if value is not None else None
