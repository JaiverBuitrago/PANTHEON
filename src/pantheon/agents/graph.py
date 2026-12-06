"""LangGraph governance graph: wires the Kami nodes into a decision workflow."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from langgraph.graph import END, StateGraph

from pantheon.agents.config import AgentConfig
from pantheon.agents.llm import KamiLLM, NvidiaNimLLM
from pantheon.agents.nodes import (
    DecisionAndExecutionNode,
    KamiNaturalezaNode,
    KamiOrdenNode,
    KamiSamaNode,
)
from pantheon.agents.state import GovernanceState


def build_governance_graph(
    config: AgentConfig,
    *,
    sama_llm: KamiLLM | None = None,
    sama_model_name: str = "",
    naturaleza_llm: KamiLLM | None = None,
    naturaleza_model_name: str = "",
    orden_llm: KamiLLM | None = None,
    orden_model_name: str = "",
) -> Any:
    """Build and compile the Kami governance LangGraph.

    Flow:
        kami_sama (propose) → kami_naturaleza (evaluate) → kami_orden (evaluate)
                                                               → decision_and_execution

    Parameters can be overridden with fake LLMs for offline testing.
    """
    sama = sama_llm or NvidiaNimLLM(config, config.kami_sama_model)
    naturaleza = naturaleza_llm or NvidiaNimLLM(config, config.kami_naturaleza_model)
    orden = orden_llm or NvidiaNimLLM(config, config.kami_orden_model)

    sama_model = sama_model_name or config.kami_sama_model
    naturaleza_model = naturaleza_model_name or config.kami_naturaleza_model
    orden_model = orden_model_name or config.kami_orden_model

    builder = StateGraph(GovernanceState)

    builder.add_node("kami_sama", KamiSamaNode(sama, sama_model))
    builder.add_node("kami_naturaleza", KamiNaturalezaNode(naturaleza, naturaleza_model))
    builder.add_node("kami_orden", KamiOrdenNode(orden, orden_model))
    builder.add_node("decision_and_execution", DecisionAndExecutionNode())

    builder.set_entry_point("kami_sama")
    builder.add_edge("kami_sama", "kami_naturaleza")
    builder.add_edge("kami_naturaleza", "kami_orden")
    builder.add_edge("kami_orden", "decision_and_execution")
    builder.add_edge("decision_and_execution", END)

    return builder.compile()


class KamiGovernanceGraph:
    """Compiled LangGraph that runs one governance turn among the Kamis."""

    def __init__(self, config: AgentConfig) -> None:
        self._config = config
        self._graph = build_governance_graph(config)

    async def run(
        self,
        *,
        world_id: UUID,
        cycle: int,
        version: int,
        world_summary: dict[str, Any],
    ) -> GovernanceState:
        """Execute one governance turn and return the final graph state."""
        initial = GovernanceState(
            world_id=world_id,
            cycle=cycle,
            version=version,
            world_summary=world_summary,
        )
        raw = await self._graph.ainvoke(initial)
        return GovernanceState(**raw)


__all__ = [
    "KamiGovernanceGraph",
    "build_governance_graph",
]
