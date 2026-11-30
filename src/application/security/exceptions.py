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
        self,
        message: str = "Security report conflict, asset already in READY or REJECTED.",
    ) -> None:
        super().__init__(message)


class SecurityPolicyError(Exception):
    """Security policy requirements are not satisfied."""


class SecurityPolicyChangedError(SecurityPolicyError):
    """Content was checked under another policy."""


class SecurityReportExpiredError(SecurityPolicyError):
    """Security report is no longer suitable for publication."""


class SecurityReportInvalidError(SecurityPolicyError):
    """Security report does not satisfy required invariants."""


class StaleSignatureDatabaseError(SecurityPolicyError):
    """Scanner signature database is outdated."""


class SecurityFileSizeExceededError(SecurityPolicyError):
    """Content exceeds the supported scanning policy."""
