from fastapi import FastAPI

from src.api.exception_handlers import register_exception_handlers
from src.api.lifespan import lifespan
from src.api.routers import router

app = FastAPI(title="DIOS Media", lifespan=lifespan)

register_exception_handlers(app)

app.include_router(router)

__all__ = ["app"]
