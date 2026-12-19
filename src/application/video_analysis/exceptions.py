class PreparationConflictError(RuntimeError):
    """Existing checkpoint is invalid or does not match the fixed job plan."""


class PreparationUnavailableError(RuntimeError):
    """The conditional write lost, but its winner cannot be read."""
