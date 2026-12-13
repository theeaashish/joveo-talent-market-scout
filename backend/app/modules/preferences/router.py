from fastapi import APIRouter, Request

from app.agent.schemas.intake import PreferenceSnapshot
from app.api.dependencies import Owner
from app.modules.preferences.service import PreferenceUpdate

router = APIRouter(prefix="/preferences", tags=["preferences"])


@router.get("")
async def read(request: Request, owner: Owner) -> PreferenceSnapshot:
    """Return the authenticated owner's saved market preferences."""
    return await request.app.state.preferences.read(owner)


@router.put("")
async def save(request: Request, owner: Owner, body: PreferenceUpdate) -> PreferenceUpdate:
    """Persist the authenticated owner's default market currency preference."""
    await request.app.state.preferences.save(owner, body)

    return body


@router.delete("", status_code=204)
async def clear(request: Request, owner: Owner) -> None:
    """Delete the authenticated owner's saved market preferences."""
    await request.app.state.preferences.clear(owner)
