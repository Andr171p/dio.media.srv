from http import HTTPStatus
from uuid import UUID

from ddf.application.exceptions import ApplicationError


class InferenceCallConflictError(ApplicationError):
    status_code = HTTPStatus.CONFLICT
    error_code = "inference_call_conflict"

    def __init__(self, call_id: UUID, field: str) -> None:
        msg = f"Conflicting {field!r} for inference call {call_id}"
        super().__init__(msg)


class InvalidInferenceStateError(ApplicationError):
    status_code = HTTPStatus.CONFLICT
    error_code = "invalid_inference_state"

    def __init__(self, call_id: UUID) -> None:
        msg = f"Invalid state of inference call {call_id}"
        super().__init__(msg)


class InferenceUsageConflictError(ApplicationError):
    status_code = HTTPStatus.CONFLICT
    error_code = "inference_usage_conflict"

    def __init__(self, metric: str) -> None:
        msg = f"Conflicting inference usage metric: {metric}"
        super().__init__(msg)


class InferenceRevisionConflictError(ApplicationError):
    status_code = HTTPStatus.CONFLICT
    error_code = "inference_revision_conflict"

    def __init__(self, call_id: UUID, current_revision: int) -> None:
        msg = f"Inference call {call_id} has been modified since revision {current_revision}"
        super().__init__(msg)


class InferenceRecoveryRequiredError(ApplicationError):
    status_code = HTTPStatus.CONFLICT
    error_code = "inference_recovery_required"

    def __init__(self, call_id: UUID) -> None:
        self.call_id = call_id
        msg = f"Recovery required for inference call {call_id}"
        super().__init__(msg)


class InferenceCallFailedError(ApplicationError):
    status_code = HTTPStatus.CONFLICT
    error_code = "inference_call_failed"

    def __init__(self, call_id: UUID) -> None:
        self.call_id = call_id
        msg = f"Inference call {call_id} has failed"
        super().__init__(msg)


class InferenceResultUnavailableError(ApplicationError):
    status_code = HTTPStatus.CONFLICT
    error_code = "inference_result_unavailable"

    def __init__(self, call_id: UUID) -> None:
        self.call_id = call_id
        msg = f"Result of inference call {call_id} is unavailable"
        super().__init__(msg)


class InferenceResultTooLargeError(ApplicationError):
    status_code = HTTPStatus.REQUEST_ENTITY_TOO_LARGE
    error_code = "inference_result_too_large"

    def __init__(self, call_id: UUID) -> None:
        self.call_id = call_id
        msg = f"Result of inference call {call_id} exceeds size limit"
        super().__init__(msg)
