from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..deps import get_db, get_current_active_user
from ..database.models import User
from ..database.events.notification_events import NotificationCRUD
from backend.utils.responses import create_response

router = APIRouter(prefix="/api/notifications", tags=["Notifications"])


def _serialize(db: Session, user_id: int, notification) -> dict:
    """Bell payload: a notification is "read" when the user has a read row."""
    unread_ids = {n.notification_id for n in NotificationCRUD.get_for_user(db, user_id, unread_only=True)}
    return {
        "notification_id": notification.notification_id,
        "message": notification.message,
        "level": notification.level,
        "source": notification.source,
        "details": notification.details,
        "created_at": notification.created_at.isoformat() if notification.created_at else None,
        "read": notification.notification_id not in unread_ids,
    }


@router.get("/")
async def list_notifications(
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    rows = NotificationCRUD.get_for_user(db, current_user.user_id)
    return [_serialize(db, current_user.user_id, n) for n in rows]


@router.get("/count")
async def notification_count(
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    rows = NotificationCRUD.get_for_user(db, current_user.user_id, unread_only=True)
    return {"unread": len(rows), "kind": NotificationCRUD.kind_of(rows)}


@router.post("/{notification_id}/read")
async def mark_notification_read(
    notification_id: int,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    ok = NotificationCRUD.mark_read_for_user(db, current_user.user_id, notification_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Notification not found.")
    return create_response(True, "Marked as read.")


@router.post("/read-all")
async def mark_all_notifications_read(
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    NotificationCRUD.mark_all_read_for_user(db, current_user.user_id)
    return create_response(True, "All notifications marked as read.")


@router.delete("/")
async def clear_all_notifications(
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    NotificationCRUD.clear_all_for_user(db, current_user.user_id)
    return create_response(True, "All notifications cleared.")
