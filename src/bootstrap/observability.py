from collections.abc import Iterator
from contextlib import contextmanager

from ddf.api.observability import ObservabilityConfig, configure_observability
from ddf.infra.logging import LoggingConfig, configure_logging


@contextmanager
def process_observability() -> Iterator[None]:
    configure_logging(LoggingConfig())
    runtime = configure_observability(ObservabilityConfig())
    try:
        yield
    finally:
        if runtime is not None:
            runtime.shutdown()
