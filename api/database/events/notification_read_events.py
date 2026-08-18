from datetime import datetime, timezone

import sentry_sdk
from sqlalchemy.orm import Session

from backend.utils.logger import logging

from ..models import NotificationRead, SystemNotification
from .system_notification_events import SystemNotificationCRUD

logger = logging.getLogger("sfa.notification_read_events")


class NotificationReadCRUD:
    """CRUD for per-user read/dismiss state (NotificationRead rows).

    Owns every read-row mutation for the bell (mark read / mark all / clear /
    dismiss) and the super-admin's "clear my dashboard" rows. Read-state needs
    to know what is visible to a user, so it imports SystemNotificationCRUD —
    the dependency never goes the other way.
    """

    @staticmethod
    def _get_read_row(db: Session, notification_id: int, user_id: int) -> NotificationRead | None:
        return (
            db.query(NotificationRead)
            .filter(
                NotificationRead.notification_id == notification_id,
                NotificationRead.user_id == user_id,
            )
            .first()
        )

    @staticmethod
    def _existing_read_rows_by_notification_id(
        db: Session,
        user_id: int,
        notification_ids: list[int],
    ) -> dict[int, NotificationRead]:
        """Existing read rows for a user across a set of notifications (one query)."""
        ids = [n for n in (notification_ids or []) if n is not None]
        if not ids:
            return {}
        rows = (
            db.query(NotificationRead)
            .filter(
                NotificationRead.user_id == user_id,
                NotificationRead.notification_id.in_(ids),
            )
            .all()
        )
        return {r.notification_id: r for r in rows}

    @staticmethod
    def _upsert_read_rows(db: Session, user_id: int, dismissed: bool = False, flip_existing: bool = False):
        """Insert (or flip) a read row per visible notification for the user."""
        visible = SystemNotificationCRUD.get_for_user(db, user_id)
        if not visible:
            return
        ids = [n.notification_id for n in visible]
        existing = NotificationReadCRUD._existing_read_rows_by_notification_id(db, user_id, ids)
        changed = False
        for n in visible:
            row = existing.get(n.notification_id)
            if row:
                if flip_existing and row.dismissed != dismissed:
                    row.dismissed = dismissed
                    changed = True
            else:
                db.add(NotificationRead(
                    notification_id=n.notification_id,
                    user_id=user_id,
                    dismissed=dismissed,
                ))
                changed = True
        if changed:
            db.commit()

    @staticmethod
    def mark_read_for_user(db: Session, user_id: int, notification_id: int) -> bool:
        visible = SystemNotificationCRUD.get_for_user(db, user_id)
        if notification_id not in {n.notification_id for n in visible}:
            return False
        if not NotificationReadCRUD._get_read_row(db, notification_id, user_id):
            db.add(NotificationRead(notification_id=notification_id, user_id=user_id))
            db.commit()
        return True

    @staticmethod
    def mark_all_read_for_user(db: Session, user_id: int):
        NotificationReadCRUD._upsert_read_rows(db, user_id, dismissed=False)

    @staticmethod
    def clear_all_for_user(db: Session, user_id: int):
        """Dismiss every visible notification from the user's bell window.

        Inserts (or flips to) `dismissed=True` read rows. Unlike mark-all-read,
        dismissed rows are excluded from the list, so the window empties while
        the underlying rows survive for everyone else.
        """
        NotificationReadCRUD._upsert_read_rows(db, user_id, dismissed=True, flip_existing=True)

    @staticmethod
    def clear_all(db: Session, user_id: int):
        """Hide every platform-level row from the super-admin's own view.

        Inserts per-user read rows (and marks the shared rows read) instead of
        deleting them, so 'all'-scope announcements/system events stay in other
        users' bells. Contact messages are also kept so their threads survive.
        """
        try:
            rows = SystemNotificationCRUD._platform_rows(db).all()
            ids = [r.notification_id for r in rows]
            if ids:
                db.query(SystemNotification).filter(
                    SystemNotification.notification_id.in_(ids),
                    SystemNotification.read == False,
                ).update({"read": True, "read_at": datetime.now(timezone.utc)})
                existing = NotificationReadCRUD._existing_read_rows_by_notification_id(db, user_id, ids)
                for n in rows:
                    if n.notification_id not in existing:
                        db.add(NotificationRead(notification_id=n.notification_id, user_id=user_id))
            db.commit()
        except Exception as e:
            sentry_sdk.capture_exception(e)
            db.rollback()
            logger.error("clear_all | user_id=%s error=%s", user_id, e)
