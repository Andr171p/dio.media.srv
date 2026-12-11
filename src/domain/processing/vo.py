from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ProcessingFailure:
    """Причина завершения задачи, содержит безопасное для хранения и отображения описание."""

    code: str
    message: str | None = None
