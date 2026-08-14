from fastapi import APIRouter, HTTPException, UploadFile, File, Query

from ..constants import UserRole
from ..deps import CurrentUser, DbSession
from ..database.schemas import UserOut, UserUpdate
from ..database.events import UserCRUD
from ..utils.file_upload import ALLOWED_AVATAR_TYPES
from ..utils.image_store import AVATAR_MAX_DIM, image_response, process_upload

router = APIRouter(prefix="/api/users", tags=["Users"])


@router.get("/me", response_model=UserOut)
async def read_users_me(current_user: CurrentUser):
    return current_user


@router.get("/check-username")
async def check_username(
    current_user: CurrentUser,
    db: DbSession,
    username: str = Query(...),
):
    existing = UserCRUD.get_by_username(db, username)
    if existing and existing.user_id != current_user.user_id:
        return {"available": False}
    return {"available": True}


@router.patch("/me", response_model=UserOut)
async def update_profile(
    updates: UserUpdate,
    current_user: CurrentUser,
    db: DbSession,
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
    current_user: CurrentUser,
    db: DbSession,
    file: UploadFile = File(...),
):
    blob = await process_upload(file, ALLOWED_AVATAR_TYPES, AVATAR_MAX_DIM)
    updated = UserCRUD.update(db, current_user.user_id, {"avatar": blob}, actor_id=current_user.user_id)
    return updated


@router.delete("/me/avatar", response_model=UserOut)
async def remove_avatar(
    current_user: CurrentUser,
    db: DbSession,
):
    updated = UserCRUD.update(db, current_user.user_id, {"avatar": None}, actor_id=current_user.user_id)
    return updated


@router.get("/{user_id}/avatar")
async def get_user_avatar(
    user_id: int,
    current_user: CurrentUser,
    db: DbSession,
):
    user = UserCRUD.get_by_id(db, user_id)
    if not user or not user.avatar:
        raise HTTPException(status_code=404, detail="No avatar.")
    if current_user.role != UserRole.SUPERADMIN and user.company_id != current_user.company_id:
        raise HTTPException(status_code=403, detail="Access denied.")
    return image_response(user.avatar)
