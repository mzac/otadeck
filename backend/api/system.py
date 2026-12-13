from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from backend import config
from backend.auth import get_current_user
from backend.models import User
from backend.updates import UpdateChecker

router = APIRouter(prefix="/api/system", tags=["system"])


def get_update_checker(request: Request) -> UpdateChecker:
    checker = getattr(request.app.state, "updates", None)
    if checker is None:
        checker = request.app.state.updates = UpdateChecker()
    return checker


@router.get("/version")
async def version(checker: UpdateChecker = Depends(get_update_checker), _user: User = Depends(get_current_user)):
    """Running version, and the latest GitHub release when the check is on."""
    return await checker.status(config.VERSION)
