"""State-derived ecological measurements shared by the engine and the bridge."""

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID

from pantheon.simulation.models import (
    CycleStatistics,
    SimulationScenario,
    SpeciesKind,
    SpeciesStatistics,
)
from pantheon.simulation.values import integer, number, text
from pantheon.world.models import Entity, ResourceState, WorldState


@dataclass(frozen=True, slots=True)
class EcologyTotals:
    """Canonical regional and global totals derived from the same entity collection."""

    vegetation_by_region: Mapping[str, float]
    wildlife_by_region: Mapping[str, int]
    water_by_region: Mapping[str, float]
    total_vegetation: float
    total_water: float
    total_wildlife: int


def compute_ecology_totals(entities: Mapping[UUID, Entity]) -> EcologyTotals:
    """Aggregate ecology once so regional attributes, resources, and statistics cannot drift."""
    vegetation: dict[str, float] = {}
    wildlife: dict[str, int] = {}
    water: dict[str, float] = {}

    # Primera pasada: contar individuos vivos por (species_id, region_id)
    individuals_by_species_region: dict[tuple[str, str], int] = {}
    for entity in entities.values():
        if entity.kind != "individual":
            continue
        attributes = entity.attributes
        region_id = text(attributes.get("region_id"))
        species_id = text(attributes.get("species_id"))
        if not region_id or not species_id:
            continue
        key = (species_id, region_id)
        individuals_by_species_region[key] = individuals_by_species_region.get(key, 0) + 1

    # Segunda pasada: acumular vegetación, agua y fauna
    for entity in entities.values():
        attributes = entity.attributes
        region_id = text(attributes.get("region_id"))
        if not region_id:
            continue
        if entity.kind == "region":
            water[region_id] = round(number(attributes.get("water")), 6)
        elif entity.kind == "population":
            if text(attributes.get("species_kind")) == SpeciesKind.PLANT.value:
                vegetation[region_id] = vegetation.get(region_id, 0.0) + number(
                    attributes.get("biomass")
                )
            else:
                # Fauna animal: usar conteo de individuos si existen, si no usar count de población
                species_id = text(attributes.get("species_id"))
                key = (species_id, region_id)
                if key in individuals_by_species_region:
                    # Ya contado vía individuos; saltar para no duplicar
                    continue
                wildlife[region_id] = wildlife.get(region_id, 0) + integer(attributes.get("count"))
        elif entity.kind == "individual":
            wildlife[region_id] = wildlife.get(region_id, 0) + 1

    vegetation_by_region = {
        region_id: round(vegetation[region_id], 6) for region_id in sorted(vegetation)
    }
    wildlife_by_region = {region_id: wildlife[region_id] for region_id in sorted(wildlife)}
    water_by_region = {region_id: water[region_id] for region_id in sorted(water)}
    return EcologyTotals(
        vegetation_by_region=vegetation_by_region,
        wildlife_by_region=wildlife_by_region,
        water_by_region=water_by_region,
        total_vegetation=sum(vegetation_by_region.values()),
        total_water=sum(water_by_region.values()),
        total_wildlife=sum(wildlife_by_region.values()),
    )


def ecology_resources(totals: EcologyTotals) -> dict[str, ResourceState]:
    """Build global resources directly from the canonical ecological totals."""
    return {
        "vegetation": ResourceState(
            resource_type="vegetation",
            quantity=Decimal(str(totals.total_vegetation)),
            unit="biomass",
        ),
        "water": ResourceState(
            resource_type="water",
            quantity=Decimal(str(totals.total_water)),
            unit="volume",
        ),
        "wildlife": ResourceState(
            resource_type="wildlife",
            quantity=Decimal(totals.total_wildlife),
            unit="individuals",
        ),
    }


def compute_statistics(
    state: WorldState,
    scenario: SimulationScenario,
    *,
    events: int = 0,
    births: int = 0,
    deaths: int = 0,
    predation_deaths: int = 0,
    extinctions: int = 0,
) -> CycleStatistics:
    """Derive deterministic fauna and resource totals from a state snapshot."""
    populations = [entity for entity in state.entities.values() if entity.kind == "population"]
    individuals = [entity for entity in state.entities.values() if entity.kind == "individual"]
    regions = [entity for entity in state.entities.values() if entity.kind == "region"]
    totals = compute_ecology_totals(state.entities)

    species_statistics: list[SpeciesStatistics] = []
    for species in scenario.species:
        if species.kind is SpeciesKind.PLANT:
            aggregated = round(
                sum(
                    number(population.attributes.get("biomass"))
                    for population in populations
                    if text(population.attributes.get("species_id")) == species.species_id
                )
            )
            individuals_count = 0
            population_total = aggregated
        else:
            aggregated = sum(
                integer(population.attributes.get("count"))
                for population in populations
                if text(population.attributes.get("species_id")) == species.species_id
            )
            individuals_count = sum(
                1
                for individual in individuals
                if text(individual.attributes.get("species_id")) == species.species_id
            )
            # Paso 5A: los individuos son la fuente primaria; population_total
            # refleja el conteo de individuos (no aggregated + individuals_count
            # para evitar doble conteo).
            population_total = individuals_count
        species_statistics.append(
            SpeciesStatistics(
                species_id=species.species_id,
                name=species.name,
                kind=species.kind,
                population=population_total,
                aggregated=aggregated,
                individuals=individuals_count,
                extinct=population_total <= 0,
            )
        )

    fauna = [item for item in species_statistics if item.kind is not SpeciesKind.PLANT]
    return CycleStatistics(
        cycle=state.cycle,
        version=state.version,
        species_count=len(scenario.species),
        total_population=totals.total_wildlife,
        total_fauna=totals.total_wildlife,
        aggregated_population=sum(item.aggregated for item in fauna),
        individual_population=sum(item.individuals for item in fauna),
        populations=tuple(species_statistics),
        region_count=len(regions),
        total_vegetation=totals.total_vegetation,
        total_water=totals.total_water,
        events=events,
        births=births,
        deaths=deaths,
        predation_deaths=predation_deaths,
        extinctions=extinctions,
    )
