"""Failures specific to simulation orchestration."""

from pantheon.world.errors import WorldDomainError


class SimulationError(WorldDomainError):
    """The simulation cannot proceed with the supplied world or scenario."""


class ScenarioNotFoundError(SimulationError):
    """The world does not contain a simulation scenario in its configuration."""


class SimulationCycleError(SimulationError):
    """A cycle could not be produced from the current state."""
