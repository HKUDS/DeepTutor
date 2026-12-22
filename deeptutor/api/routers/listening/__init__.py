"""Listening API router package aggregating session, caption, and analysis sub-routers."""

from fastapi import APIRouter

from deeptutor.api.routers.listening.analysis import router as analysis_router
from deeptutor.api.routers.listening.captions import router as captions_router
from deeptutor.api.routers.listening.sessions import router as sessions_router

router = APIRouter()
router.include_router(sessions_router)
router.include_router(captions_router)
router.include_router(analysis_router)

__all__ = ["router"]
