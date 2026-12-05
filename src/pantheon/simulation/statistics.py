"""State-derived ecological measurements shared by the engine and the bridge."""

from pantheon.simulation.models import (
    CycleStatistics,
    SimulationScenario,
    SpeciesKind,
    SpeciesStatistics,
)
from pantheon.simulation.values import integer, number, text
from pantheon.world.models import WorldState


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
    """Derive deterministic population and resource totals from a state snapshot."""
    populations = [entity for entity in state.entities.values() if entity.kind == "population"]
    individuals = [entity for entity in state.entities.values() if entity.kind == "individual"]
    regions = [entity for entity in state.entities.values() if entity.kind == "region"]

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
            population_total = aggregated + individuals_count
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

    total_vegetation = sum(
        number(population.attributes.get("biomass"))
        for population in populations
        if text(population.attributes.get("species_kind")) == SpeciesKind.PLANT.value
    )
    total_water = sum(number(region.attributes.get("water")) for region in regions)
    return CycleStatistics(
        cycle=state.cycle,
        version=state.version,
        species_count=len(scenario.species),
        total_population=sum(item.population for item in species_statistics),
        aggregated_population=sum(item.aggregated for item in species_statistics),
        individual_population=sum(item.individuals for item in species_statistics),
        populations=tuple(species_statistics),
        region_count=len(regions),
        total_vegetation=round(total_vegetation, 6),
        total_water=round(total_water, 6),
        events=events,
        births=births,
        deaths=deaths,
        predation_deaths=predation_deaths,
        extinctions=extinctions,
    )
