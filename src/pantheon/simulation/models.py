"""Typed, deterministic configuration for the Phase 2 ecosystem laboratory."""

from enum import StrEnum
from typing import Any, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class SimulationModel(BaseModel):
    """Strict immutable boundary shared by simulation configuration and reports."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class SpeciesKind(StrEnum):
    """Ecological role used by the deterministic engine."""

    PLANT = "plant"
    HERBIVORE = "herbivore"
    PREDATOR = "predator"


class Terrain(StrEnum):
    """Coarse terrain classes that drive water and vegetation availability."""

    FOREST = "forest"
    GRASSLAND = "grassland"
    OPEN = "open"
    WATER = "water"


class RegionConfig(SimulationModel):
    """One rectangular region of the experimental map."""

    region_id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    name: str = Field(min_length=1, max_length=100)
    # Coordenadas 2D en el plano [0, 1000] x [0, 1000]
    x: int = Field(ge=0, le=1000, description="Coordenada X de la esquina inferior izquierda")
    y: int = Field(ge=0, le=1000, description="Coordenada Y de la esquina inferior izquierda")
    width: int = Field(gt=0, le=1000, description="Ancho de la región")
    height: int = Field(gt=0, le=1000, description="Alto de la región")
    terrain: Terrain
    water_capacity: float = Field(ge=0)
    initial_water: float = Field(ge=0)
    water_replenishment: float = Field(ge=0, le=1)
    plant_capacity: float = Field(ge=0)
    initial_plant_biomass: float = Field(ge=0)
    # Geometría de la región: bounds y fuentes de agua
    bounds: dict[str, float] | None = Field(
        default=None,
        description="Geometría de la región: {x_min, y_min, x_max, y_max}",
    )
    water_sources: list[dict[str, float]] | None = Field(
        default=None,
        description="Lista de fuentes de agua: [{x, y, radius}, ...]",
    )

    @model_validator(mode="after")
    def validate_balances(self) -> Self:
        if self.initial_water > self.water_capacity:
            raise ValueError("initial_water cannot exceed water_capacity")
        if self.initial_plant_biomass > self.plant_capacity:
            raise ValueError("initial_plant_biomass cannot exceed plant_capacity")
        return self


class SpeciesConfig(SimulationModel):
    """Configurable ecological parameters; no behavior is hard-coded per species."""

    species_id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    name: str = Field(min_length=1, max_length=100)
    kind: SpeciesKind
    color: str = Field(default="#ffffff", pattern=r"^#[0-9a-fA-F]{6}$")
    initial_population: int = Field(default=0, ge=0)
    max_population: int = Field(default=1, gt=0)
    reproduction_rate: float = Field(default=0, ge=0, le=1)
    mortality_rate: float = Field(default=0, ge=0, le=1)
    consumption_rate: float = Field(default=0, ge=0)
    energy_gain: float = Field(default=0, ge=0)
    energy_cost: float = Field(default=0, ge=0)
    starvation_threshold: float = Field(default=0, ge=0)
    initial_energy: float = Field(default=60, ge=0)
    max_age: int = Field(default=100, ge=1)
    individualize_below: int = Field(default=0, ge=0)
    max_individuals: int = Field(default=0, ge=0)
    initial_individuals: int = Field(default=0, ge=0)
    food_requirement: float = Field(default=0.0, ge=0)
    behavior_profile: dict[str, Any] | None = Field(
        default=None,
        description="Perfil de comportamiento declarativo (reglas, velocidad, visión, dieta).",
    )


class SettlementConfig(SimulationModel):
    """Minimal persistent settlement; social simulation is intentionally out of scope."""

    settlement_id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    name: str = Field(min_length=1, max_length=100)
    region_id: str
    population: int = Field(ge=0)
    x: float = Field(ge=0)
    y: float = Field(ge=0)


class SimulationScenario(SimulationModel):
    """Complete, versioned input needed to reproduce a run from its initial state."""

    scenario_id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    name: str = Field(min_length=1, max_length=200)
    seed: int = Field(ge=0)
    cycle_duration_seconds: int = Field(default=3600, gt=0)
    map_width: int = Field(gt=0)
    map_height: int = Field(gt=0)
    engine_version: str = Field(default="ecosystem-v1", min_length=1, max_length=100)
    regions: tuple[RegionConfig, ...] = Field(min_length=1)
    species: tuple[SpeciesConfig, ...] = Field(min_length=1)
    settlement: SettlementConfig | None = None
    max_individuals: int = Field(default=200, ge=0)

    @model_validator(mode="after")
    def validate_scenario(self) -> Self:
        region_ids = [region.region_id for region in self.regions]
        if len(set(region_ids)) != len(region_ids):
            raise ValueError("region_id values must be unique")
        species_ids = [species.species_id for species in self.species]
        if len(set(species_ids)) != len(species_ids):
            raise ValueError("species_id values must be unique")
        for region in self.regions:
            if region.x + region.width > self.map_width:
                raise ValueError(f"region {region.region_id} exceeds map_width")
            if region.y + region.height > self.map_height:
                raise ValueError(f"region {region.region_id} exceeds map_height")
            if region.terrain is Terrain.WATER and region.plant_capacity != 0:
                raise ValueError("water regions cannot carry terrestrial plant capacity")
        if self.settlement is not None and self.settlement.region_id not in region_ids:
            raise ValueError("settlement region must exist in the scenario")
        if not any(region.terrain is not Terrain.WATER for region in self.regions):
            raise ValueError("at least one non-water region is required")
        plant_species = [species for species in self.species if species.kind is SpeciesKind.PLANT]
        if len(plant_species) > 1:
            raise ValueError("Phase 2 supports at most one plant species per scenario")
        return self


class SpeciesStatistics(SimulationModel):
    """Population totals for one configured species."""

    species_id: str
    name: str
    kind: SpeciesKind
    population: int = Field(ge=0)
    aggregated: int = Field(ge=0)
    individuals: int = Field(ge=0)
    extinct: bool


class CycleStatistics(SimulationModel):
    """Serializable measurements; population fields count fauna, never plant biomass."""

    cycle: int = Field(ge=0)
    version: int = Field(ge=0)
    species_count: int = Field(ge=0)
    total_population: int = Field(ge=0)
    total_fauna: int = Field(default=0, ge=0)
    aggregated_population: int = Field(ge=0)
    individual_population: int = Field(ge=0)
    populations: tuple[SpeciesStatistics, ...]
    region_count: int = Field(ge=0)
    total_vegetation: float = Field(ge=0)
    total_water: float = Field(ge=0)
    events: int = Field(ge=0)
    births: int = Field(ge=0)
    deaths: int = Field(ge=0)
    predation_deaths: int = Field(ge=0)
    extinctions: int = Field(ge=0)

    @model_validator(mode="before")
    @classmethod
    def backfill_total_fauna(cls, data: Any) -> Any:
        """Read pre-2.1 cycle events while new statistics always emit both fauna fields."""
        if isinstance(data, dict) and "total_fauna" not in data and "total_population" in data:
            return {**data, "total_fauna": data["total_population"]}
        return data


class CycleReport(SimulationModel):
    """Result of one pure engine step, before persistence."""

    cycle_id: UUID
    cycle: int = Field(ge=0)
    statistics: CycleStatistics
