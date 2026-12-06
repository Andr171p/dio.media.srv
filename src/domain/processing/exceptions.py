from ddf.domain.exceptions import InvalidStateError


class InvalidProcessingStateError(InvalidStateError):
    pass


class ProcessingResultConflictError(InvalidStateError):
    pass
