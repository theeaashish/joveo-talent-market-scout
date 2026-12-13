from fastapi import APIRouter

from app.modules.preferences.router import router as preferences_router
from app.modules.research.router import router as research_router

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(research_router)
api_router.include_router(preferences_router)
