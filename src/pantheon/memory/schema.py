"""Versioned SQLite schema for the world repository; no ORM is required."""

MIGRATIONS: dict[int, tuple[str, ...]] = {
    1: (
        """
        CREATE TABLE worlds (
            world_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            description TEXT,
            created_at TEXT NOT NULL,
            state_version INTEGER NOT NULL CHECK (state_version >= 0),
            configuration_json TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE world_states (
            world_id TEXT PRIMARY KEY REFERENCES worlds(world_id) ON DELETE CASCADE,
            cycle INTEGER NOT NULL CHECK (cycle >= 0),
            version INTEGER NOT NULL CHECK (version >= 0)
        )
        """,
        """
        CREATE TABLE entities (
            entity_id TEXT PRIMARY KEY,
            world_id TEXT NOT NULL REFERENCES worlds(world_id) ON DELETE CASCADE,
            category TEXT NOT NULL,
            kind TEXT NOT NULL,
            name TEXT NOT NULL,
            attributes_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE resources (
            world_id TEXT NOT NULL REFERENCES worlds(world_id) ON DELETE CASCADE,
            resource_type TEXT NOT NULL,
            quantity TEXT NOT NULL,
            unit TEXT NOT NULL,
            attributes_json TEXT NOT NULL,
            PRIMARY KEY (world_id, resource_type)
        )
        """,
        """
        CREATE TABLE proposals (
            proposal_id TEXT PRIMARY KEY,
            world_id TEXT NOT NULL REFERENCES worlds(world_id) ON DELETE RESTRICT,
            proposer TEXT NOT NULL,
            description TEXT NOT NULL,
            action_type TEXT NOT NULL,
            action_json TEXT NOT NULL,
            base_world_version INTEGER NOT NULL CHECK (base_world_version >= 0),
            created_at TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE evaluations (
            evaluation_id TEXT PRIMARY KEY,
            proposal_id TEXT NOT NULL REFERENCES proposals(proposal_id) ON DELETE RESTRICT,
            evaluator TEXT NOT NULL,
            result TEXT NOT NULL,
            justification TEXT NOT NULL,
            issues_json TEXT NOT NULL,
            evaluated_at TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE decisions (
            decision_id TEXT PRIMARY KEY,
            proposal_id TEXT NOT NULL UNIQUE
                REFERENCES proposals(proposal_id) ON DELETE RESTRICT,
            result TEXT NOT NULL,
            decided_by TEXT NOT NULL,
            evaluation_ids_json TEXT NOT NULL,
            reason TEXT NOT NULL,
            decided_at TEXT NOT NULL,
            resulting_world_version INTEGER,
            execution_id TEXT REFERENCES executions(execution_id) ON DELETE RESTRICT
        )
        """,
        """
        CREATE TABLE executions (
            execution_id TEXT PRIMARY KEY,
            world_id TEXT NOT NULL REFERENCES worlds(world_id) ON DELETE RESTRICT,
            proposal_id TEXT NOT NULL UNIQUE
                REFERENCES proposals(proposal_id) ON DELETE RESTRICT,
            decision_id TEXT NOT NULL UNIQUE
                REFERENCES decisions(decision_id) ON DELETE RESTRICT,
            previous_state_json TEXT NOT NULL,
            resulting_state_json TEXT NOT NULL,
            previous_state_version INTEGER NOT NULL,
            resulting_state_version INTEGER NOT NULL,
            result TEXT NOT NULL,
            executed_at TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE world_events (
            event_id TEXT PRIMARY KEY,
            world_id TEXT NOT NULL REFERENCES worlds(world_id) ON DELETE RESTRICT,
            cycle INTEGER NOT NULL CHECK (cycle >= 0),
            event_type TEXT NOT NULL,
            entity_ids_json TEXT NOT NULL,
            data_json TEXT NOT NULL,
            recorded_at TEXT NOT NULL,
            proposal_id TEXT REFERENCES proposals(proposal_id) ON DELETE RESTRICT,
            execution_id TEXT REFERENCES executions(execution_id) ON DELETE RESTRICT
        )
        """,
        "CREATE INDEX idx_entities_world ON entities(world_id, name, entity_id)",
        "CREATE INDEX idx_proposals_world ON proposals(world_id, created_at, proposal_id)",
        "CREATE INDEX idx_evaluations_proposal ON evaluations(proposal_id, evaluated_at)",
        "CREATE INDEX idx_decisions_world ON decisions(decided_at, decision_id)",
        "CREATE INDEX idx_executions_world ON executions(world_id, executed_at, execution_id)",
        "CREATE INDEX idx_events_world ON world_events(world_id, recorded_at, event_id)",
        "CREATE INDEX idx_events_execution ON world_events(execution_id, recorded_at, event_id)",
    ),
    2: (
        """
        CREATE TABLE simulation_cycles (
            cycle_id TEXT PRIMARY KEY,
            world_id TEXT NOT NULL REFERENCES worlds(world_id) ON DELETE RESTRICT,
            cycle INTEGER NOT NULL CHECK (cycle >= 0),
            engine TEXT NOT NULL,
            seed INTEGER NOT NULL,
            previous_state_json TEXT NOT NULL,
            resulting_state_json TEXT NOT NULL,
            previous_state_version INTEGER NOT NULL,
            resulting_state_version INTEGER NOT NULL,
            result TEXT NOT NULL,
            executed_at TEXT NOT NULL,
            UNIQUE (world_id, cycle)
        )
        """,
        """
        ALTER TABLE world_events
        ADD COLUMN cycle_id TEXT REFERENCES simulation_cycles(cycle_id) ON DELETE RESTRICT
        """,
        "CREATE INDEX idx_cycles_world ON simulation_cycles(world_id, cycle)",
        "CREATE INDEX idx_events_cycle ON world_events(cycle_id, recorded_at, event_id)",
    ),
}

LATEST_SCHEMA_VERSION = max(MIGRATIONS)
