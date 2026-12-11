from collections.abc import Iterator
from contextlib import contextmanager

from temporalio.exceptions import ApplicationError

from src.application.inference.provider_errors import ProviderError, ProviderErrorType
from src.infra.observability import media_metrics


@contextmanager
def handle_provider_errors(*, read_only: bool = False) -> Iterator[None]:
    try:
        yield
    except ProviderError as error:
        media_metrics.provider_error(provider=error.provider, error_type=error.error_type.value)
        retryable = read_only and error.error_type == ProviderErrorType.UNAVAILABLE

        details = [error.error_type.value]
        if error.code is not None:
            details.append(f"code={error.code}")
        if error.status_code is not None:
            details.append(f"status={error.status_code}")
        if error.request_id is not None:
            details.append(f"request_id={error.request_id}")

        raise ApplicationError(
            f"Inference provider error: {', '.join(details)}",
            type=f"ProviderError:{error.error_type.value}",
            non_retryable=not retryable,
        ) from None


__all__ = ["handle_provider_errors"]
