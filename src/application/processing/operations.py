from collections.abc import Callable

from src.domain.assets import Asset
from src.domain.processing.types import JsonObject

from .dtos import ProcessingRequest, ProcessingSpec
from .exceptions import UnsupportedProcessingOperationError

type ProcessingPreparer = Callable[[Asset, JsonObject], ProcessingRequest]

_operations: dict[tuple[str, int], ProcessingPreparer] = {}


def register_operation[S: ProcessingSpec](
    operation: str,
    spec_type: type[S],
    *,
    schema_version: int = 1,
    processor_version: str = "1",
    result_version: int = 1,
) -> Callable[[Callable[[Asset, S], JsonObject]], Callable[[Asset, S], JsonObject]]:
    def decorator(prepare: Callable[[Asset, S], JsonObject]) -> Callable[[Asset, S], JsonObject]:
        key = (operation, schema_version)

        if key in _operations:
            raise ValueError(f"Processing operation already registered: {key}")

        def prepare_request(asset: Asset, params: JsonObject) -> ProcessingRequest:
            spec = spec_type.model_validate(params)
            execution = prepare(asset, spec) if prepare is not None else {}

            return ProcessingRequest(
                operation=operation,
                spec=spec,
                execution=execution,
                schema_version=schema_version,
                processor_version=processor_version,
                result_version=result_version,
            )

        _operations[key] = prepare_request
        return prepare

    return decorator


def resolve_operation(operation: str, schema_version: int = 1) -> ProcessingPreparer:
    if (prepare := _operations.get((operation, schema_version))) is None:
        raise UnsupportedProcessingOperationError(f"Unsupported processing operation: {operation!r}")

    return prepare


def clear_operations() -> None:
    _operations.clear()


__all__ = ["clear_operations", "register_operation", "resolve_operation"]
