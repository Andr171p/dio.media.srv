from ddf.api.logging import RequestLoggingMiddleware
from ddf.api.observability import ObservabilityConfig, configure_observability, instrument_fastapi
from fastapi import FastAPI

from src.api import health
from src.api.exception_handlers import register_exception_handlers
from src.api.lifespan import lifespan
from src.api.routers import router


def create_app(*, observability_config: ObservabilityConfig | None = None) -> FastAPI:
    application = FastAPI(title="DIOS Media", lifespan=lifespan)

    resolved_observability = observability_config or ObservabilityConfig()
    application.state.observability = configure_observability(resolved_observability)

    register_exception_handlers(application)
    application.add_middleware(RequestLoggingMiddleware)

    application.include_router(health.router)
    application.include_router(router)

    instrument_fastapi(application, runtime=application.state.observability)
    return application


app = create_app()

__all__ = ["app", "create_app"]
