import asyncio
import sentry_sdk
from sqlalchemy import or_, and_
from sqlalchemy.orm import Session
from typing import Optional, List
from datetime import datetime, timezone, timedelta

from ..models import SystemNotification, NotificationRead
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
        scope: str = "all",
        recipient_id: Optional[int] = None,
        thread_id: Optional[str] = None,
    ) -> Optional[SystemNotification]:
        record = SystemNotification(
            message=message,
            level=level,
            source=source,
            details=details,
            entity_id=entity_id,
            scope=scope,
            recipient_id=recipient_id,
            thread_id=thread_id,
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
        scope: str = "all",
        recipient_id: Optional[int] = None,
        thread_id: Optional[str] = None,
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
        return NotificationCRUD.create(
            db, message, level,
            source=source, details=details, entity_id=entity_id,
            scope=scope, recipient_id=recipient_id, thread_id=thread_id,
        )

    @staticmethod
    def get_all(db: Session, unread_only: bool = False, user_id: Optional[int] = None) -> List[SystemNotification]:
        # Super-admin list: platform-level rows only ('admin' contact messages +
        # 'all' system events / announcements). User-scoped rows (replies) live
        # in the recipient's bell, not on the dashboard. When user_id is given,
        # rows the super-admin has cleared are hidden (per-user read rows).
        q = db.query(SystemNotification).filter(SystemNotification.scope.in_(("admin", "all")))
        if user_id is not None:
            q = q.filter(
                ~db.query(NotificationRead).filter(
                    NotificationRead.notification_id == SystemNotification.notification_id,
                    NotificationRead.user_id == user_id,
                ).exists()
            )
        if unread_only:
            q = q.filter(SystemNotification.read == False)
        return q.order_by(SystemNotification.created_at.desc()).limit(50).all()

    @staticmethod
    def get(db: Session, notification_id: int) -> Optional[SystemNotification]:
        return db.query(SystemNotification).filter(SystemNotification.notification_id == notification_id).first()

    @staticmethod
    def get_unread_count(db: Session, user_id: Optional[int] = None) -> int:
        q = db.query(SystemNotification).filter(
            SystemNotification.scope.in_(("admin", "all")),
            SystemNotification.read == False,
        )
        if user_id is not None:
            q = q.filter(
                ~db.query(NotificationRead).filter(
                    NotificationRead.notification_id == SystemNotification.notification_id,
                    NotificationRead.user_id == user_id,
                ).exists()
            )
        return q.count()

    @staticmethod
    def mark_read(db: Session, notification_id: int) -> bool:
        record = db.query(SystemNotification).filter(SystemNotification.notification_id == notification_id).first()
        if not record:
            return False
        was_unread = record.read_at is None
        record.read = True
        record.read_at = datetime.now(timezone.utc)
        db.commit()
        # First super-admin read of a contact message triggers a read receipt
        # to the user who sent it (deduped by the read_at transition).
        if was_unread and record.source == "contact" and record.recipient_id:
            NotificationCRUD.create(
                db,
                message="Your message has been read by the team.",
                level="info",
                source="read_receipt",
                details=record.message,
                entity_id=record.notification_id,
                scope="user",
                recipient_id=record.recipient_id,
                thread_id=record.thread_id,
            )
        return True

    @staticmethod
    def mark_all_read(db: Session):
        # Emit a read receipt for each contact message being marked read for
        # the first time, so the sender learns the team saw it (mirrors the
        # per-item mark_read behavior).
        unread_contacts = (
            db.query(SystemNotification)
            .filter(
                SystemNotification.scope.in_(("admin", "all")),
                SystemNotification.source == "contact",
                SystemNotification.read == False,
                SystemNotification.recipient_id.isnot(None),
                SystemNotification.thread_id.isnot(None),
            )
            .all()
        )
        for record in unread_contacts:
            NotificationCRUD.create(
                db,
                message="Your message has been read by the team.",
                level="info",
                source="read_receipt",
                details=record.message,
                entity_id=record.notification_id,
                scope="user",
                recipient_id=record.recipient_id,
                thread_id=record.thread_id,
            )
        db.query(SystemNotification).filter(
            SystemNotification.scope.in_(("admin", "all")),
            SystemNotification.read == False,
        ).update({"read": True, "read_at": datetime.now(timezone.utc)})
        db.commit()

    @staticmethod
    def clear_all(db: Session, user_id: int):
        """Hide every platform-level row from the super-admin's own view.

        Inserts per-user read rows (and marks the shared rows read) instead of
        deleting them, so 'all'-scope announcements/system events stay in other
        users' bells. Contact messages are also kept so their threads survive.
        """
        rows = db.query(SystemNotification).filter(SystemNotification.scope.in_(("admin", "all"))).all()
        for record in rows:
            if record.read is False:
                record.read = True
                record.read_at = datetime.now(timezone.utc)
            existing = (
                db.query(NotificationRead)
                .filter(
                    NotificationRead.notification_id == record.notification_id,
                    NotificationRead.user_id == user_id,
                )
                .first()
            )
            if not existing:
                db.add(NotificationRead(notification_id=record.notification_id, user_id=user_id))
        db.commit()

    @staticmethod
    def clear_old(db: Session, days: int = 30):
        from datetime import datetime, timezone, timedelta
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        db.query(SystemNotification).filter(SystemNotification.created_at < cutoff).delete()
        db.commit()

    # ── Per-user bell (scope 'all' + directed 'user' rows) ────────────────────

    @staticmethod
    def get_for_user(db: Session, user_id: int, unread_only: bool = False) -> List[SystemNotification]:
        q = db.query(SystemNotification).filter(
            or_(
                SystemNotification.scope == "all",
                and_(
                    SystemNotification.scope == "user",
                    SystemNotification.recipient_id == user_id,
                ),
            ),
            # "Clear all" dismisses rows from the user's window; only non-dismissed
            # rows stay visible (marked-read rows still show, dimmed).
            ~db.query(NotificationRead).filter(
                NotificationRead.notification_id == SystemNotification.notification_id,
                NotificationRead.user_id == user_id,
                NotificationRead.dismissed == True,
            ).exists(),
        )
        if unread_only:
            q = q.filter(
                ~db.query(NotificationRead).filter(
                    NotificationRead.notification_id == SystemNotification.notification_id,
                    NotificationRead.user_id == user_id,
                ).exists()
            )
        return q.order_by(SystemNotification.created_at.desc()).limit(50).all()

    @staticmethod
    def get_unread_count_for_user(db: Session, user_id: int) -> int:
        return (
            db.query(SystemNotification)
            .filter(
                or_(
                    SystemNotification.scope == "all",
                    and_(
                        SystemNotification.scope == "user",
                        SystemNotification.recipient_id == user_id,
                    ),
                ),
                ~db.query(NotificationRead).filter(
                    NotificationRead.notification_id == SystemNotification.notification_id,
                    NotificationRead.user_id == user_id,
                ).exists(),
            )
            .count()
        )

    @staticmethod
    def kind_of(rows: List[SystemNotification]) -> str:
        """Classify unread rows for the bell dot color.

        Priority: system/error events (tent/plan/csv/…) → "system";
        otherwise announcements → "announcement"; otherwise replies /
        read receipts → "reply".
        """
        has_system = any(r.source not in ("announcement", "reply", "read_receipt") for r in rows)
        if has_system:
            return "system"
        if any(r.source == "announcement" for r in rows):
            return "announcement"
        return "reply"

    @staticmethod
    def mark_read_for_user(db: Session, user_id: int, notification_id: int) -> bool:
        visible = NotificationCRUD.get_for_user(db, user_id)
        if notification_id not in {n.notification_id for n in visible}:
            return False
        existing = (
            db.query(NotificationRead)
            .filter(
                NotificationRead.notification_id == notification_id,
                NotificationRead.user_id == user_id,
            )
            .first()
        )
        if not existing:
            db.add(NotificationRead(notification_id=notification_id, user_id=user_id))
            db.commit()
        return True

    @staticmethod
    def mark_all_read_for_user(db: Session, user_id: int):
        visible = NotificationCRUD.get_for_user(db, user_id)
        for n in visible:
            existing = (
                db.query(NotificationRead)
                .filter(
                    NotificationRead.notification_id == n.notification_id,
                    NotificationRead.user_id == user_id,
                )
                .first()
            )
            if not existing:
                db.add(NotificationRead(notification_id=n.notification_id, user_id=user_id))
        db.commit()

    @staticmethod
    def clear_all_for_user(db: Session, user_id: int):
        """Dismiss every visible notification from the user's bell window.

        Inserts (or flips to) `dismissed=True` read rows. Unlike mark-all-read,
        dismissed rows are excluded from the list, so the window empties while
        the underlying rows survive for everyone else.
        """
        visible = NotificationCRUD.get_for_user(db, user_id)
        for n in visible:
            existing = (
                db.query(NotificationRead)
                .filter(
                    NotificationRead.notification_id == n.notification_id,
                    NotificationRead.user_id == user_id,
                )
                .first()
            )
            if existing:
                existing.dismissed = True
            else:
                db.add(NotificationRead(
                    notification_id=n.notification_id,
                    user_id=user_id,
                    dismissed=True,
                ))
        db.commit()

    @staticmethod
    def delete(db: Session, notification_id: int) -> bool:
        """Hard-delete a notification and its per-user read rows (announcements)."""
        record = db.query(SystemNotification).filter(SystemNotification.notification_id == notification_id).first()
        if not record:
            return False
        db.query(NotificationRead).filter(NotificationRead.notification_id == notification_id).delete()
        db.delete(record)
        db.commit()
        return True

    # ── Threads / announcements ────────────────────────────────────────────────

    @staticmethod
    def get_thread(db: Session, thread_id: str) -> List[SystemNotification]:
        return (
            db.query(SystemNotification)
            .filter(SystemNotification.thread_id == thread_id)
            .order_by(SystemNotification.created_at.asc())
            .all()
        )

    @staticmethod
    def get_announcements(db: Session) -> List[SystemNotification]:
        return (
            db.query(SystemNotification)
            .filter(
                SystemNotification.scope == "all",
                SystemNotification.source == "announcement",
            )
            .order_by(SystemNotification.created_at.desc())
            .limit(50)
            .all()
        )
