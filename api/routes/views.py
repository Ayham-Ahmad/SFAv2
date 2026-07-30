from pathlib import Path
from fastapi import APIRouter, Depends, Request, Query
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from typing import List

from ..deps import get_current_active_user, get_db
from ..database.models import User
from ..database.events import CompanyCRUD, ModelConfigCRUD

router = APIRouter(tags=["UI Views"])

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent

TEMPLATES_DIR = PROJECT_ROOT / "frontend" / "templates"

templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

@router.get("/role")
async def get_user_role(current_user: User = Depends(get_current_active_user), db = Depends(get_db)):
    company_name = None
    if current_user.company_id:
        company = CompanyCRUD.get_by_id(db, current_user.company_id)
        if company:
            company_name = company.company_name
    return {"role": current_user.role, "company_name": company_name}

@router.get("/partials/{file_name}", response_class=HTMLResponse)
async def serve_partial_html(request: Request, file_name: str):
    return templates.TemplateResponse(f"partials/{file_name}", {"request": request})


@router.get("/api/models/available")
async def get_available_models(
    current_user: User = Depends(get_current_active_user),
    db=Depends(get_db),
):
    plan = "free"
    local_llm_enabled = False
    if current_user.company_id:
        company = CompanyCRUD.get_by_id(db, current_user.company_id)
        if company:
            plan = company.plan or "free"
            local_llm_config = (company.settings or {}).get("local_llm_config", {})
            local_llm_enabled = local_llm_config.get("enabled", False) if local_llm_config else False
    models = ModelConfigCRUD.get_active_for_plan(db, plan)

    return [
        {
            "model_id": m.model_id,
            "display_name": m.display_name,
            "provider": m.provider,
            "input_price": m.input_price,
            "output_price": m.output_price,
            "context_window": m.context_window,
        }
        for m in models if m.model_id != "local-llm" or local_llm_enabled
    ]
