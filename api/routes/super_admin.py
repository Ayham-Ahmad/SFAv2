import asyncio
from datetime import datetime
from fastapi import APIRouter, HTTPException, Request, status, Query
from fastapi.responses import StreamingResponse
from typing import List, Optional

from ..deps import DbSession, SuperAdminUser
from ..database.models import User
from ..database.schemas import (
    CompanyOut, UserOut, CompanyCreate as CC, OnboardRequest,
    CompanyPlanUpdate, ModelConfigCreate, ModelConfigUpdate, ModelConfigOut,
)
from ..database.schemas.interactions import DashboardOut
from ..database.events import CompanyCRUD, UserCRUD, ModelConfigCRUD, SystemNotificationCRUD, NotificationReadCRUD, ModelUsageDailyCRUD
from ..database.events.dashboard_events import Dashboard
from backend.utils.responses import create_response
from ..constants import UserRole, NotificationScope, NotificationLevel, NotificationSource

router = APIRouter(prefix="/api/super-admin", tags=["Platform Administration"])


# ── Companies ─────────────────────────────────────────────────────────────────

@router.get("/companies", response_model=List[CompanyOut])
async def list_all_companies(
    current_user: SuperAdminUser,
    db: DbSession,
):
    return CompanyCRUD.get_all(db)


@router.get("/all-users", response_model=List[UserOut])
async def list_all_users(
    current_user: SuperAdminUser,
    db: DbSession,
):
    return UserCRUD.get_all(db)


@router.get("/companies/{company_id}", response_model=CompanyOut)
async def get_company(
    company_id: int,
    current_user: SuperAdminUser,
    db: DbSession,
):
    company = CompanyCRUD.get_by_id(db, company_id)
    if not company:
        raise HTTPException(status_code=404, detail="Company not found.")
    return company


@router.patch("/companies/{company_id}/plan", response_model=CompanyOut)
async def change_company_plan(
    company_id: int,
    payload: CompanyPlanUpdate,
    current_user: SuperAdminUser,
    db: DbSession,
):
    company = CompanyCRUD.get_by_id(db, company_id)
    if not company:
        raise HTTPException(status_code=404, detail="Company not found.")
    CompanyCRUD.update(db, company_id, {"plan": payload.plan}, actor_id=current_user.user_id)
    # If the change leaves the company over quota, refresh the plan gate so the
    # 5-day grace clock starts and managers get bell-notified right away; the
    # block notification only fires once the grace period expires and chat is
    # blocked.
    CompanyCRUD.plan_gate(db, company)
    SystemNotificationCRUD.notify_plan_over_limit(
        db, company, CompanyCRUD.get_managers_ids(db, company_id)
    )
    return company


@router.post("/companies", response_model=CompanyOut, status_code=status.HTTP_201_CREATED)
async def onboard_company(
    request: Request,
    payload: OnboardRequest,
    current_user: SuperAdminUser,
    db: DbSession,
):
    if CompanyCRUD.get_by_name(db, payload.company_name):
        raise HTTPException(status_code=400, detail="Company name already exists.")
    if UserCRUD.get_by_username(db, payload.admin_username):
        raise HTTPException(status_code=400, detail="Admin username already taken.")
    if UserCRUD.get_by_email(db, payload.admin_email):
        raise HTTPException(status_code=400, detail="Admin email already registered.")

    company = CompanyCRUD.create(
        db,
        company_data=CC(company_name=payload.company_name, plan=payload.plan),
        admin_data={
            "username": payload.admin_username,
            "email":    payload.admin_email,
            "password": payload.admin_password,
            "role":     UserRole.ADMIN,
        },
        actor_id=current_user.user_id,
    )

    event_bus = request.app.state.event_bus
    await event_bus.publish("dashboard_update", {})

    return company


@router.delete("/companies/{company_id}")
async def offboard_company(
    request: Request,
    company_id: int,
    current_user: SuperAdminUser,
    db: DbSession,
):
    if current_user.company_id == company_id:
        raise HTTPException(status_code=400, detail="Cannot delete your own test company.")

    success = await CompanyCRUD.delete(db, company_id, current_user.user_id)
    
    if not success:
        raise HTTPException(status_code=404, detail=f"Company {company_id} not found.")

    event_bus = request.app.state.event_bus
    await event_bus.publish("dashboard_update", {})

    return create_response(True, "Company and admin successfully offboarded.")


# ── Usage stats ───────────────────────────────────────────────────────────────

def _validate_usage_date(value: str, label: str) -> None:
    try:
        datetime.strptime(value, "%Y-%m-%d")
    except ValueError:
        raise HTTPException(
            status_code=422,
            detail=f"Invalid {label}. Expected format YYYY-MM-DD.",
        )


@router.get("/usage/llm")
async def get_llm_usage_stats(
    current_user: SuperAdminUser,
    db: DbSession,
    start: Optional[str] = Query(None, alias="from", description="YYYY-MM-DD (inclusive)"),
    end: Optional[str] = Query(None, alias="to", description="YYYY-MM-DD (inclusive)"),
):
    if start:
        _validate_usage_date(start, "from")
    if end:
        _validate_usage_date(end, "to")
    return ModelUsageDailyCRUD.get_llm_usage_breakdown(db, start_date=start, end_date=end)

@router.get("/dashboard/stats", response_model=DashboardOut)
async def get_dashboard_stats(
    current_user: SuperAdminUser,
    db: DbSession
):
    return Dashboard.super_admin_dashboard(db)


@router.get("/dashboard/stream")
async def dashboard_stream(
    request: Request,
    current_user: SuperAdminUser,
    db: DbSession,
):
    event_bus = request.app.state.event_bus
    subscriber_id = await event_bus.subscribe()

    async def generate():
        try:
            stats = Dashboard.super_admin_dashboard(db)
            yield f"data: {stats.model_dump_json()}\n\n"
            async for chunk in event_bus.stream(subscriber_id):
                stats = Dashboard.super_admin_dashboard(db)
                yield f"data: {stats.model_dump_json()}\n\n"
        except asyncio.CancelledError:
            pass
        finally:
            await event_bus.unsubscribe(subscriber_id)

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


# ── Model Management ─────────────────────────────────────────────────────────

@router.get("/models", response_model=List[ModelConfigOut])
async def list_models(
    current_user: SuperAdminUser,
    db: DbSession,
):
    return ModelConfigCRUD.get_all(db)


@router.post("/models", response_model=ModelConfigOut, status_code=status.HTTP_201_CREATED)
async def create_model(
    payload: ModelConfigCreate,
    current_user: SuperAdminUser,
    db: DbSession,
):
    existing = ModelConfigCRUD.get_by_model_id(db, payload.model_id)
    if existing:
        raise HTTPException(status_code=400, detail="A model with this ID already exists.")
    model = ModelConfigCRUD.create(db, payload)
    if not model:
        raise HTTPException(status_code=500, detail="Failed to create model.")
    return model


@router.patch("/models/{config_id}", response_model=ModelConfigOut)
async def update_model(
    config_id: int,
    payload: ModelConfigUpdate,
    current_user: SuperAdminUser,
    db: DbSession,
):
    model = ModelConfigCRUD.update(db, config_id, payload)
    if not model:
        raise HTTPException(status_code=404, detail="Model not found.")
    return model


@router.patch("/models/{config_id}/toggle")
async def toggle_model(
    config_id: int,
    current_user: SuperAdminUser,
    db: DbSession,
):
    model = ModelConfigCRUD.toggle_active(db, config_id)
    if not model:
        raise HTTPException(status_code=404, detail="Model not found.")
    return model


@router.delete("/models/{config_id}")
async def delete_model(
    config_id: int,
    current_user: SuperAdminUser,
    db: DbSession,
):
    success = ModelConfigCRUD.delete(db, config_id)
    if not success:
        raise HTTPException(status_code=404, detail="Model not found.")
    return create_response(True, "Model deleted.")


@router.patch("/models/{config_id}/set-intent")
async def set_intent_model(
    config_id: int,
    current_user: SuperAdminUser,
    db: DbSession,
):
    model = ModelConfigCRUD.set_intent_model(db, config_id)
    if not model:
        raise HTTPException(status_code=400, detail="Model not found.")
    return model


# ── Notifications ──────────────────────────────────────────────────────────────

@router.get("/notifications")
async def list_notifications(
    current_user: SuperAdminUser,
    db: DbSession,
    unread_only: bool = False,
):
    rows = SystemNotificationCRUD.get_all(db, unread_only=unread_only, user_id=current_user.user_id)
    sender_ids = {r.entity_id for r in rows if r.source == NotificationSource.CONTACT and r.entity_id}
    sender_names: dict = {}
    if sender_ids:
        users = db.query(User).filter(User.user_id.in_(sender_ids)).all()
        sender_names = {u.user_id: u.username for u in users}
    return [
        {
            "notification_id": r.notification_id,
            "message": r.message,
            "level": r.level,
            "source": r.source,
            "details": r.details,
            "entity_id": r.entity_id,
            "created_at": r.created_at.isoformat() if r.created_at else None,
            "read": r.read,
            "scope": r.scope,
            "recipient_id": r.recipient_id,
            "sender_username": sender_names.get(r.entity_id),
        }
        for r in rows
    ]


@router.get("/notifications/count")
async def notification_count(
    current_user: SuperAdminUser,
    db: DbSession,
):
    return {"unread": SystemNotificationCRUD.get_unread_count(db, user_id=current_user.user_id)}


@router.get("/notifications/{notification_id}")
async def get_notification(
    notification_id: int,
    current_user: SuperAdminUser,
    db: DbSession,
):
    notification = SystemNotificationCRUD.get(db, notification_id)
    if not notification:
        raise HTTPException(status_code=404, detail="Notification not found.")
    return notification


@router.post("/notifications/{notification_id}/read")
async def mark_notification_read(
    notification_id: int,
    current_user: SuperAdminUser,
    db: DbSession,
):
    ok = SystemNotificationCRUD.mark_read(db, notification_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Notification not found.")
    return create_response(True, "Marked as read.")


@router.post("/notifications/read-all")
async def mark_all_notifications_read(
    current_user: SuperAdminUser,
    db: DbSession,
):
    SystemNotificationCRUD.mark_all_read(db)
    return create_response(True, "All notifications marked as read.")


@router.delete("/notifications")
async def clear_all_notifications(
    current_user: SuperAdminUser,
    db: DbSession,
):
    NotificationReadCRUD.clear_all(db, user_id=current_user.user_id)
    return create_response(True, "All notifications cleared.")


@router.post("/notifications/{notification_id}/reply")
async def reply_to_notification(
    notification_id: int,
    payload: dict,
    current_user: SuperAdminUser,
    db: DbSession,
):
    """Reply to a contact message. The reply is delivered to the user's bell."""
    message = (payload.get("message") or "").strip()
    if not message:
        raise HTTPException(status_code=400, detail="Reply message is required.")
    record = SystemNotificationCRUD.get(db, notification_id)
    if not record or record.source != NotificationSource.CONTACT:
        raise HTTPException(status_code=404, detail="Contact message not found.")
    if not record.recipient_id or not record.thread_id:
        raise HTTPException(status_code=400, detail="Contact message has no thread.")
    reply = SystemNotificationCRUD.create(
        db,
        message=f"[Reply] {message}",
        level=NotificationLevel.INFO,
        source=NotificationSource.REPLY,
        details=f"Re: {record.message}",
        entity_id=notification_id,
        scope=NotificationScope.USER,
        recipient_id=record.recipient_id,
        thread_id=record.thread_id,
    )
    return reply


@router.get("/notifications/{notification_id}/thread")
async def get_notification_thread(
    notification_id: int,
    current_user: SuperAdminUser,
    db: DbSession,
):
    record = SystemNotificationCRUD.get(db, notification_id)
    if not record or not record.thread_id:
        raise HTTPException(status_code=404, detail="Thread not found.")
    return SystemNotificationCRUD.get_thread(db, record.thread_id)


@router.get("/announcements")
async def list_announcements(
    current_user: SuperAdminUser,
    db: DbSession,
):
    return SystemNotificationCRUD.get_announcements(db)


@router.post("/announcements")
async def create_announcement(
    payload: dict,
    current_user: SuperAdminUser,
    db: DbSession,
):
    """Post an announcement visible in every user's bell."""
    message = (payload.get("message") or "").strip()
    if not message:
        raise HTTPException(status_code=400, detail="Announcement message is required.")
    level = payload.get("level") or NotificationLevel.INFO
    if level not in {m.value for m in NotificationLevel}:
        level = NotificationLevel.INFO
    announcement = SystemNotificationCRUD.create(
        db,
        message=message,
        level=level,
        source=NotificationSource.ANNOUNCEMENT,
        details=payload.get("details") or "",
        scope=NotificationScope.ALL,
    )
    return announcement


@router.delete("/announcements/{notification_id}")
async def delete_announcement(
    notification_id: int,
    current_user: SuperAdminUser,
    db: DbSession,
):
    """Delete one announcement from every user's bell."""
    record = SystemNotificationCRUD.get(db, notification_id)
    if not record or record.source != NotificationSource.ANNOUNCEMENT:
        raise HTTPException(status_code=404, detail="Announcement not found.")
    SystemNotificationCRUD.delete(db, notification_id)
    return create_response(True, "Announcement deleted.")