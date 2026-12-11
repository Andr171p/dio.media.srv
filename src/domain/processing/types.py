from enum import StrEnum

type JsonValue = str | int | float | bool | list["JsonValue"] | dict[str, "JsonValue"] | None

type JsonObject = dict[str, JsonValue]


class ProcessingStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    CANCELLING = "cancelling"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"

    @property
    def is_terminal(self) -> bool:
        return self in {self.SUCCEEDED, self.FAILED, self.CANCELLED}


__all__ = ["JsonObject", "JsonValue", "ProcessingStatus"]
