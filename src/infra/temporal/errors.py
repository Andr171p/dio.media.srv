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

        raise ApplicationError(
            f"Inference provider error: {error.error_type.value}",
            type=f"ProviderError:{error.error_type.value}",
            non_retryable=not retryable,
        ) from None


__all__ = ["handle_provider_errors"]
