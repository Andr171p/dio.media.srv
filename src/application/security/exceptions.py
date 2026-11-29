
class ScannerError(Exception):
    pass


class ScannerUnavailableError(ScannerError):
    """Антивирус сканер временно не доступен."""


class ScannerProtocolError(ScannerError):
    """Неожидаемый ответ от антивирус-сканера."""


class ScannerLimitExceededError(ScannerError):
    """Объем содержимого превышает допустимые для сканирования лимиты."""
