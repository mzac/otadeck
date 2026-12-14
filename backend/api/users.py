from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.api.auth import MIN_PASSWORD_LENGTH, clear_default_login
from backend.auth import create_access_token, hash_password, require_admin, set_auth_cookie
from backend.database import get_db
from backend.deps import get_streams
from backend.hdhomerun.streams import StreamManager
from backend.models import User
from backend.permissions import Principal

router = APIRouter(prefix="/api/users", tags=["users"])

ROLES = ("admin", "viewer")


class CreateUserRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.@-]+$")
    password: str = Field(min_length=MIN_PASSWORD_LENGTH)
    role: str = "viewer"


class UpdateUserRequest(BaseModel):
    role: str | None = None
    is_active: bool | None = None
    password: str | None = Field(default=None, min_length=MIN_PASSWORD_LENGTH)


def _out(u: User) -> dict:
    return {"id": u.id, "username": u.username, "role": u.role, "is_active": u.is_active}


async def _active_admin_count(db: AsyncSession) -> int:
    return (
        await db.scalar(select(func.count()).select_from(User).where(User.role == "admin", User.is_active.is_(True)))
        or 0
    )


@router.get("")
async def list_users(db: AsyncSession = Depends(get_db), _admin: Principal = Depends(require_admin)):
    users = (await db.execute(select(User).order_by(User.id))).scalars().all()
    return {"users": [_out(u) for u in users]}


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_user(
    body: CreateUserRequest, db: AsyncSession = Depends(get_db), _admin: Principal = Depends(require_admin)
):
    if body.role not in ROLES:
        raise HTTPException(status_code=422, detail="role must be 'admin' or 'viewer'")
    if (await db.execute(select(User).where(User.username == body.username))).scalar_one_or_none():
        raise HTTPException(status_code=409, detail="Username already exists")
    user = User(username=body.username, hashed_password=hash_password(body.password), role=body.role)
    db.add(user)
    await db.commit()
    return _out(user)


@router.put("/{user_id}")
async def update_user(
    user_id: int,
    body: UpdateUserRequest,
    response: Response,
    db: AsyncSession = Depends(get_db),
    admin: Principal = Depends(require_admin),
    manager: StreamManager = Depends(get_streams),
):
    user = await db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    if body.role is not None and body.role not in ROLES:
        raise HTTPException(status_code=422, detail="role must be 'admin' or 'viewer'")
    me = user.id == admin.user.id
    if me and body.role is not None and body.role != user.role:
        raise HTTPException(status_code=409, detail="You can't change your own role")
    if me and body.is_active is False:
        raise HTTPException(status_code=409, detail="You can't disable your own account")
    demoting = (body.role is not None and body.role != "admin") or body.is_active is False
    if user.is_admin and user.is_active and demoting and await _active_admin_count(db) <= 1:
        raise HTTPException(status_code=409, detail="Can't remove the last admin")
    if body.role is not None:
        user.role = body.role
    if body.is_active is not None:
        user.is_active = body.is_active
    if body.password:
        user.hashed_password = hash_password(body.password)
        user.must_change_password = not me
        await clear_default_login(db, user)
    await db.commit()
    if body.password and me:
        set_auth_cookie(response, create_access_token(user))
    if body.is_active is False:
        await manager.stop_user(user.username)
    return _out(user)


@router.delete("/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_user(
    user_id: int,
    db: AsyncSession = Depends(get_db),
    admin: Principal = Depends(require_admin),
    manager: StreamManager = Depends(get_streams),
):
    user = await db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    if user.id == admin.user.id:
        raise HTTPException(status_code=409, detail="You can't delete your own account")
    if user.is_admin and user.is_active and await _active_admin_count(db) <= 1:
        raise HTTPException(status_code=409, detail="Can't remove the last admin")
    username = user.username
    await db.delete(user)
    await db.commit()
    await manager.stop_user(username)
