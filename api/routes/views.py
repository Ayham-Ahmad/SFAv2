import uuid
from datetime import datetime, timezone, timedelta
from pathlib import Path
from fastapi import APIRouter, Depends, Request, Query, HTTPException
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from typing import List

from ..deps import get_current_active_user, get_db
from ..database.models import User, SystemNotification
from ..database.events import CompanyCRUD, ModelConfigCRUD
from ..database.events.notification_events import NotificationCRUD
from ..constants import UserRole, MODEL_ROLE_TESTING
from backend.utils.responses import create_response
from backend.sfa_agent.llm_client.client import LOCAL_MODEL_ID

router = APIRouter(tags=["UI Views"])

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent

TEMPLATES_DIR = PROJECT_ROOT / "frontend" / "templates"

templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

@router.get("/role")
async def get_user_role(current_user: User = Depends(get_current_active_user), db = Depends(get_db)):
    company_name = None
    logo = None
    if current_user.company_id:
        company = CompanyCRUD.get_by_id(db, current_user.company_id)
        if company:
            company_name = company.company_name
            logo = company.logo
    return {"role": current_user.role, "company_name": company_name, "logo": logo}

@router.get("/partials/{file_name}", response_class=HTMLResponse)
async def serve_partial_html(request: Request, file_name: str):
    return templates.TemplateResponse(f"partials/{file_name}", {"request": request})


@router.get("/api/models/plans")
async def get_models_with_plans(
    current_user: User = Depends(get_current_active_user),
    db=Depends(get_db),
):
    rows = ModelConfigCRUD.get_active(db)
    return [
        {
            "model_id": m.model_id,
            "display_name": m.display_name,
            "plans": m.plans if isinstance(m.plans, list) else [],
        }
        for m in rows
    ]


@router.get("/api/models/available")
async def get_available_models(
    current_user: User = Depends(get_current_active_user),
    db=Depends(get_db),
):
    plan = "free"
    local_llm_enabled = False
    local_llm_config = {}
    if current_user.company_id:
        company = CompanyCRUD.get_by_id(db, current_user.company_id)
        if company:
            plan = company.plan or "free"
            local_llm_config = (company.settings or {}).get("local_llm_config", {}) or {}
            local_llm_enabled = local_llm_config.get("enabled", False)

    local_label = "local-llm"
    if local_llm_config:
        model_name = (local_llm_config.get("model_name") or "").strip()
        if model_name:
            local_label = model_name

    if current_user.role == UserRole.SUPERADMIN:
        models = [m for m in ModelConfigCRUD.get_superadmin_usable(db) if m.model_id != LOCAL_MODEL_ID]
        if local_llm_enabled:
            local_row = ModelConfigCRUD.get_by_model_id(db, LOCAL_MODEL_ID)
            if local_row and (local_row.active or local_row.role == MODEL_ROLE_TESTING):
                models.append(local_row)
    else:
        models = [m for m in ModelConfigCRUD.get_active_for_plan(db, plan) if m.model_id != LOCAL_MODEL_ID]
        if local_llm_enabled:
            local_row = ModelConfigCRUD.get_by_model_id(db, LOCAL_MODEL_ID)
            if local_row and local_row.active and isinstance(local_row.plans, list) and plan in local_row.plans:
                models.append(local_row)

    return [
        {
            "model_id": m.model_id,
            "display_name": local_label if m.model_id == LOCAL_MODEL_ID else m.display_name,
            "provider": m.provider,
            "input_price": m.input_price,
            "output_price": m.output_price,
            "context_window": m.context_window,
            "thinking_enabled": bool(getattr(m, "thinking_enabled", False)),
        }
        for m in models
    ]


class ContactForm(BaseModel):
    category: str
    subject: str
    message: str


CONTACT_CATEGORIES = {"bug", "feature", "question", "feedback", "message"}


@router.post("/api/contact")
async def contact_us(
    form: ContactForm,
    current_user: User = Depends(get_current_active_user),
    db=Depends(get_db),
):
    if form.category not in CONTACT_CATEGORIES:
        raise HTTPException(status_code=400, detail="Invalid category.")
    # Anti-spam: at most one message every 5 minutes and 3 messages per day.
    now = datetime.now(timezone.utc)
    recent = (
        db.query(SystemNotification)
        .filter(
            SystemNotification.source == "contact",
            SystemNotification.recipient_id == current_user.user_id,
            SystemNotification.created_at >= now - timedelta(minutes=5),
        )
        .first()
    )
    if recent:
        raise HTTPException(status_code=429, detail="You can send one message every 5 minutes. Please wait before trying again.")
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    day_count = (
        db.query(SystemNotification)
        .filter(
            SystemNotification.source == "contact",
            SystemNotification.recipient_id == current_user.user_id,
            SystemNotification.created_at >= day_start,
        )
        .count()
    )
    if day_count >= 3:
        raise HTTPException(status_code=429, detail="Daily contact message limit reached (3 per day).")
    level = "error" if form.category == "bug" else "info"
    label = form.category.upper().replace("_", " ")
    # Title line = category tag + subject; the body is kept separately so the
    # description renders line-by-line instead of one collapsed sentence.
    notification_msg = f"[{label}] {form.subject}"
    thread_id = str(uuid.uuid4())
    NotificationCRUD.create(
        db,
        message=notification_msg,
        level=level,
        source="contact",
        details=f"{form.message}\n\nFrom: {current_user.username} ({current_user.email})",
        entity_id=current_user.user_id,
        # Private to the super-admin dashboard; replies go back via the bell.
        scope="admin",
        recipient_id=current_user.user_id,
        thread_id=thread_id,
    )
    return create_response(True, "Message sent to the engineering team.")
