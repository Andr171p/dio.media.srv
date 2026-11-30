from http import HTTPStatus

from ddf.application.exceptions import ApplicationError


class ScannerError(Exception):
    pass


class ScannerUnavailableError(ScannerError):
    """Антивирус сканер временно не доступен."""


class ScannerProtocolError(ScannerError):
    """Неожидаемый ответ от антивирус-сканера."""


class ScannerLimitExceededError(ScannerError):
    """Объем содержимого превышает допустимые для сканирования лимиты."""


class SecurityReportConflictError(ApplicationError):
    status_code = HTTPStatus.CONFLICT
    error_code = "security_report_conflict"

    def __init__(
        self, message: str = "Security report conflict, asset already in READY or REJECTED.",
    ) -> None:
        super().__init__(message)


class SecurityPolicyChangedError(ApplicationError):
    status_code = HTTPStatus.CONFLICT
    error_code = "security_policy_changed"

    def __init__(self, message: str = "Security policy has changed.") -> None:
        super().__init__(message)
