"""Domain-specific failures raised before or during controlled world changes."""


class WorldDomainError(Exception):
    """Base class for expected domain failures."""


class WorldNotFoundError(WorldDomainError):
    """The referenced world does not exist."""


class EntityNotFoundError(WorldDomainError):
    """The referenced entity does not exist in the current world state."""


class ProposalNotFoundError(WorldDomainError):
    """The referenced proposal does not exist."""


class EvaluationNotFoundError(WorldDomainError):
    """A decision references an evaluation that does not exist."""


class DecisionNotFoundError(WorldDomainError):
    """No final decision exists for a proposal."""


class InvalidProposalError(WorldDomainError):
    """A proposal is inconsistent with the targeted world."""


class StaleProposalError(WorldDomainError):
    """A proposal was created for a version that is no longer current."""


class StaleWorldStateError(WorldDomainError):
    """A controlled transition was computed from a state that is no longer current."""


class ProposalNotApprovedError(WorldDomainError):
    """Execution was attempted without a valid approval."""


class ProposalAlreadyExecutedError(WorldDomainError):
    """A proposal has already produced a successful execution."""


class ActionValidationError(WorldDomainError):
    """An action cannot be applied to the supplied world state."""


class EventValidationError(WorldDomainError):
    """An externally recorded event is inconsistent with the world."""


class DecisionValidationError(WorldDomainError):
    """Evaluations or decision metadata do not satisfy the approval rules."""
