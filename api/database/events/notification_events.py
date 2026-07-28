import sentry_sdk
from sqlalchemy.orm import Session
from typing import Optional, List

from ..models import SystemNotification


class NotificationCRUD:

    @staticmethod
    def create(db: Session, message: str, level: str = "warning") -> Optional[SystemNotification]:
        record = SystemNotification(message=message, level=level)
        try:
            db.add(record)
            db.commit()
            db.refresh(record)
            return record
        except Exception as e:
            sentry_sdk.capture_exception(e)
            db.rollback()
            return None

    @staticmethod
    def get_all(db: Session, unread_only: bool = False) -> List[SystemNotification]:
        q = db.query(SystemNotification)
        if unread_only:
            q = q.filter(SystemNotification.read == False)
        return q.order_by(SystemNotification.created_at.desc()).limit(50).all()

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
