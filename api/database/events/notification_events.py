import asyncio
import sentry_sdk
from sqlalchemy.orm import Session
from typing import Optional, List
from datetime import datetime, timezone, timedelta

from ..models import SystemNotification
from backend.core.event_bus import event_bus as app_event_bus


def _notify_dashboard():
    """Push a dashboard refresh after a notification is created.

    Runs only when a live event loop is available (request handlers). The CSV
    import background task runs in a threadpool with no loop, so its updates
    are picked up by the dashboard's polling instead.
    """
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    try:
        loop.create_task(app_event_bus.publish("dashboard_update", {}))
    except RuntimeError:
        pass


class NotificationCRUD:

    @staticmethod
    def create(
        db: Session,
        message: str,
        level: str = "warning",
        source: Optional[str] = None,
        details: Optional[str] = None,
        entity_id: Optional[int] = None,
    ) -> Optional[SystemNotification]:
        record = SystemNotification(
            message=message,
            level=level,
            source=source,
            details=details,
            entity_id=entity_id,
        )
        try:
            db.add(record)
            db.commit()
            db.refresh(record)
            _notify_dashboard()
            return record
        except Exception as e:
            sentry_sdk.capture_exception(e)
            db.rollback()
            return None

    @staticmethod
    def create_with_dedup(
        db: Session,
        message: str,
        level: str = "warning",
        cooldown_minutes: int = 30,
        source: Optional[str] = None,
        details: Optional[str] = None,
        entity_id: Optional[int] = None,
    ) -> Optional[SystemNotification]:
        """Create a notification unless an identical one exists recently.

        Used for recurring system events (tent disconnects, plan-limit hits)
        so the dashboard doesn't get spammed with duplicates every poll.
        """
        cutoff = datetime.now(timezone.utc) - timedelta(minutes=cooldown_minutes)
        existing = (
            db.query(SystemNotification)
            .filter(
                SystemNotification.message == message,
                SystemNotification.created_at >= cutoff,
            )
            .first()
        )
        if existing:
            return existing
        return NotificationCRUD.create(db, message, level, source=source, details=details, entity_id=entity_id)

    @staticmethod
    def get_all(db: Session, unread_only: bool = False) -> List[SystemNotification]:
        q = db.query(SystemNotification)
        if unread_only:
            q = q.filter(SystemNotification.read == False)
        return q.order_by(SystemNotification.created_at.desc()).limit(50).all()

    @staticmethod
    def get(db: Session, notification_id: int) -> Optional[SystemNotification]:
        return db.query(SystemNotification).filter(SystemNotification.notification_id == notification_id).first()

    @staticmethod
    def get_unread_count(db: Session) -> int:
        return db.query(SystemNotification).filter(SystemNotification.read == False).count()

    @staticmethod
    def mark_read(db: Session, notification_id: int) -> bool:
        record = db.query(SystemNotification).filter(SystemNotification.notification_id == notification_id).first()
        if not record:
            return False
        record.read = True
        db.commit()
        return True

    @staticmethod
    def mark_all_read(db: Session):
        db.query(SystemNotification).filter(SystemNotification.read == False).update({"read": True})
        db.commit()

    @staticmethod
    def clear_old(db: Session, days: int = 30):
        from datetime import datetime, timezone, timedelta
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        db.query(SystemNotification).filter(SystemNotification.created_at < cutoff).delete()
        db.commit()
