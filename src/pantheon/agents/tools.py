"""Read-only tools for Kami agents to query world state without mutating it."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from uuid import UUID

from pantheon.memory.sqlite import SQLiteWorldRepository
from pantheon.simulation.models import SimulationScenario
from pantheon.simulation.values import integer, number, text
from pantheon.world.actions import (
    CreateEntityAction,
    DeleteEntityAction,
    UpdateEntityAttributesAction,
)
from pantheon.world.immutable import thaw_value
from pantheon.world.models import Entity


def get_world_overview(world_id: UUID, repository: SQLiteWorldRepository) -> dict[str, Any]:
    """Return a lightweight overview of a world: cycle, version, resources, regions."""
    with repository.read_transaction():
        state = repository.get_world_state(world_id)
        if state is None:
            raise ValueError(f"world state not found for {world_id}")

        regions: list[dict[str, Any]] = []
        for entity in state.entities.values():
            if entity.kind != "region":
                continue
            attributes = entity.attributes
            regions.append(
                {
                    "region_id": text(attributes.get("region_id")),
                    "name": entity.name,
                    "vegetation": number(attributes.get("vegetation")),
                    "water": number(attributes.get("water")),
                    "wildlife": integer(attributes.get("wildlife")),
                    "terrain": text(attributes.get("terrain")),
                }
            )

        # Build species status from current populations. Plants use biomass
        # instead of count (a plant with 0 count but 2415 biomass is active,
        # not extinct). Individuals (Paso 5A) se cuentan como 1 cada uno.
        species_status: list[dict[str, Any]] = []
        seen_species: set[str] = set()
        for entity in state.entities.values():
            if entity.kind == "population":
                species_id = text(entity.attributes.get("species_id"))
                if not species_id or species_id in seen_species:
                    continue
                seen_species.add(species_id)
                species_kind = text(entity.attributes.get("species_kind"))
                count = integer(entity.attributes.get("count"))
                biomass = number(entity.attributes.get("biomass"))
                if species_kind == "plant":
                    # For plants, biomass is the meaningful quantity.
                    effective_count = round(biomass)
                    if biomass <= 0:
                        status = "extinct"
                    elif biomass <= 2:
                        status = "critical"
                    else:
                        status = "active"
                else:
                    effective_count = count
                    if count <= 0:
                        status = "extinct"
                    elif count <= 2:
                        status = "critical"
                    else:
                        status = "active"
                species_status.append(
                    {
                        "species_id": species_id,
                        "species_kind": species_kind,
                        "count": effective_count,
                        "biomass": biomass,
                        "status": status,
                    }
                )
            elif entity.kind == "individual":
                species_id = text(entity.attributes.get("species_id"))
                if not species_id or species_id in seen_species:
                    continue
                seen_species.add(species_id)
                species_kind = text(entity.attributes.get("species_kind"))
                # Contar individuos de esta especie en todo el mundo
                count = _species_count_at_state(state.entities, species_id)
                if count <= 0:
                    status = "extinct"
                elif count <= 2:
                    status = "critical"
                else:
                    status = "active"
                species_status.append(
                    {
                        "species_id": species_id,
                        "species_kind": species_kind,
                        "count": count,
                        "biomass": 0.0,
                        "status": status,
                    }
                )

        # Lista explícita de especies registradas en la configuración del mundo
        # (incluye aquellas con población 0 / extintas localmente). Los Kamis
        # deben usar introduce_population (no create_species) para especies que
        # ya aparecen aquí, incluso si su población actual es 0.
        registered_species: list[dict[str, Any]] = []
        world = repository.get_world(world_id)
        if world is not None:
            scenario_raw = world.configuration.settings.get("simulation")
            if isinstance(scenario_raw, Mapping):
                try:
                    scenario = SimulationScenario.model_validate(thaw_value(scenario_raw))
                    for species in scenario.species:
                        registered_species.append(
                            {
                                "species_id": species.species_id,
                                "species_kind": species.kind.value,
                                "reproduction_rate": species.reproduction_rate,
                                "mortality_rate": species.mortality_rate,
                                "food_requirement": species.food_requirement,
                                "behavior_profile": species.behavior_profile,
                            }
                        )
                except Exception:
                    # Si la configuración no es válida, dejamos registered_species vacío.
                    pass

        # Add ecological trends from history
        trends = _get_ecological_trends(world_id, repository, lookback_cycles=20)

        return {
            "world_id": str(world_id),
            "cycle": state.cycle,
            "version": state.version,
            "resources": {
                resource_type: {
                    "quantity": float(resource.quantity),
                    "unit": resource.unit,
                }
                for resource_type, resource in state.resources.items()
            },
            "regions": regions,
            "entity_count": len(state.entities),
            "species_status": species_status,
            "registered_species": registered_species,
            "ecological_trends": trends,
        }


def get_region_details(
    world_id: UUID, region_id: str, repository: SQLiteWorldRepository
) -> dict[str, Any]:
    """Return detailed information about a single region."""
    with repository.read_transaction():
        state = repository.get_world_state(world_id)
        if state is None:
            raise ValueError(f"world state not found for {world_id}")

        region_entity: Entity | None = None
        for entity in state.entities.values():
            if entity.kind == "region" and text(entity.attributes.get("region_id")) == region_id:
                region_entity = entity
                break

        if region_entity is None:
            raise ValueError(f"region {region_id} not found in world {world_id}")

        attributes = region_entity.attributes
        populations: list[dict[str, Any]] = []
        individuals: list[dict[str, Any]] = []
        for entity in state.entities.values():
            if text(entity.attributes.get("region_id")) != region_id:
                continue
            if entity.kind == "population":
                populations.append(
                    {
                        "entity_id": str(entity.entity_id),
                        "species_id": text(entity.attributes.get("species_id")),
                        "species_kind": text(entity.attributes.get("species_kind")),
                        "count": integer(entity.attributes.get("count")),
                        "biomass": number(entity.attributes.get("biomass")),
                        "energy": number(entity.attributes.get("energy")),
                    }
                )
            elif entity.kind == "individual":
                individuals.append(
                    {
                        "entity_id": str(entity.entity_id),
                        "species_id": text(entity.attributes.get("species_id")),
                        "age": integer(entity.attributes.get("age")),
                        "energy": number(entity.attributes.get("energy")),
                    }
                )

        return {
            "region_id": region_id,
            "name": region_entity.name,
            "terrain": text(attributes.get("terrain")),
            "vegetation": number(attributes.get("vegetation")),
            "water": number(attributes.get("water")),
            "water_capacity": number(attributes.get("water_capacity")),
            "plant_capacity": number(attributes.get("plant_capacity")),
            "wildlife": integer(attributes.get("wildlife")),
            "populations": populations,
            "individuals": individuals,
        }


def get_recent_events(
    world_id: UUID, repository: SQLiteWorldRepository, limit: int = 15
) -> list[dict[str, Any]]:
    """Return the most recent non-trivial events for a world."""
    with repository.read_transaction():
        events = repository.list_events(world_id)

    trivial = {"cycle.completed"}
    filtered: list[dict[str, Any]] = []
    for event in events:
        if event.event_type in trivial:
            continue
        filtered.append(
            {
                "event_id": str(event.event_id),
                "cycle": event.cycle,
                "event_type": event.event_type,
                "recorded_at": event.recorded_at.isoformat(),
                "entity_ids": [str(e) for e in event.entity_ids],
                "data": dict(event.data),
            }
        )

    return filtered[-limit:]


def _state_from_world_state(
    state: Any,
) -> dict[str, Any]:
    """Extract a lightweight summary from a WorldState object."""
    return {
        "cycle": state.cycle,
        "version": state.version,
        "entities": state.entities,
        "resources": state.resources,
    }


def _species_count_at_state(entities: Mapping[UUID, Entity], species_id: str) -> int:
    """Return total count (animals) or effective count (plants via biomass) for a species.

    Cuenta tanto entidades population como individual para especies animales.
    """
    total = 0
    for entity in entities.values():
        if entity.kind == "population":
            if text(entity.attributes.get("species_id")) != species_id:
                continue
            species_kind = text(entity.attributes.get("species_kind"))
            if species_kind == "plant":
                total += round(number(entity.attributes.get("biomass")))
            else:
                total += integer(entity.attributes.get("count"))
        elif entity.kind == "individual":
            if text(entity.attributes.get("species_id")) != species_id:
                continue
            total += 1
    return total


def _vegetation_at_state(entities: dict[UUID, Entity]) -> float:
    """Return total vegetation biomass across all plant populations."""
    total = 0.0
    for entity in entities.values():
        if entity.kind != "population":
            continue
        if text(entity.attributes.get("species_kind")) == "plant":
            total += number(entity.attributes.get("biomass"))
    return total


def _water_at_state(entities: dict[UUID, Entity]) -> float:
    """Return total water across all regions."""
    total = 0.0
    for entity in entities.values():
        if entity.kind != "region":
            continue
        total += number(entity.attributes.get("water"))
    return total


def _wildlife_at_state(entities: dict[UUID, Entity]) -> int:
    """Return total wildlife count (animals + individuals) across all regions."""
    total = 0
    for entity in entities.values():
        if entity.kind == "population":
            if text(entity.attributes.get("species_kind")) != "plant":
                total += integer(entity.attributes.get("count"))
        elif entity.kind == "individual":
            total += 1
    return total


def _get_cycle_states(
    repository: SQLiteWorldRepository, world_id: UUID, last_n: int = 20
) -> list[dict[str, Any]]:
    """Return the last N cycle states for trend analysis."""
    cycles = repository.list_cycles(world_id)
    if not cycles:
        return []
    recent = list(cycles)[-last_n:]
    states: list[dict[str, Any]] = []
    for cycle_record in recent:
        rs = cycle_record.resulting_state
        states.append(
            {
                "cycle": rs.cycle,
                "version": rs.version,
                "entities": rs.entities,
                "resources": rs.resources,
            }
        )
    return states


def _classify_trend(values: list[float]) -> str:
    """Classify a time series of values into growing, stable, declining, or collapsing."""
    if len(values) < 3:
        return "stable"
    first_half = values[: len(values) // 2]
    second_half = values[len(values) // 2 :]
    avg_first = sum(first_half) / len(first_half)
    avg_second = sum(second_half) / len(second_half)
    if avg_first == 0:
        return "stable" if avg_second == 0 else "growing"
    change_pct = (avg_second - avg_first) / avg_first
    if change_pct > 0.1:
        return "growing"
    if change_pct < -0.1:
        if change_pct < -0.5:
            return "collapsing"
        return "declining"
    return "stable"


def _get_ecological_trends(
    world_id: UUID, repository: SQLiteWorldRepository, lookback_cycles: int = 20
) -> dict[str, Any]:
    """Analyze recent ecological trends to help Kamis make informed decisions.

    Returns per-species trend (growing/stable/declining/collapsing), regional
    trophic pressure (overgrazing/predator_shortage/balanced), and recent
    causes of death (starvation/predation/natural).
    """
    states = _get_cycle_states(repository, world_id, lookback_cycles)
    if len(states) < 2:
        return {
            "species_trends": {},
            "regional_pressure": {},
            "mortality_causes": {},
        }

    species_ids: set[str] = set()
    for state_entry in states:
        for entity in state_entry["entities"].values():
            if entity.kind == "population":
                sid = text(entity.attributes.get("species_id"))
                if sid:
                    species_ids.add(sid)

    species_trends: dict[str, Any] = {}
    for sid in species_ids:
        counts_over_time: list[float] = []
        for state_entry in states:
            cnt = _species_count_at_state(state_entry["entities"], sid)
            counts_over_time.append(float(cnt))
        trend = _classify_trend(counts_over_time)
        species_trends[sid] = {
            "trend": trend,
            "current_count": counts_over_time[-1] if counts_over_time else 0,
            "initial_count": counts_over_time[0] if counts_over_time else 0,
            "change": counts_over_time[-1] - counts_over_time[0]
            if len(counts_over_time) >= 2
            else 0,
        }

    regional_pressure: dict[str, Any] = {}
    if states:
        for state_entry in states:
            for entity in state_entry["entities"].values():
                if entity.kind != "region":
                    continue
                region_id = text(entity.attributes.get("region_id", ""))
                herbivore_count = 0
                vegetation_biomass = 0.0
                for e in state_entry["entities"].values():
                    if e.kind != "population":
                        continue
                    if text(e.attributes.get("region_id")) != region_id:
                        continue
                    sk = text(e.attributes.get("species_kind"))
                    if sk == "herbivore":
                        herbivore_count += int(e.attributes.get("count", 0))
                    elif sk == "plant":
                        vegetation_biomass += number(e.attributes.get("biomass", 0))
                if herbivore_count > 0 and vegetation_biomass > 0:
                    ratio = herbivore_count / max(vegetation_biomass, 1.0)
                    if ratio > 0.1:
                        risk = "overgrazing"
                    elif ratio < 0.01:
                        risk = "underutilized"
                    else:
                        risk = "balanced"
                elif herbivore_count > 0 and vegetation_biomass <= 0:
                    risk = "starvation_risk"
                elif herbivore_count == 0:
                    risk = "no_herbivores"
                else:
                    risk = "balanced"
                regional_pressure[region_id] = {
                    "risk": risk,
                    "herbivore_count": herbivore_count,
                    "vegetation_biomass": vegetation_biomass,
                }

    mortality_causes: dict[str, int] = {
        "starvation": 0,
        "predation": 0,
        "natural": 0,
        "old_age": 0,
    }
    # Called from within get_world_overview's read_transaction, so no nested
    # transaction here (the repository forbids them).
    events = repository.list_events(world_id)
    recent_events = [e for e in events if e.event_type == "population.deaths"]
    for event in recent_events[-30:]:
        data = event.data
        if not isinstance(data, dict):
            continue
        for cause in ("starvation", "predation", "natural", "old_age"):
            if data.get(cause):
                mortality_causes[cause] = mortality_causes.get(cause, 0) + int(data[cause])

    # behavior_breakdown: cuántos individuos están en cada behavior_state (estado actual).
    behavior_breakdown: dict[str, int] = {
        "seek_water": 0,
        "graze": 0,
        "hunt_prey": 0,
        "flee_predator": 0,
        "rest": 0,
        "wander": 0,
    }
    if states:
        last_entities = states[-1]["entities"]
        for entity in last_entities.values():
            if entity.kind == "individual":
                bs = text(entity.attributes.get("behavior_state", "wander"))
                if bs in behavior_breakdown:
                    behavior_breakdown[bs] += 1
                else:
                    behavior_breakdown[bs] = 1

    return {
        "species_trends": species_trends,
        "regional_pressure": regional_pressure,
        "mortality_causes": mortality_causes,
        "behavior_breakdown": behavior_breakdown,
    }


def get_governance_history(
    world_id: UUID, repository: SQLiteWorldRepository, limit: int = 5
) -> dict[str, Any]:
    """Return the last executed governance interventions with ecological impact deltas.

    For each intervention, calculates the ecological delta:
    - species population count before vs. after execution
    - vegetation/water/wildlife before vs. after execution
    """
    with repository.read_transaction():
        proposals = repository.list_proposals(world_id)
        evaluations_by_proposal: dict[UUID, list[Any]] = {}
        decisions_by_proposal: dict[UUID, Any] = {}
        executions_by_proposal: dict[UUID, Any] = {}
        for e in repository.list_world_evaluations(world_id):
            evaluations_by_proposal.setdefault(e.proposal_id, []).append(e)
        for d in repository.list_decisions(world_id):
            decisions_by_proposal[d.proposal_id] = d
        for ex in repository.list_executions(world_id):
            executions_by_proposal[ex.proposal_id] = ex

    # Sort proposals by creation time descending, take last `limit` executed/rejected.
    relevant_proposals = [
        p
        for p in proposals
        if p.proposal_id in decisions_by_proposal or p.proposal_id in executions_by_proposal
    ]
    relevant_proposals.sort(key=lambda p: p.created_at, reverse=True)
    relevant_proposals = relevant_proposals[:limit]

    interventions: list[dict[str, Any]] = []
    for proposal in relevant_proposals:
        decision = decisions_by_proposal.get(proposal.proposal_id)
        execution = executions_by_proposal.get(proposal.proposal_id)
        evals = evaluations_by_proposal.get(proposal.proposal_id, [])

        # version_at_execution is taken from execution.resulting_state.version below.

        # Extract key parameters from the proposal action.
        action = proposal.action
        action_type = action.action_type.value
        key_params: dict[str, Any] = {}
        if isinstance(action, CreateEntityAction):
            key_params = {
                "species_id": action.entity.attributes.get("species_id"),
                "region_id": action.entity.attributes.get("region_id"),
                "count": action.entity.attributes.get("count"),
                "category": action.entity.category.value,
            }
        elif isinstance(action, UpdateEntityAttributesAction):
            key_params = {
                "entity_id": str(action.entity_id),
                "changes": dict(action.changes),
            }
        elif isinstance(action, DeleteEntityAction):
            key_params = {"entity_id": str(action.entity_id)}

        # Build intervention record with ecological delta.
        intervention: dict[str, Any] = {
            "proposal_id": str(proposal.proposal_id),
            "proposer": proposal.proposer,
            "action_type": action_type,
            "description": proposal.description,
            "base_world_version": proposal.base_world_version,
            "version_at_execution": (execution.resulting_state.version if execution else None),
            "key_parameters": key_params,
            "evaluations": [
                {
                    "evaluator": e.evaluator,
                    "result": e.result.value,
                    "justification": e.justification,
                }
                for e in evals
            ],
            "decision_result": decision.result.value if decision else None,
            "decision_reason": decision.reason if decision else None,
            "executed": execution is not None,
            "ecological_delta": None,
        }

        # Calculate delta if we have both states from the execution record.
        if execution is not None:
            entities_before = execution.previous_state.entities
            entities_after = execution.resulting_state.entities
            resources_before = execution.previous_state.resources
            resources_after = execution.resulting_state.resources

            delta: dict[str, Any] = {}

            # Species population delta for each species mentioned in key_params.
            species_id = key_params.get("species_id")
            if species_id:
                count_before = _species_count_at_state(entities_before, species_id)
                count_after = _species_count_at_state(entities_after, species_id)
                delta["species_population"] = {
                    "species_id": species_id,
                    "before": count_before,
                    "after": count_after,
                    "change": count_after - count_before,
                }

            # Resource deltas (ResourceState.quantity is Decimal).
            _veg_before = resources_before.get("vegetation")
            _veg_after = resources_after.get("vegetation")
            delta["vegetation"] = {
                "before": float(_veg_before.quantity) if _veg_before else 0.0,
                "after": float(_veg_after.quantity) if _veg_after else 0.0,
            }
            _water_before = resources_before.get("water")
            _water_after = resources_after.get("water")
            delta["water"] = {
                "before": float(_water_before.quantity) if _water_before else 0.0,
                "after": float(_water_after.quantity) if _water_after else 0.0,
            }
            delta["wildlife"] = {
                "before": _wildlife_at_state(entities_before),
                "after": _wildlife_at_state(entities_after),
            }

            # Calculate accumulated delta from execution state to current world state
            # (shows long-term impact of the intervention).
            state_at_execution = {
                "cycle": execution.resulting_state.cycle,
                "version": execution.resulting_state.version,
                "entities": entities_after,
                "resources": resources_after,
            }
            current_state = repository.get_world_state(world_id)
            if current_state is not None:
                delta["accumulated_delta"] = {
                    "cycle_at_execution": state_at_execution["cycle"],
                    "current_cycle": current_state.cycle,
                    "cycles_elapsed": current_state.cycle - state_at_execution["cycle"],
                }
                if species_id:
                    count_at_execution = _species_count_at_state(entities_after, species_id)
                    count_current = _species_count_at_state(
                        dict(current_state.entities), species_id
                    )
                    delta["species_population"]["accumulated_change"] = (
                        count_current - count_at_execution
                    )
                    delta["species_population"]["current_count"] = count_current
                delta["accumulated_vegetation"] = {
                    "before": float(_veg_after.quantity) if _veg_after else 0.0,
                    "after": float(
                        current_state.resources.get(
                            "vegetation", type("obj", (), {"quantity": 0})()
                        ).quantity
                    )
                    if current_state.resources.get("vegetation")
                    else 0.0,
                }
                delta["accumulated_water"] = {
                    "before": float(_water_after.quantity) if _water_after else 0.0,
                    "after": float(
                        current_state.resources.get(
                            "water", type("obj", (), {"quantity": 0})()
                        ).quantity
                    )
                    if current_state.resources.get("water")
                    else 0.0,
                }
                delta["accumulated_wildlife"] = {
                    "before": _wildlife_at_state(entities_after),
                    "after": _wildlife_at_state(dict(current_state.entities)),
                }

            intervention["ecological_delta"] = delta

        interventions.append(intervention)

    return {
        "interventions": interventions,
        "total_interventions": len(interventions),
    }


__all__ = [
    "get_governance_history",
    "get_recent_events",
    "get_region_details",
    "get_world_overview",
]
