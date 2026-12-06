"""Multi-agent governance runtime: los Kamis.

El paquete agents implementa la Fase 3 de PANTHEON: un grafo LangGraph de
agentes autónomos (Kami Sama, Kami Naturaleza, Kami Orden) que observan el
estado del mundo, proponen acciones y toman decisiones gobernadas, integrándose
con el flujo transaccional e inmutable de la Fase 1.

Los agentes nunca escriben directamente en el estado del mundo: solo emiten
propuestas que WorldService valida, decide y ejecuta de forma atómica.
"""

from pantheon.agents.autonomous import (
    AutonomousConfig,
    GovernanceIntervention,
    run_autonomous_simulation,
)
from pantheon.agents.config import AgentConfig
from pantheon.agents.graph import KamiGovernanceGraph, build_governance_graph
from pantheon.agents.llm import (
    FakeKamiLLM,
    KamiLLM,
    LLMCallResult,
    LLMTelemetry,
    NvidiaNimLLM,
)
from pantheon.agents.nodes import (
    DecisionAndExecutionNode,
    KamiNaturalezaNode,
    KamiOrdenNode,
    KamiSamaNode,
)
from pantheon.agents.schemas import (
    KamiDecision,
    KamiEvaluation,
    KamiProposal,
    KamiStructuredOutput,
)
from pantheon.agents.service import KamiGovernanceService
from pantheon.agents.state import GovernanceState
from pantheon.agents.tools import (
    get_governance_history,
    get_recent_events,
    get_region_details,
    get_world_overview,
)

__all__ = [
    "AgentConfig",
    "AutonomousConfig",
    "DecisionAndExecutionNode",
    "FakeKamiLLM",
    "GovernanceIntervention",
    "GovernanceState",
    "KamiDecision",
    "KamiEvaluation",
    "KamiGovernanceGraph",
    "KamiGovernanceService",
    "KamiLLM",
    "KamiNaturalezaNode",
    "KamiOrdenNode",
    "KamiProposal",
    "KamiSamaNode",
    "KamiStructuredOutput",
    "LLMCallResult",
    "LLMTelemetry",
    "NvidiaNimLLM",
    "build_governance_graph",
    "get_governance_history",
    "get_recent_events",
    "get_region_details",
    "get_world_overview",
    "run_autonomous_simulation",
]
