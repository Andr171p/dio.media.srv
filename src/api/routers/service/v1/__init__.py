from fastapi import APIRouter

from . import assets, processing

router = APIRouter(prefix="/v1")

router.include_router(assets.router)
router.include_router(processing.router)

__all__ = ["router"]
