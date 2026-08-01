from fastapi import APIRouter, Depends, UploadFile, File, Query
from sqlalchemy.orm import Session

from ..deps import get_db, get_current_active_user
from ..database.models import User
from ..database.schemas import UserOut, UserUpdate
from ..database.events import UserCRUD
from ..utils.file_upload import save_upload, delete_file, ALLOWED_AVATAR_TYPES

router = APIRouter(prefix="/api/users", tags=["Users"])


@router.get("/me", response_model=UserOut)
async def read_users_me(current_user: User = Depends(get_current_active_user)):
    return current_user


@router.get("/check-username")
async def check_username(
    username: str = Query(...),
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    existing = UserCRUD.get_by_username(db, username)
    if existing and existing.user_id != current_user.user_id:
        return {"available": False}
    return {"available": True}


@router.patch("/me", response_model=UserOut)
async def update_profile(
    updates: UserUpdate,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    allowed_fields = {"username", "ui_prefs"}
    filtered = {k: v for k, v in updates.model_dump(exclude_unset=True).items() if k in allowed_fields}

    if "ui_prefs" in filtered and current_user.ui_prefs:
        existing = dict(current_user.ui_prefs)
        existing.update(filtered["ui_prefs"])
        filtered["ui_prefs"] = existing

    updated = UserCRUD.update(db, current_user.user_id, filtered, actor_id=current_user.user_id)
    return updated


@router.post("/me/avatar", response_model=UserOut)
async def upload_avatar(
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    if current_user.avatar:
        delete_file(current_user.avatar)
    path = await save_upload(file, subfolder="avatars", prefix=f"user_{current_user.user_id}", allowed_types=ALLOWED_AVATAR_TYPES)
    updated = UserCRUD.update(db, current_user.user_id, {"avatar": path}, actor_id=current_user.user_id)
    return updated


@router.delete("/me/avatar", response_model=UserOut)
async def remove_avatar(
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    if current_user.avatar:
        delete_file(current_user.avatar)
    updated = UserCRUD.update(db, current_user.user_id, {"avatar": None}, actor_id=current_user.user_id)
    return updated
