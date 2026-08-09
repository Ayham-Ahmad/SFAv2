from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile, File
from sqlalchemy.orm import Session
from sqlalchemy import func
from typing import List
from pydantic import BaseModel
import sentry_sdk
import httpx

from ..deps import get_db, check_admin_access
from ..constants import UserRole, CompanyPlan
from ..plans import PLAN_LIMITS, PLAN_PRICING
from ..database.models import User, TentDatabase, Company
from ..database.schemas import (
    UserCreate, UserOut, UserUpdate,
    CompanyUpdate, CompanyOut, PlanLimits
)
from ..database.events import UserCRUD, CompanyCRUD, NotificationCRUD
from ..utils.file_upload import save_upload, delete_file, ALLOWED_LOGO_TYPES
from ..utils.net_safety import validate_local_llm_url
from backend.utils.encryption import decrypt_local_llm_config
from backend.utils.responses import create_response
from api.config import settings

router = APIRouter(prefix="/api/admin", tags=["Company Administration"])

# --- COMPANY SETTINGS ---

@router.get("/company", response_model=CompanyOut)
async def get_my_company(
    current_user: User = Depends(check_admin_access),
    db: Session = Depends(get_db)
):
    company = CompanyCRUD.get_by_id(db, current_user.company_id)
    if not company:
        raise HTTPException(status_code=404, detail="Company not found")

    company.databases_count = db.query(func.count(TentDatabase.db_id)).filter(
        TentDatabase.company_id == company.company_id,
    ).scalar()

    company.managers_count = db.query(func.count(User.user_id)).filter(
        User.company_id == company.company_id,
    ).scalar()

    tents = db.query(TentDatabase).filter(
        TentDatabase.company_id == company.company_id,
    ).all()

    total_tables = 0
    total_storage = 0.0
    for tent in tents:
        schema = tent.cached_schema or {}
        total_tables += schema.get("total_tables", 0)
        if tent.db_type in ("csv", "sqlite"):
            total_storage += schema.get("total_size_mb", 0.0)

    company.total_tables_count = total_tables
    company.total_storage_mb = round(total_storage, 2)

    return company

class PlanCatalogItem(BaseModel):
    name: str
    limits: PlanLimits
    price_monthly: int
    price_yearly: int

class PlansOut(BaseModel):
    plans: List[PlanCatalogItem]

@router.get("/plans", response_model=PlansOut)
async def get_plan_catalog(
    current_user: User = Depends(check_admin_access),
    db: Session = Depends(get_db)
):
    """The full plan catalog (limits + pricing), so the billing page never
    duplicates plan values in the frontend."""
    plans = []
    for plan in (CompanyPlan.FREE, CompanyPlan.PRO, CompanyPlan.ULTRA):
        limits = PLAN_LIMITS.get(plan, PLAN_LIMITS[CompanyPlan.FREE])
        price = PLAN_PRICING.get(plan, {"monthly": 0, "yearly": 0})
        plans.append(PlanCatalogItem(
            name=plan.value,
            limits=PlanLimits(**limits),
            price_monthly=price["monthly"],
            price_yearly=price["yearly"],
        ))
    return PlansOut(plans=plans)

@router.patch("/company", response_model=CompanyOut)
async def update_my_company(
    request: CompanyUpdate,
    current_user: User = Depends(check_admin_access),
    db: Session = Depends(get_db)
):
    """Update company-wide settings."""
    return CompanyCRUD.update(db, current_user.company_id, request, actor_id=current_user.user_id)

class CompanyPlanUpdate(BaseModel):
    plan: CompanyPlan

@router.patch("/company/plan", response_model=CompanyOut)
async def change_my_company_plan(
    payload: CompanyPlanUpdate,
    current_user: User = Depends(check_admin_access),
    db: Session = Depends(get_db),
):
    """Self-service plan change from the admin billing page."""
    company = CompanyCRUD.get_by_id(db, current_user.company_id)
    if not company:
        raise HTTPException(status_code=404, detail="Company not found")
    return CompanyCRUD.update(db, company.company_id, {"plan": payload.plan}, actor_id=current_user.user_id)

@router.post("/company/test-local-llm")
async def test_local_llm(
    current_user: User = Depends(check_admin_access),
    db: Session = Depends(get_db)
):
    company = CompanyCRUD.get_by_id(db, current_user.company_id)
    if not company:
        raise HTTPException(status_code=404, detail="Company not found")

    llm_config = decrypt_local_llm_config(
        (company.settings or {}).get("local_llm_config", {})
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
    except Exception as e:
        sentry_sdk.capture_exception(e)
        return create_response(False, f"Error: {str(e)}")

# --- USER MANAGEMENT ---

@router.get("/users", response_model=List[UserOut])
async def list_company_users(
    current_user: User = Depends(check_admin_access), 
    db: Session = Depends(get_db),
    skip: int = Query(default=0, ge=0, description="Number of records to skip"),
    limit: int = Query(default=50, ge=1, le=settings.ADMIN_PAGE_MAX_LIMIT, description="Max records to return"),
):
    return UserCRUD.get_all_by_company(db, current_user.company_id, skip=skip, limit=limit)

@router.post("/users", response_model=UserOut)
async def create_company_user(
    user_data: UserCreate, 
    current_user: User = Depends(check_admin_access), 
    db: Session = Depends(get_db)
):
    user_data.company_id = current_user.company_id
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
    current_user: User = Depends(check_admin_access),
    db: Session = Depends(get_db)
):
    target_user = UserCRUD.get_by_id(db, user_id)
    if not target_user or target_user.company_id != current_user.company_id:
        raise HTTPException(status_code=403, detail="User not found or access denied")
    if current_user.role != UserRole.SUPERADMIN:
        if user_data.role is not None or user_data.password is not None:
            raise HTTPException(status_code=403, detail="Only a super admin can change role or password.")
        if current_user.role == UserRole.MANAGER and user_data.is_active is not None:
            raise HTTPException(status_code=403, detail="Only a company admin or super admin can change active status.")
        if user_data.is_active is False and user_id == current_user.user_id:
            raise HTTPException(status_code=400, detail="You cannot deactivate your own account.")
    return UserCRUD.update(db, user_id, user_data, actor_id=current_user.user_id)

@router.delete("/users/{user_id}")
async def delete_company_user(
    user_id: int, 
    current_user: User = Depends(check_admin_access), 
    db: Session = Depends(get_db)
):
    if user_id == current_user.user_id:
        raise HTTPException(status_code=400, detail="Self-deletion is not permitted.")  
    target_user = UserCRUD.get_by_id(db, user_id)
    if not target_user or target_user.company_id != current_user.company_id:
        raise HTTPException(status_code=403, detail="User not found or access denied.")  
    success = UserCRUD.delete(db, user_id, actor_id=current_user.user_id)
    return create_response(success, "User removed")

@router.post("/company/logo", response_model=CompanyOut)
async def upload_company_logo(
    file: UploadFile = File(...),
    current_user: User = Depends(check_admin_access),
    db: Session = Depends(get_db),
):
    company = CompanyCRUD.get_by_id(db, current_user.company_id)
    if not company:
        raise HTTPException(status_code=404, detail="Company not found")
    if company.logo:
        delete_file(company.logo)
    path = await save_upload(file, subfolder="logos", prefix=f"company_{company.company_id}", allowed_types=ALLOWED_LOGO_TYPES)
    updated = CompanyCRUD.update(db, company.company_id, {"logo": path}, actor_id=current_user.user_id)
    return updated


@router.delete("/company/logo", response_model=CompanyOut)
async def remove_company_logo(
    current_user: User = Depends(check_admin_access),
    db: Session = Depends(get_db),
):
    company = CompanyCRUD.get_by_id(db, current_user.company_id)
    if not company:
        raise HTTPException(status_code=404, detail="Company not found")
    if company.logo:
        delete_file(company.logo)
    updated = CompanyCRUD.update(db, company.company_id, {"logo": None}, actor_id=current_user.user_id)
    return updated