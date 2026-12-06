"""Structured contracts for the Kami governance MVP."""

from __future__ import annotations

from typing import Any, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator


class KamiProposal(BaseModel):
    """Structured proposal emitted by Kami Sama."""

    action: str = Field(
        description="Tipo de acción de gobernanza permitida: no_action, introduce_population, adjust_region_resource, create_species, tune_species_traits, relocate_population, program_species_behavior.",
    )
    region_id: str | None = Field(
        default=None,
        min_length=1,
        description="Identificador de la región objetivo (requerido para introduce_population, adjust_region_resource, create_species y relocate_population).",
    )
    species_id: str | None = Field(
        default=None,
        description="Especie para introduce_population, create_species, tune_species_traits o relocate_population.",
    )
    count: int | None = Field(
        default=None,
        ge=0,
        description="Cantidad de ejemplares para introduce_population o relocate_population.",
    )
    resource_type: str | None = Field(
        default=None,
        description="Tipo de recurso para adjust_region_resource (vegetation o water).",
    )
    quantity: float | None = Field(
        default=None,
        description="Cantidad de recurso para adjust_region_resource (puede ser negativa para reducir).",
    )
    new_species_id: str | None = Field(
        default=None,
        description="Nuevo species_id para create_species.",
    )
    new_species_name: str | None = Field(
        default=None,
        description="Nombre legible para create_species.",
    )
    new_species_kind: str | None = Field(
        default=None,
        description="Clave de especie para create_species: plant, herbivore o predator.",
    )
    new_reproduction_rate: float | None = Field(
        default=None,
        ge=0,
        le=1,
        description="Tasa de reproducción base (0-1) para create_species o tune_species_traits.",
    )
    new_mortality_rate: float | None = Field(
        default=None,
        ge=0,
        le=1,
        description="Tasa de mortalidad base (0-1) para create_species o tune_species_traits.",
    )
    food_requirement: float | None = Field(
        default=None,
        ge=0,
        description="Requerimiento de alimento por ejemplar para tune_species_traits.",
    )
    source_region_id: str | None = Field(
        default=None,
        min_length=1,
        description="Región origen para relocate_population.",
    )
    target_region_id: str | None = Field(
        default=None,
        min_length=1,
        description="Región destino para relocate_population.",
    )
    # --- program_species_behavior fields ---
    speed: float | None = Field(
        default=None,
        ge=2.0,
        le=40.0,
        description="Velocidad de movimiento (unidades/ciclo) para program_species_behavior.",
    )
    vision_radius: float | None = Field(
        default=None,
        ge=20.0,
        le=250.0,
        description="Radio de detección (unidades del plano 2D) para program_species_behavior.",
    )
    pack_hunting: bool | None = Field(
        default=None,
        description="Si cazan en manada para program_species_behavior.",
    )
    energy_cost_move: float | None = Field(
        default=None,
        ge=0.005,
        le=0.1,
        description="Costo energético por unidad de movimiento para program_species_behavior.",
    )
    rules: list[dict[str, Any]] | None = Field(
        default=None,
        description="Lista ordenada de reglas de comportamiento para program_species_behavior. Cada regla: {priority, metric, operator, threshold, action, target_biome?}.",
    )
    justification: str = Field(
        min_length=1,
        max_length=2000,
        description="Justificación de la decisión en español.",
    )

    @model_validator(mode="before")
    @classmethod
    def strip_no_action_fields(cls, data: dict[str, Any]) -> dict[str, Any]:
        """Limpia campos irrelevantes cuando la acción es no_action.

        El modelo Nemotron-3.5-super-vl-120b-a12b a veces devuelve action_type
        "no_action" con valores residuales en species_id, count u otros campos.
        Esto causa ValidationError. Los borramos antes de la validación de Pydantic.
        """
        if isinstance(data, dict) and data.get("action") == "no_action":
            for field in (
                "species_id",
                "region_id",
                "source_region_id",
                "target_region_id",
                "count",
                "resource_type",
                "resource",
                "quantity",
                "delta",
                "species_name",
                "new_species_id",
                "new_species_name",
                "new_species_kind",
                "new_reproduction_rate",
                "new_mortality_rate",
                "food_requirement",
                "speed",
                "vision_radius",
                "pack_hunting",
                "energy_cost_move",
                "rules",
            ):
                if field in data:
                    data[field] = None
        return data

    @model_validator(mode="after")
    def validate_action_fields(self) -> Self:
        action = self.action
        if action == "introduce_population":
            if not self.region_id:
                raise ValueError("region_id es requerido para introduce_population")
            if not self.species_id:
                raise ValueError("species_id es requerido para introduce_population")
            if self.count is None or self.count <= 0:
                raise ValueError("count debe ser mayor que 0 para introduce_population")
        elif action == "adjust_region_resource":
            if not self.region_id:
                raise ValueError("region_id es requerido para adjust_region_resource")
            if self.resource_type is None:
                raise ValueError("resource_type es requerido para adjust_region_resource")
            if self.resource_type not in ("vegetation", "water"):
                raise ValueError("resource_type debe ser 'vegetation' o 'water'")
            if self.quantity is None:
                raise ValueError("quantity es requerido para adjust_region_resource")
            if self.resource_type == "vegetation" and abs(self.quantity) > 200.0:
                raise ValueError("quantity para vegetation debe estar entre -200.0 y +200.0")
            if self.resource_type == "water" and abs(self.quantity) > 50.0:
                raise ValueError("quantity para water debe estar entre -50.0 y +50.0")
        elif action == "create_species":
            if not self.region_id:
                raise ValueError("region_id es requerido para create_species")
            if not self.new_species_id:
                raise ValueError("new_species_id es requerido para create_species")
            if not self.new_species_name:
                raise ValueError("new_species_name es requerido para create_species")
            if self.new_species_kind not in ("plant", "herbivore", "predator"):
                raise ValueError("new_species_kind debe ser 'plant', 'herbivore' o 'predator'")
            if self.new_reproduction_rate is None:
                raise ValueError("new_reproduction_rate es requerido para create_species")
            if self.new_mortality_rate is None:
                raise ValueError("new_mortality_rate es requerido para create_species")
        elif action == "tune_species_traits":
            if not self.species_id:
                raise ValueError("species_id es requerido para tune_species_traits")
            if self.new_reproduction_rate is not None and (
                self.new_reproduction_rate < 0.01 or self.new_reproduction_rate > 0.95
            ):
                raise ValueError("new_reproduction_rate debe estar entre 0.01 y 0.95")
            if self.new_mortality_rate is not None and (
                self.new_mortality_rate < 0.01 or self.new_mortality_rate > 0.95
            ):
                raise ValueError("new_mortality_rate debe estar entre 0.01 y 0.95")
        elif action == "relocate_population":
            if not self.species_id:
                raise ValueError("species_id es requerido para relocate_population")
            if not self.source_region_id:
                raise ValueError("source_region_id es requerido para relocate_population")
            if not self.target_region_id:
                raise ValueError("target_region_id es requerido para relocate_population")
            if self.count is None or self.count <= 0:
                raise ValueError("count debe ser mayor que 0 para relocate_population")
        elif action == "program_species_behavior":
            if not self.species_id:
                raise ValueError("species_id es requerido para program_species_behavior")
            if self.speed is not None and (self.speed < 2.0 or self.speed > 40.0):
                raise ValueError("speed debe estar entre 2.0 y 40.0")
            if self.vision_radius is not None and (
                self.vision_radius < 20.0 or self.vision_radius > 250.0
            ):
                raise ValueError("vision_radius debe estar entre 20.0 y 250.0")
            if self.energy_cost_move is not None and (
                self.energy_cost_move < 0.005 or self.energy_cost_move > 0.1
            ):
                raise ValueError("energy_cost_move debe estar entre 0.005 y 0.1")
            if self.rules is not None:
                for rule in self.rules:
                    if not isinstance(rule, dict):
                        raise ValueError(
                            "cada regla debe ser un objeto con priority, metric, operator, threshold y action"
                        )
                    if (
                        "metric" not in rule
                        or "operator" not in rule
                        or "threshold" not in rule
                        or "action" not in rule
                    ):
                        raise ValueError(
                            "cada regla debe tener metric, operator, threshold y action"
                        )
                    if rule["metric"] not in (
                        "thirst",
                        "hunger",
                        "energy",
                        "predator_distance",
                        "prey_distance",
                        "always",
                    ):
                        raise ValueError(f"métrica de regla inválida: {rule['metric']}")
                    if rule["operator"] not in (">", "<", ">=", "<="):
                        raise ValueError(f"operador de regla inválido: {rule['operator']}")
                    if rule["action"] not in (
                        "seek_water",
                        "graze",
                        "hunt_prey",
                        "flee_predator",
                        "rest",
                        "wander",
                    ):
                        raise ValueError(f"acción de regla inválida: {rule['action']}")
        return self


class KamiEvaluation(BaseModel):
    """Structured evaluation from Kami Naturaleza or Kami Orden."""

    evaluator: str = Field(description="Identificador del kami evaluador.")
    approved: bool = Field(description="Si el kami aprueba la propuesta.")
    risk_level: str = Field(description="Nivel de riesgo evaluado.")
    reasoning: str = Field(
        min_length=1,
        max_length=2000,
        description="Razonamiento de la evaluación en español.",
    )


class KamiDecision(BaseModel):
    """Final consolidated decision from the governance graph."""

    proposal: KamiProposal
    naturaleza_evaluation: KamiEvaluation | None = Field(
        default=None,
        description="Evaluación de Kami Naturaleza (si hubo propuesta).",
    )
    orden_evaluation: KamiEvaluation | None = Field(
        default=None,
        description="Evaluación de Kami Orden (si hubo propuesta).",
    )
    approved: bool = Field(description="Si ambos kamis aprobaron y se ejecutará la acción.")
    reason: str = Field(
        min_length=1,
        max_length=2000,
        description="Razón final de la decisión en español.",
    )

    model_config = ConfigDict(arbitrary_types_allowed=True)


# Union type accepted by the LLM adapter for structured output.
KamiStructuredOutput = KamiProposal | KamiEvaluation | KamiDecision
