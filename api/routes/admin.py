
import httpx
import sentry_sdk
from fastapi import APIRouter, HTTPException, UploadFile
from pydantic import BaseModel

from backend.utils.encryption import decrypt_local_llm_config
from backend.utils.responses import create_response

from ..constants import UserRole
from ..database.events import CompanyCRUD, SystemNotificationCRUD, UserCRUD
from ..database.schemas import (
    CompanyOut,
    CompanyPlanUpdate,
    CompanyUpdate,
    PlanLimits,
    UserCreate,
    UserOut,
    UserUpdate,
)
from ..deps import AdminSuperAdminUser, DbSession, RequiredCompany
from ..plans import plan_catalog
from ..utils.file_upload import ALLOWED_IMAGE_TYPES
from ..utils.image_store import LOGO_MAX_WIDTH, process_upload
from ..utils.net_safety import validate_local_llm_url

router = APIRouter(prefix="/api/admin", tags=["Company Administration"])

# --- COMPANY SETTINGS ---

@router.get("/company", response_model=CompanyOut)
async def get_my_company(
    current_user: AdminSuperAdminUser,
    current_company: RequiredCompany,
    db: DbSession
):
    return current_company

class PlanCatalogItem(BaseModel):
    name: str
    limits: PlanLimits
    price_monthly: int
    price_yearly: int

class PlansOut(BaseModel):
    plans: list[PlanCatalogItem]

@router.get("/plans", response_model=PlansOut)
async def get_plan_catalog(
    current_user: AdminSuperAdminUser,
):
    """The full plan catalog (limits + pricing), so the billing page never
    duplicates plan values in the frontend."""
    return PlansOut(plans=[
        PlanCatalogItem(
            name=item["name"],
            limits=PlanLimits(**item["limits"]),
            price_monthly=item["price_monthly"],
            price_yearly=item["price_yearly"],
        )
        for item in plan_catalog()
    ])

@router.patch("/company", response_model=CompanyOut)
async def update_my_company(
    request: CompanyUpdate,
    current_user: AdminSuperAdminUser,
    current_company: RequiredCompany,
    db: DbSession
):
    """Update company-wide settings."""
    updated = CompanyCRUD.update(db, current_company.company_id, request, actor_id=current_user.user_id)
    if not updated:
        raise HTTPException(status_code=500, detail="Failed to update company.")
    return updated

@router.patch("/company/plan", response_model=CompanyOut)
async def change_my_company_plan(
    payload: CompanyPlanUpdate,
    current_user: AdminSuperAdminUser,
    current_company: RequiredCompany,
    db: DbSession,
):
    """Self-service plan change from the admin billing page."""
    updated = CompanyCRUD.update(db, current_company.company_id, {"plan": payload.plan}, actor_id=current_user.user_id)
    if not updated:
        raise HTTPException(status_code=500, detail="Failed to update plan.")
    # A downgrade can leave the company over quota (usage was fine on the old
    # plan). Refresh the plan gate so the 5-day grace clock starts and managers
    # get bell-notified right away; the block notification only fires once the
    # grace period expires without the company fixing usage.
    CompanyCRUD.plan_gate(db, current_company)
    SystemNotificationCRUD.notify_plan_over_limit(
        db, current_company, CompanyCRUD.get_managers_ids(db, current_company.company_id)
    )
    return updated

@router.post("/company/test-local-llm")
async def test_local_llm(
    current_user: AdminSuperAdminUser,
    current_company: RequiredCompany,
    db: DbSession
):
    llm_config = decrypt_local_llm_config(
        (current_company.settings or {}).get("local_llm_config", {})
    )
    if not llm_config.get("enabled"):
        raise HTTPException(status_code=400, detail="Local LLM is not enabled.")

    base_url = llm_config.get("base_url", "").rstrip("/")
    model_name = llm_config.get("model_name", "llama3")
    api_key = llm_config.get("api_key")

    url_error = validate_local_llm_url(base_url)
    if url_error:
        return create_response(False, f"Invalid local-LLM URL: {url_error}")

    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    payload = {
        "model": model_name,
        "messages": [{"role": "user", "content": "Say OK"}],
        "max_tokens": 5,
    }

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                f"{base_url}/v1/chat/completions",
                json=payload,
                headers=headers,
            )
            if resp.status_code == 200:
                return create_response(True, "Connection successful.")
            else:
                return create_response(False, f"Server returned {resp.status_code}: {resp.text[:200]}")
    except httpx.ConnectError:
        return create_response(False, f"Cannot connect to {base_url}. Is the server running?")
    except httpx.TimeoutException:
        return create_response(False, f"Connection to {base_url} timed out.")
    except httpx.HTTPError as e:
        sentry_sdk.capture_exception(e)
        return create_response(False, f"Request error: {e!s}")

# --- USER MANAGEMENT ---

@router.get("/users", response_model=list[UserOut])
async def list_company_users(
    current_user: AdminSuperAdminUser,
    current_company: RequiredCompany,
    db: DbSession,
):
    return UserCRUD.get_all_by_company(db, current_company.company_id)

@router.post("/users", response_model=UserOut)
async def create_company_user(
    user_data: UserCreate, 
    current_user: AdminSuperAdminUser,
    current_company: RequiredCompany, 
    db: DbSession
):
    user_data.company_id = current_company.company_id
    if current_user.role != UserRole.SUPERADMIN:
        user_data.role = UserRole.MANAGER
    try:
        return UserCRUD.create(db, user_data, actor_id=current_user.user_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

@router.patch("/users/{user_id}", response_model=UserOut)
async def update_company_user(
    user_id: int,
    user_data: UserUpdate,
    current_user: AdminSuperAdminUser,
    current_company: RequiredCompany,
    db: DbSession
):
    target_user = UserCRUD.get_by_id(db, user_id)
    if not target_user or target_user.company_id != current_company.company_id:
        raise HTTPException(status_code=403, detail="User not found or access denied")
    if current_user.role != UserRole.SUPERADMIN:
        if user_data.role is not None or user_data.password is not None:
            raise HTTPException(status_code=403, detail="Only a super admin can change role or password.")
        if current_user.role == UserRole.MANAGER and user_data.is_active is not None:
            raise HTTPException(status_code=403, detail="Only a company admin or super admin can change active status.")
        if user_data.is_active is False and user_id == current_user.user_id:
            raise HTTPException(status_code=400, detail="You cannot deactivate your own account.")
    updated = UserCRUD.update(db, user_id, user_data, actor_id=current_user.user_id)
    if not updated:
        raise HTTPException(status_code=500, detail="Failed to update user.")
    return updated

@router.delete("/users/{user_id}")
async def delete_company_user(
    user_id: int, 
    current_user: AdminSuperAdminUser,
    current_company: RequiredCompany, 
    db: DbSession
):
    if user_id == current_user.user_id:
        raise HTTPException(status_code=400, detail="Self-deletion is not permitted.")  
    target_user = UserCRUD.get_by_id(db, user_id)
    if not target_user or target_user.company_id != current_company.company_id:
        raise HTTPException(status_code=403, detail="User not found or access denied.")  
    success = UserCRUD.delete(db, user_id, actor_id=current_user.user_id)
    if not success:
        raise HTTPException(status_code=404, detail="User not found.")
    return create_response(True, "User removed")

@router.post("/company/logo", response_model=CompanyOut)
async def upload_company_logo(
    current_user: AdminSuperAdminUser,
    current_company: RequiredCompany,
    db: DbSession,
    file: UploadFile | None = None,
):
    if file is None:
        raise HTTPException(status_code=400, detail="No file uploaded.")
    blob = await process_upload(file, ALLOWED_IMAGE_TYPES, LOGO_MAX_WIDTH, by_width=True)
    updated = CompanyCRUD.update(db, current_company.company_id, {"logo": blob}, actor_id=current_user.user_id)
    if not updated:
        raise HTTPException(status_code=500, detail="Failed to save logo.")
    return updated


@router.delete("/company/logo", response_model=CompanyOut)
async def remove_company_logo(
    current_user: AdminSuperAdminUser,
    current_company: RequiredCompany,
    db: DbSession,
):
    updated = CompanyCRUD.update(db, current_company.company_id, {"logo": None}, actor_id=current_user.user_id)
    if not updated:
        raise HTTPException(status_code=500, detail="Failed to remove logo.")
    return updated