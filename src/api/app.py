from ddf.api.logging import RequestLoggingMiddleware
from ddf.api.observability import ObservabilityConfig, configure_observability, instrument_fastapi
from fastapi import FastAPI

from src.api import health
from src.api.exception_handlers import register_exception_handlers
from src.api.lifespan import lifespan
from src.api.routers import router

app = FastAPI(title="DIOS Media", lifespan=lifespan)

observability_config = ObservabilityConfig()
app.state.observability = configure_observability(observability_config)

register_exception_handlers(app)
app.add_middleware(RequestLoggingMiddleware)

app.include_router(health.router)
app.include_router(router)

instrument_fastapi(app, runtime=app.state.observability)

__all__ = ["app"]
