from fastapi import APIRouter

from . import assets, processing, uploads

router = APIRouter(prefix="/v1")

router.include_router(assets.router)
router.include_router(processing.router)
router.include_router(uploads.router)

__all__ = ["router"]
