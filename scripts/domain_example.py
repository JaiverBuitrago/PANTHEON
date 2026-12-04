"""Run a complete domain workflow without AI agents or external services."""

import json
from tempfile import TemporaryDirectory

from pantheon.memory import SQLiteWorldRepository
from pantheon.world import (
    ActionProposal,
    CreateEntityAction,
    DecisionRecord,
    DecisionResult,
    EntityCategory,
    EntityDraft,
    EvaluationRecord,
    EvaluationResult,
    WorldService,
)


def main() -> int:
    """Create, approve, execute, and inspect one persistent world change."""
    with TemporaryDirectory(prefix="pantheon-domain-") as temporary_directory:
        database = f"{temporary_directory}/pantheon.db"
        with SQLiteWorldRepository(database) as repository:
            service = WorldService(repository)
            world = service.create_world(name="Example universe")
            draft = EntityDraft(
                category=EntityCategory.ENVIRONMENT,
                kind="region",
                name="Northern region",
                attributes={"coordinates": {"x": 10, "y": 20}},
            )
            proposal = ActionProposal(
                world_id=world.world_id,
                proposer="example-user",
                description="Register a region in the world",
                action=CreateEntityAction(entity=draft),
                base_world_version=world.state_version,
            )
            service.submit_proposal(proposal)
            evaluation = EvaluationRecord(
                proposal_id=proposal.proposal_id,
                evaluator="example-reviewer",
                result=EvaluationResult.PASS,
                justification="The action is structurally valid",
            )
            service.record_evaluation(evaluation)
            decision = DecisionRecord(
                proposal_id=proposal.proposal_id,
                result=DecisionResult.APPROVED,
                decided_by="example-owner",
                evaluation_ids=(evaluation.evaluation_id,),
                reason="The example change is approved",
            )
            service.record_decision(decision)
            execution = service.execute_proposal(world.world_id, proposal.proposal_id)
            history = service.get_history(world.world_id)

            output = {
                "world_id": str(world.world_id),
                "world_version": history.world.state_version,
                "entity_id": str(draft.entity_id),
                "proposal_id": str(proposal.proposal_id),
                "evaluation_result": evaluation.result.value,
                "decision_result": decision.result.value,
                "execution_result": execution.result.value,
                "event_types": [event.event_type for event in history.events],
                "history": {
                    "proposals": len(history.proposals),
                    "evaluations": len(history.evaluations),
                    "decisions": len(history.decisions),
                    "executions": len(history.executions),
                },
            }
            print(json.dumps(output, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
