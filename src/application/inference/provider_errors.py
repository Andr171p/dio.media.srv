from enum import StrEnum


class ProviderErrorType(StrEnum):
    """Виды ошибок полеченных от провайдера:

     - ``REJECTED``: запрос достоверно отклонён;
     - ``UNAVAILABLE``: временная ошибка безопасной операции;
     - ``UNKNOWN``: внешний запрос мог быть выполнен;
     - ``INVALID_RESPONSE``: ответ получен, но не соответствует контракту;
     - ``OPERATION_FAILED``: Внешняя операция подтверждённо завершилась ошибкой.
    """

    REJECTED = "rejected"
    UNAVAILABLE = "unavailable"
    UNKNOWN = "unknown"
    INVALID_RESPONSE = "invalid_response"
    OPERATION_FAILED = "operation_failed"


class ProviderError(RuntimeError):
    def __init__(
        self,
        provider: str,
        error_type: ProviderErrorType,
        *,
        status_code: int | None = None,
        request_id: str | None = None,
        retry_after: float | None = None,
        code: str | None = None,
    ) -> None:
        self.provider = provider
        self.error_type = error_type
        self.status_code = status_code
        self.request_id = request_id
        self.retry_after = retry_after
        self.code = code

        msg = f"{provider}: {error_type.value}, status={status_code}, code={code}, request_id={request_id}"
        super().__init__(msg)
