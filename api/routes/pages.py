from fastapi import APIRouter, Request, Depends
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from ..deps import get_current_active_user, check_super_admin_access, check_admin_access
from ..database.models import User

router = APIRouter(tags=["Pages"])
templates = Jinja2Templates(directory="frontend/templates")


def _page(request: Request, template: str, **ctx):
    return templates.TemplateResponse(template, {"request": request, **ctx})


# ── Public ────────────────────────────────────────────────────────────────────

@router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request):
    return _page(request, "login.html")


@router.get("/", response_class=HTMLResponse)
async def root():
    return RedirectResponse(url="/login")


@router.get("/forgot-password", response_class=HTMLResponse)
async def forgot_password_page(request: Request):
    return _page(request, "forgot_password.html")


@router.get("/reset-password", response_class=HTMLResponse)
async def reset_password_page(request: Request):
    return _page(request, "reset_password.html")


# ── Shared (all authenticated roles) ─────────────────────────────────────────

@router.get("/company/dashboard", response_class=HTMLResponse)
async def company_dashboard(
    request: Request,
    current_user: User = Depends(get_current_active_user)
):
    return _page(request, "dashboard.html")


@router.get("/analytics", response_class=HTMLResponse)
async def analytics_page(
    request: Request,
    current_user: User = Depends(get_current_active_user)
):
    return _page(request, "analytics.html")


@router.get("/profile", response_class=HTMLResponse)
async def profile_page(
    request: Request,
    current_user: User = Depends(get_current_active_user)
):
    return _page(request, "profile.html")


# ── Admin ─────────────────────────────────────────────────────────────────────

@router.get("/admin/settings", response_class=HTMLResponse)
async def admin_settings(
    request: Request,
    current_user: User = Depends(check_admin_access)
):
    return _page(request, "admin/settings.html")


@router.get("/admin/tents", response_class=HTMLResponse)
async def admin_tents(
    request: Request,
    current_user: User = Depends(check_admin_access)
):
    return _page(request, "admin/tents.html")


@router.get("/admin/team", response_class=HTMLResponse)
async def admin_team(
    request: Request,
    current_user: User = Depends(check_admin_access)
):
    return _page(request, "admin/team.html")


@router.get("/admin/billing", response_class=HTMLResponse)
async def admin_billing(
    request: Request,
    current_user: User = Depends(check_admin_access)
):
    return _page(request, "admin/billing.html")


# ── Super admin ───────────────────────────────────────────────────────────────

@router.get("/super-admin/dashboard", response_class=HTMLResponse)
async def super_dashboard(
    request: Request,
    current_user: User = Depends(check_super_admin_access)
):
    return _page(request, "super_admin/dashboard.html")


@router.get("/super-admin/companies", response_class=HTMLResponse)
async def super_companies(
    request: Request,
    current_user: User = Depends(check_super_admin_access)
):
    return _page(request, "super_admin/companies.html")


@router.get("/super-admin/users", response_class=HTMLResponse)
async def super_users(
    request: Request,
    current_user: User = Depends(check_super_admin_access)
):
    return _page(request, "super_admin/users.html")


@router.get("/super-admin/usage", response_class=HTMLResponse)
async def super_usage(
    request: Request,
    current_user: User = Depends(check_super_admin_access)
):
    return _page(request, "super_admin/usage.html")


@router.get("/super-admin/models", response_class=HTMLResponse)
async def super_models(
    request: Request,
    current_user: User = Depends(check_super_admin_access)
):
    return _page(request, "super_admin/models.html")


@router.get("/super-admin/announcements", response_class=HTMLResponse)
async def super_announcements(
    request: Request,
    current_user: User = Depends(check_super_admin_access)
):
    return _page(request, "super_admin/announcements.html")