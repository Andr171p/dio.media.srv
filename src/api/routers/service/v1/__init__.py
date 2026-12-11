from fastapi import APIRouter

from . import processing

router = APIRouter(prefix="/v1")

router.include_router(processing.router)

__all__ = ["router"]
