"""Kami governance nodes: specialized LLM agents for the PANTHEON world."""

from __future__ import annotations

import json
from typing import Any, cast
from uuid import UUID, uuid4

from pantheon.agents.llm import KamiLLM, LLMTelemetry
from pantheon.agents.schemas import KamiEvaluation, KamiProposal
from pantheon.agents.state import GovernanceState
from pantheon.simulation.values import text
from pantheon.world.actions import (
    Action,
    ActionType,
    CreateEntityAction,
    EntityCategory,
    EntityDraft,
    UpdateEntityAttributesAction,
)
from pantheon.world.errors import WorldDomainError
from pantheon.world.models import (
    ActionProposal,
    DecisionRecord,
    DecisionResult,
    Entity,
    EvaluationIssue,
    EvaluationRecord,
    EvaluationResult,
)


class _ProposalError(WorldDomainError):
    """Raised when a Kami cannot construct a valid proposal."""


def _parse_single_json(output: str) -> dict[str, Any]:
    start = output.find("{")
    end = output.rfind("}")
    if start < 0 or end < start:
        raise ValueError("no JSON object found in LLM output")
    try:
        return cast(dict[str, Any], json.loads(output[start : end + 1]))
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid JSON in LLM output: {exc}") from exc


def _telemetry_dict(tlm: LLMTelemetry) -> dict[str, Any]:
    return {
        "model": tlm.model,
        "input_tokens": tlm.input_tokens,
        "output_tokens": tlm.output_tokens,
        "latency_ms": tlm.latency_ms,
        "attempt": tlm.attempt,
    }


def _find_region_entity_id(entities: dict[UUID, Entity], region_id: str) -> UUID | None:
    """Find the entity_id of a region by its region_id attribute."""
    for entity in entities.values():
        if entity.kind == "region" and text(entity.attributes.get("region_id")) == region_id:
            return entity.entity_id
    return None


def format_history_for_evaluator(interventions: list[dict[str, Any]], evaluator_name: str) -> str:
    """Format recent interventions as a text block for evaluator prompts."""
    if not interventions:
        return "  (ninguna intervención registrada aún)\n"
    lines: list[str] = []
    for iv in interventions:
        delta = iv.get("ecological_delta") or {}
        sp = delta.get("species_population", {})
        decision = iv.get("decision_result") or "pendiente"
        executed = iv.get("executed", False)
        params = iv.get("key_parameters", {})
        lines.append(
            f"  - Ciclo base {iv.get('base_world_version')}: {iv.get('action_type')} "
            f"especie={params.get('species_id')} región={params.get('region_id')} "
            f"cantidad={params.get('count')} → decisión={decision}, ejecutado={executed}"
        )
        if sp:
            lines.append(
                f"      Población {sp.get('species_id')}: {sp.get('before')} → {sp.get('after')} "
                f"(cambio {sp.get('change', 0):+d})"
            )
    return "\n".join(lines) + "\n"


class KamiSamaNode:
    """Kami Sama: soberano que observa el estado y emite una propuesta estructurada."""

    def __init__(self, llm: KamiLLM, model_name: str) -> None:
        self._llm = llm
        self._model_name = model_name

    async def __call__(self, state: GovernanceState) -> GovernanceState:
        prompt = self._build_prompt(state)
        try:
            result = await self._llm.chat_structured(
                model=self._model_name,
                messages=[{"role": "system", "content": prompt}],
                schema=KamiProposal,
                temperature=0.3,
                max_tokens=1024,
            )
        except Exception as exc:
            state.add_error(f"Kami Sama LLM error: {exc}")
            return state

        state.sama_llm_output = result.raw
        state.telemetry_sama = _telemetry_dict(result.telemetry)
        proposal = result.parsed

        if proposal is None:
            # Telemetry was already attached above; record the error and return.
            state.add_error("Kami Sama returned invalid output (no parsed proposal).")
            return state

        if proposal.action == "no_action":
            # no_action es una decisión válida: no es un error ni un rechazo.
            state.sama_reason = (
                proposal.justification or "Ecosistema estable, sin intervención requerida."
            )
            return state

        try:
            domain_proposal = self._to_domain_proposal(state, proposal)
        except Exception as exc:
            state.add_error(f"Kami Sama no pudo construir la propuesta: {exc}")
            return state
        state.naturaleza_proposal = domain_proposal.model_dump(mode="json")
        return state

    def _build_prompt(self, state: GovernanceState) -> str:
        summary = state.world_summary or {}
        recent = summary.get("recent_interventions", [])
        history_text = format_history_for_evaluator(recent, "kami_sama")
        return (
            "Eres Kami Sama, soberano del mundo PANTHEON.\n"
            "Observa el estado del mundo y emite UNA propuesta de gobernanza estructurada.\n"
            "Acciones permitidas:\n"
            ' - "no_action": el ecosistema está estable, no requiere intervención.\n'
            ' - "introduce_population": añadir ejemplares de una especie existente en una región.\n'
            ' - "adjust_region_resource": modificar vegetación o agua en una región específica.\n'
            ' - "create_species": registrar una nueva especie y poblarla inicialmente en una región.\n'
            ' - "tune_species_traits": ajustar reproduction_rate, mortality_rate o food_requirement de una especie existente.\n'
            ' - "relocate_population": mover individuos de una especie de una región origen a otra región destino.\n'
            ' - "program_species_behavior": actualizar velocidad, visión, caza en manada, costo de movimiento y reglas de comportamiento de una especie existente.\n'
            "\nINTERVENCIONES PREVIAS (memoria histórica):\n"
            f"{history_text}\n"
            "INSTRUCCIONES DE MEMORIA:\n"
            "- Si una intervención previa con la misma especie y región falló "
            "(decisión rejected o ejecución sin efecto ecológico positivo), NO la repitas "
            "con los mismos parámetros. Ajusta la cantidad, la región o elige no_action.\n"
            "- Evalúa el efecto secundario de tus acciones previas antes de decidir.\n"
            "- Si las intervenciones previas han estabilizado el ecosistema, prefiere no_action.\n"
            "- Si detectas que los herbívoros están sobrepastoreando (vegetación cerca de 0 o tendencia collapsing), "
            "considera relocate_population para mover herbívoros a una región con vegetación, "
            "o tune_species_traits para bajar reproduction_rate / subir mortality_rate de los herbívoros.\n"
            "- Si detectas mortalidad por inanición (starvation) en herbívoros, considera introducir depredadores (wolf) "
            "proactivamente cuando los herbívoros superen ~25-30 individuos en una región, antes de que agoten la vegetación.\n"
            "- Si los herbívoros superan ~25-30 individuos en una región sin depredadores, introduce una población de wolf "
            "en esa región para restaurar el equilibrio depredador-presa.\n"
            "- Si los lobos pasan hambre o no encuentran presa, usa program_species_behavior para subir pack_hunting=True "
            "o aumentar vision_radius de los lobos.\n"
            "- Si los ciervos mueren de sed o depredación, usa program_species_behavior para subir vision_radius "
            "o bajar el umbral de thirst de los ciervos.\n"
            "- registered_species (configuración del mundo) lista TODAS las especies válidas, incluso si su población "
            "actual en species_status es 0. Para reintroducir una especie que ya aparece en registered_species "
            "(como grass, deer o wolf), usa introduce_population, NO create_species. "
            "- Reserva create_species únicamente para especies cuyo species_id NO exista en registered_species.\n"
            "Esquema JSON exacto (responde SOLO con este JSON):\n"
            "{\n"
            '  "action": "no_action | introduce_population | adjust_region_resource | create_species | tune_species_traits | relocate_population | program_species_behavior",\n'
            '  "region_id": "string (requerido para introduce_population, adjust_region_resource, create_species)",\n'
            '  "species_id": "string (requerido para introduce_population, create_species, tune_species_traits, relocate_population o program_species_behavior)",\n'
            '  "source_region_id": "string (requerido para relocate_population: región de origen)",\n'
            '  "target_region_id": "string (requerido para relocate_population: región de destino)",\n'
            '  "count": "integer > 0 (requerido para introduce_population y relocate_population)",\n'
            '  "resource_type": "vegetation | water (requerido para adjust_region_resource)",\n'
            '  "quantity": "float (requerido para adjust_region_resource; rango: vegetation ±200.0, water ±50.0)",\n'
            '  "new_species_id": "string (requerido para create_species)",\n'
            '  "new_species_name": "string (requerido para create_species)",\n'
            '  "new_species_kind": "plant | herbivore | predator (requerido para create_species)",\n'
            '  "new_reproduction_rate": "float 0.01-0.95 (requerido para create_species o tune_species_traits)",\n'
            '  "new_mortality_rate": "float 0.01-0.95 (requerido para create_species o tune_species_traits)",\n'
            '  "food_requirement": "float >= 0 (opcional para tune_species_traits)",\n'
            '  "speed": "float 2.0-40.0 (opcional para program_species_behavior)",\n'
            '  "vision_radius": "float 20.0-250.0 (opcional para program_species_behavior)",\n'
            '  "pack_hunting": "bool (opcional para program_species_behavior)",\n'
            '  "energy_cost_move": "float 0.005-0.1 (opcional para program_species_behavior)",\n'
            '  "rules": "lista de reglas de comportamiento (opcional para program_species_behavior)",\n'
            '  "justification": "string en español (requerido)"\n'
            "}\n"
            f"Estado actual (ciclo {state.cycle}, versión {state.version}):\n"
            f"{summary}\n"
        )

    @staticmethod
    def _format_history_for_sama(interventions: list[dict[str, Any]]) -> str:
        return format_history_for_evaluator(interventions, "kami_sama")

    @staticmethod
    def _to_domain_proposal(state: GovernanceState, proposal: KamiProposal) -> ActionProposal:
        species_kind_map = state.world_summary.get("species_kind_map", {})
        species_kind = (
            species_kind_map.get(proposal.species_id, "herbivore")
            if proposal.species_id
            else "herbivore"
        )

        if proposal.action == "introduce_population":
            if species_kind == "plant":
                category = EntityCategory.PLANT
                entity_kind = "population"
                entity_count = 0
                entity_biomass = float(proposal.count or 0)
                entity_energy = 0.0
            else:
                category = EntityCategory.ANIMAL
                entity_kind = "population"
                entity_count = proposal.count or 0
                entity_biomass = 0.0
                entity_energy = 60.0
            action: Action = CreateEntityAction(
                action_type=ActionType.CREATE_ENTITY,
                entity=EntityDraft(
                    entity_id=uuid4(),
                    category=category,
                    kind=entity_kind,
                    name=f"{proposal.species_id} @ {proposal.region_id}",
                    attributes={
                        "species_id": proposal.species_id,
                        "species_kind": species_kind,
                        "region_id": proposal.region_id,
                        "count": entity_count,
                        "biomass": entity_biomass,
                        "energy": entity_energy,
                        "age": 0.0,
                    },
                ),
            )
        elif proposal.action == "adjust_region_resource":
            if proposal.region_id is None:
                raise _ProposalError("region_id es requerido para adjust_region_resource")
            action = UpdateEntityAttributesAction(
                action_type=ActionType.UPDATE_ENTITY_ATTRIBUTES,
                entity_id=UUID(int=0),  # placeholder; resolved at execution time
                changes={
                    proposal.resource_type or "vegetation": float(proposal.quantity or 0.0),
                    "_region_id": proposal.region_id,
                },
            )
        elif proposal.action == "create_species":
            # Create a new species population entity with initial count from count field.
            initial_count = proposal.count or 1
            if species_kind == "plant":
                entity_kind = "population"
                entity_count = 0
                entity_biomass = float(initial_count)
                entity_energy = 0.0
            else:
                entity_kind = "population"
                entity_count = initial_count
                entity_biomass = 0.0
                entity_energy = 60.0
            action = CreateEntityAction(
                action_type=ActionType.CREATE_ENTITY,
                entity=EntityDraft(
                    entity_id=uuid4(),
                    category=EntityCategory.PLANT
                    if proposal.new_species_kind == "plant"
                    else EntityCategory.ANIMAL,
                    kind=entity_kind,
                    name=f"{proposal.new_species_name or proposal.new_species_id} @ {proposal.region_id}",
                    attributes={
                        "species_id": proposal.new_species_id,
                        "species_kind": proposal.new_species_kind,
                        "region_id": proposal.region_id,
                        "count": entity_count,
                        "biomass": entity_biomass,
                        "energy": entity_energy,
                        "age": 0.0,
                        # Store species config as attributes for future reference.
                        "reproduction_rate": proposal.new_reproduction_rate or 0.1,
                        "mortality_rate": proposal.new_mortality_rate or 0.05,
                        "consumption_rate": proposal.count or 1.0,
                        "energy_gain": 16,
                        "energy_cost": 7,
                        "starvation_threshold": 28,
                        "initial_energy": 68,
                        "max_age": 24,
                    },
                ),
            )
        elif proposal.action == "tune_species_traits":
            if proposal.species_id is None:
                raise _ProposalError("species_id es requerido para tune_species_traits")
            if proposal.new_reproduction_rate is not None and (
                proposal.new_reproduction_rate < 0.01 or proposal.new_reproduction_rate > 0.95
            ):
                raise _ProposalError("new_reproduction_rate debe estar entre 0.01 y 0.95")
            if proposal.new_mortality_rate is not None and (
                proposal.new_mortality_rate < 0.01 or proposal.new_mortality_rate > 0.95
            ):
                raise _ProposalError("new_mortality_rate debe estar entre 0.01 y 0.95")
            changes: dict[str, Any] = {
                "_governance_action": "tune_species_traits",
                "species_id": proposal.species_id,
                "region_id": proposal.region_id,
            }
            if proposal.new_reproduction_rate is not None:
                changes["new_reproduction_rate"] = float(proposal.new_reproduction_rate)
            if proposal.new_mortality_rate is not None:
                changes["new_mortality_rate"] = float(proposal.new_mortality_rate)
            if proposal.food_requirement is not None:
                changes["new_food_requirement"] = float(proposal.food_requirement)
            action = UpdateEntityAttributesAction(
                action_type=ActionType.UPDATE_ENTITY_ATTRIBUTES,
                entity_id=UUID(int=0),  # placeholder; resolved at execution
                changes=changes,
            )
        elif proposal.action == "relocate_population":
            if proposal.species_id is None:
                raise _ProposalError("species_id es requerido para relocate_population")
            if proposal.source_region_id is None:
                raise _ProposalError("source_region_id es requerido para relocate_population")
            if proposal.target_region_id is None:
                raise _ProposalError("target_region_id es requerido para relocate_population")
            if proposal.count is None or proposal.count <= 0:
                raise _ProposalError("count debe ser mayor que 0 para relocate_population")
            action = UpdateEntityAttributesAction(
                action_type=ActionType.UPDATE_ENTITY_ATTRIBUTES,
                entity_id=UUID(int=0),  # placeholder; resolved at execution time
                changes={
                    "_governance_action": "relocate_population",
                    "relocate_species_id": proposal.species_id,
                    "relocate_source_region_id": proposal.source_region_id,
                    "relocate_target_region_id": proposal.target_region_id,
                    "relocate_count": proposal.count,
                },
            )
        elif proposal.action == "program_species_behavior":
            if proposal.species_id is None:
                raise _ProposalError("species_id es requerido para program_species_behavior")
            behavior_changes: dict[str, Any] = {
                "_governance_action": "program_species_behavior",
                "species_id": proposal.species_id,
            }
            if proposal.speed is not None:
                behavior_changes["speed"] = float(proposal.speed)
            if proposal.vision_radius is not None:
                behavior_changes["vision_radius"] = float(proposal.vision_radius)
            if proposal.pack_hunting is not None:
                behavior_changes["pack_hunting"] = bool(proposal.pack_hunting)
            if proposal.energy_cost_move is not None:
                behavior_changes["energy_cost_move"] = float(proposal.energy_cost_move)
            if proposal.rules is not None:
                behavior_changes["rules"] = proposal.rules
            action = UpdateEntityAttributesAction(
                action_type=ActionType.UPDATE_ENTITY_ATTRIBUTES,
                entity_id=UUID(int=0),  # placeholder; resolved at execution
                changes=behavior_changes,
            )
        else:
            raise _ProposalError(f"acción no soportada: {proposal.action}")

        return ActionProposal(
            proposal_id=uuid4(),
            world_id=state.world_id,
            proposer="kami_sama",
            description=proposal.justification,
            action=action,
            base_world_version=state.version,
        )


class KamiNaturalezaNode:
    """Kami de la Naturaleza: evalúa el impacto ecológico de la propuesta."""

    def __init__(self, llm: KamiLLM, model_name: str) -> None:
        self._llm = llm
        self._model_name = model_name

    async def __call__(self, state: GovernanceState) -> GovernanceState:
        proposal_data = state.naturaleza_proposal
        if proposal_data is None:
            state.naturaleza_result = None
            state.naturaleza_evaluation = None
            return state

        proposal = ActionProposal.model_validate(proposal_data)
        prompt = self._build_prompt(state, proposal)
        try:
            result = await self._llm.chat_structured(
                model=self._model_name,
                messages=[{"role": "system", "content": prompt}],
                schema=KamiEvaluation,
                temperature=0.3,
                max_tokens=1024,
            )
        except Exception as exc:
            state.add_error(f"Kami Naturaleza LLM error: {exc}")
            state.naturaleza_result = None
            state.naturaleza_evaluation = None
            return state

        state.naturaleza_llm_output = result.raw
        state.telemetry_naturaleza = _telemetry_dict(result.telemetry)
        evaluation = result.parsed
        if evaluation is None:
            state.add_error("Kami Naturaleza returned invalid output (no parsed evaluation).")
            state.naturaleza_result = None
            state.naturaleza_evaluation = None
            return state
        state.naturaleza_result = (
            EvaluationResult.PASS if evaluation.approved else EvaluationResult.FAIL
        )
        state.naturaleza_evaluation = self._make_evaluation_record(
            proposal, state.naturaleza_result, evaluation.reasoning, evaluation.risk_level
        ).model_dump(mode="json")
        return state

    def _build_prompt(self, state: GovernanceState, proposal: ActionProposal) -> str:
        summary = state.world_summary or {}
        recent = summary.get("recent_interventions", [])
        history_text = format_history_for_evaluator(recent, "kami_naturaleza")
        return (
            "Eres Kami de la Naturaleza, guardián ecológico del mundo PANTHEON.\n"
            "Evalúa el impacto ecológico de la propuesta de Kami Sama.\n"
            "Considera: capacidad de carga, alimento/agua disponible, equilibrio depredador-presa.\n"
            "\nINTERVENCIONES PREVIAS (memoria histórica):\n"
            f"{history_text}\n"
            "INSTRUCCIONES DE MEMORIA:\n"
            "- Si una intervención previa en la misma región o con la misma especie ya fue "
            "rechazada por causas ecológicas, cita ese historial en tu razonamiento.\n"
            "- Si la propuesta repite una acción que no tuvo efecto ecológico positivo, "
            "considera rechazarla con risk_level alto.\n"
            "- tune_species_traits: aprueba solo si reproduction_rate/mortality_rate/food_requirement "
            "se mantienen dentro de [0.01, 0.95] y el cambio es gradual (delta acotado).\n"
            "- relocate_population: aprueba si la región destino tiene vegetación/agua disponibles "
            "y la región origen muestra sobrepastoreo o inanición.\n"
            "- Si hay sobrepastoreo (herbívoros altos, vegetación cayendo) o inanición, prioriza "
            "relocate_population o tune_species_traits sobre crear más herbívoros.\n"
            "- program_species_behavior: aprueba si speed está en [2.0, 40.0], vision_radius en [20.0, 250.0], "
            "energy_cost_move en [0.005, 0.1], y las reglas tienen métrica/operador/threshold/acción válidos.\n"
            "- Herbívoros nunca deben tener acción hunt_prey en sus reglas; si lo tienen, recházala.\n"
            "- registered_species (configuración del mundo) lista todas las especies válidas, incluso si su población "
            "actual en species_status es 0. Para reintroducir una especie que ya aparece en registered_species "
            "(como grass, deer o wolf), usa introduce_population, NO create_species. "
            "- Reserva create_species únicamente para especies cuyo species_id NO exista en registered_species.\n"
            "- DISTINCIÓN CLAVE en la propuesta serializada: si el action tiene species_id (sin new_species_id), "
            "es introduce_population (el action_type del dominio será 'entity.create'). Si tiene new_species_id, "
            "es create_species. No rechaces introduce_population solo porque el action_type sea 'entity.create'.\n"
            "Esquema JSON exacto (responde SOLO con este JSON):\n"
            "{\n"
            '  "evaluator": "kami_naturaleza",\n'
            '  "approved": true | false,\n'
            '  "risk_level": "low | medium | high",\n'
            '  "reasoning": "string en español (requerido)"\n'
            "}\n"
            f"Propuesta: {proposal.model_dump(mode='json')}\n"
            f"Estado actual (ciclo {state.cycle}, versión {state.version}):\n"
            f"{summary}\n"
        )

    @staticmethod
    def _format_history_for_evaluator(
        interventions: list[dict[str, Any]], evaluator_name: str
    ) -> str:
        return format_history_for_evaluator(interventions, evaluator_name)

    @staticmethod
    def _make_evaluation_record(
        proposal: ActionProposal,
        result: EvaluationResult,
        reasoning: str,
        risk_level: str,
    ) -> EvaluationRecord:
        issues: tuple[EvaluationIssue, ...] = ()
        if result is not EvaluationResult.PASS:
            issues = (
                EvaluationIssue(
                    code="rejected_by_kami_naturaleza",
                    message=reasoning[:1000],
                    severity="error" if result is EvaluationResult.FAIL else "warning",
                    details={"risk_level": risk_level},
                ),
            )
        return EvaluationRecord(
            evaluation_id=uuid4(),
            proposal_id=proposal.proposal_id,
            evaluator="kami_naturaleza",
            result=result,
            justification=reasoning[:1000],
            issues=issues,
        )


class KamiOrdenNode:
    """Kami del Orden: evalúa coherencia con reglas del mundo y límites físicos."""

    def __init__(self, llm: KamiLLM, model_name: str) -> None:
        self._llm = llm
        self._model_name = model_name

    async def __call__(self, state: GovernanceState) -> GovernanceState:
        proposal_data = state.naturaleza_proposal
        if proposal_data is None:
            state.orden_result = None
            state.orden_evaluation = None
            return state

        proposal = ActionProposal.model_validate(proposal_data)
        prompt = self._build_prompt(state, proposal)
        try:
            result = await self._llm.chat_structured(
                model=self._model_name,
                messages=[{"role": "system", "content": prompt}],
                schema=KamiEvaluation,
                temperature=0.3,
                max_tokens=1024,
            )
        except Exception as exc:
            state.add_error(f"Kami Orden LLM error: {exc}")
            state.orden_result = None
            state.orden_evaluation = None
            return state

        state.orden_llm_output = result.raw
        state.telemetry_orden = _telemetry_dict(result.telemetry)
        evaluation = result.parsed
        if evaluation is None:
            state.add_error("Kami Orden returned invalid output (no parsed evaluation).")
            state.orden_result = None
            state.orden_evaluation = None
            return state
        state.orden_result = EvaluationResult.PASS if evaluation.approved else EvaluationResult.FAIL
        state.orden_evaluation = self._make_evaluation_record(
            proposal, state.orden_result, evaluation.reasoning, evaluation.risk_level
        ).model_dump(mode="json")
        return state

    def _build_prompt(self, state: GovernanceState, proposal: ActionProposal) -> str:
        summary = state.world_summary or {}
        recent = summary.get("recent_interventions", [])
        history_text = format_history_for_evaluator(recent, "kami_orden")
        return (
            "Eres Kami del Orden, guardián estructural del mundo PANTHEON.\n"
            "Evalúa la coherencia de la propuesta con las reglas del mundo, "
            "límites físicos y consistencia histórica.\n"
            "\nINTERVENCIONES PREVIAS (memoria histórica):\n"
            f"{history_text}\n"
            "INSTRUCCIONES DE MEMORIA:\n"
            "- Si una intervención previa en la misma región o con la misma especie ya fue "
            "rechazada o no tuvo efecto, cita ese historial en tu razonamiento.\n"
            "- Verifica que la propuesta no duplique acciones previas fallidas en la misma región.\n"
            "Validaciones específicas:\n"
            "- adjust_region_resource: vegetation delta debe estar entre -200.0 y +200.0; "
            "  water delta entre -50.0 y +50.0. No permitir agua negativa en una región.\n"
            "- create_species: reproduction_rate y mortality_rate deben estar entre 0 y 1. "
            "  new_species_id no debe duplicar una especie existente.\n"
            "- introduce_population: la especie debe existir previamente en el escenario.\n"
            "- tune_species_traits: reproduction_rate y mortality_rate deben estar entre 0.01 y 0.95; "
            "  food_requirement >= 0. La especie debe existir en la configuración del mundo.\n"
            "- relocate_population: species_id debe existir; source_region_id y target_region_id deben "
            "  ser regiones distintas y existentes; count debe ser > 0 y no exceder la población "
            "  disponible en la región origen (si hay menos, se traslada lo disponible).\n"
            "- program_species_behavior: speed debe estar en [2.0, 40.0]; vision_radius en [20.0, 250.0]; "
            "  energy_cost_move en [0.005, 0.1]; cada regla debe tener metric, operator, threshold y action válidos.\n"
            "- registered_species (configuración del mundo) lista todas las especies válidas, incluso si su población "
            "actual en species_status es 0. Para reintroducir una especie que ya aparece en registered_species "
            "(como grass, deer o wolf), usa introduce_population, NO create_species. "
            "- Reserva create_species únicamente para especies cuyo species_id NO exista en registered_species.\n"
            "- DISTINCIÓN CLAVE en la propuesta serializada: si el action tiene species_id (sin new_species_id), "
            "es introduce_population (el action_type del dominio será 'entity.create'). Si tiene new_species_id, "
            "es create_species. No rechaces introduce_population solo porque el action_type sea 'entity.create'.\n"
            "Esquema JSON exacto (responde SOLO con este JSON):\n"
            "{\n"
            '  "evaluator": "kami_orden",\n'
            '  "approved": true | false,\n'
            '  "risk_level": "low | medium | high",\n'
            '  "reasoning": "string en español (requerido)"\n'
            "}\n"
            f"Propuesta: {proposal.model_dump(mode='json')}\n"
            f"Estado actual (ciclo {state.cycle}, versión {state.version}):\n"
            f"{summary}\n"
        )

    @staticmethod
    def _make_evaluation_record(
        proposal: ActionProposal,
        result: EvaluationResult,
        reasoning: str,
        risk_level: str,
    ) -> EvaluationRecord:
        issues: tuple[EvaluationIssue, ...] = ()
        if result is not EvaluationResult.PASS:
            issues = (
                EvaluationIssue(
                    code="rejected_by_kami_orden",
                    message=reasoning[:1000],
                    severity="error" if result is EvaluationResult.FAIL else "warning",
                    details={"risk_level": risk_level},
                ),
            )
        return EvaluationRecord(
            evaluation_id=uuid4(),
            proposal_id=proposal.proposal_id,
            evaluator="kami_orden",
            result=result,
            justification=reasoning[:1000],
            issues=issues,
        )


class DecisionAndExecutionNode:
    """Consolida evaluaciones y ejecuta la propuesta si ambos Kamis aprueban."""

    async def __call__(self, state: GovernanceState) -> GovernanceState:
        proposal_data = state.naturaleza_proposal
        if proposal_data is None:
            # no_action: sama_decision stays None (not rejected), reason already set by Kami Sama.
            return state

        nat_result = state.naturaleza_result
        ord_result = state.orden_result

        if nat_result is None or ord_result is None:
            state.sama_decision = DecisionResult.REJECTED
            state.sama_reason = "Evaluación incompleta: falta evaluación de Naturaleza u Orden."
            return state

        both_approved = nat_result is EvaluationResult.PASS and ord_result is EvaluationResult.PASS

        state.sama_decision = DecisionResult.APPROVED if both_approved else DecisionResult.REJECTED
        if both_approved:
            state.sama_reason = "Ambos Kamis (Naturaleza y Orden) aprobaron la propuesta."
        else:
            reasons: list[str] = []
            if nat_result is not EvaluationResult.PASS:
                reasons.append("Naturaleza rechazó")
            if ord_result is not EvaluationResult.PASS:
                reasons.append("Orden rechazó")
            state.sama_reason = "Rechazada: " + " y ".join(reasons)

        # Record DecisionRecord in state for the service to persist
        proposal = ActionProposal.model_validate(proposal_data)
        evaluation_ids: list[UUID] = []
        if state.naturaleza_evaluation is not None:
            ev = EvaluationRecord.model_validate(state.naturaleza_evaluation)
            evaluation_ids.append(ev.evaluation_id)
        if state.orden_evaluation is not None:
            ev = EvaluationRecord.model_validate(state.orden_evaluation)
            evaluation_ids.append(ev.evaluation_id)

        state.decision_record = DecisionRecord(
            proposal_id=proposal.proposal_id,
            result=state.sama_decision or DecisionResult.REJECTED,
            decided_by="kami_sama",
            evaluation_ids=tuple(evaluation_ids),
            reason=state.sama_reason or "",
        ).model_dump(mode="json")

        return state


__all__ = [
    "DecisionAndExecutionNode",
    "KamiNaturalezaNode",
    "KamiOrdenNode",
    "KamiSamaNode",
]
