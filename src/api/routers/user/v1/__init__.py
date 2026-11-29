from fastapi import APIRouter

from . import assets, uploads

router = APIRouter(prefix="/v1")

router.include_router(assets.router)
router.include_router(uploads.router)

__all__ = ["router"]
