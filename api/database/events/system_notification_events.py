from datetime import datetime, timedelta, timezone

import sentry_sdk
from sqlalchemy import and_, or_
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from backend.utils import logger

from ...config import settings
from ...constants import (
    NotificationLevel,
    NotificationMessage,
    NotificationScope,
    NotificationSource,
)
from ...plans import plan_status
from ...utils.notification_helpers import PLATFORM_SCOPES, _notify_dashboard
from ..models import NotificationRead, SystemNotification


class SystemNotificationCRUD:
    """CRUD for the notification rows themselves (SystemNotification).

    Feed shaping (what is visible / unread for a dashboard or a bell) lives
    here too. Per-user read/dismiss state on those rows lives in
    NotificationReadCRUD; this class never calls back into it, so the two are
    only ever coupled one way (read-state → notification).
    """

    # ── Shared primitives ────────────────────────────────────────────────────

    @staticmethod
    def _get_by_id(db: Session, notification_id: int) -> SystemNotification | None:
        return db.query(SystemNotification).filter(SystemNotification.notification_id == notification_id).first()

    @staticmethod
    def _not_read_by_user(db: Session, user_id: int):
        """True for rows the user has no read row for (never read / cleared)."""
        return ~db.query(NotificationRead).filter(
            NotificationRead.notification_id == SystemNotification.notification_id,
            NotificationRead.user_id == user_id,
        ).exists()

    @staticmethod
    def _dismissed_by_user(db: Session, user_id: int):
        """True for rows the user has dismissed via "clear all"."""
        return ~db.query(NotificationRead).filter(
            NotificationRead.notification_id == SystemNotification.notification_id,
            NotificationRead.user_id == user_id,
            NotificationRead.dismissed == True,
        ).exists()

    @staticmethod
    def _visible_to_user(user_id: int):
        return or_(
            SystemNotification.scope == NotificationScope.ALL,
            and_(
                SystemNotification.scope == NotificationScope.USER,
                SystemNotification.recipient_id == user_id,
            ),
        )

    @staticmethod
    def _platform_rows(db: Session, user_id: int | None = None, unread_only: bool = False):
        q = db.query(SystemNotification).filter(SystemNotification.scope.in_(PLATFORM_SCOPES))
        if user_id is not None:
            q = q.filter(SystemNotificationCRUD._not_read_by_user(db, user_id))
        if unread_only:
            q = q.filter(SystemNotification.read == False)
        return q

    @staticmethod
    def _user_feed(db: Session, user_id: int, unread_only: bool = False):
        q = db.query(SystemNotification).filter(
            SystemNotificationCRUD._visible_to_user(user_id),
            # "Clear all" dismisses rows from the user's window; only non-dismissed
            # rows stay visible (marked-read rows still show, dimmed).
            SystemNotificationCRUD._dismissed_by_user(db, user_id),
        )
        if unread_only:
            q = q.filter(SystemNotificationCRUD._not_read_by_user(db, user_id))
        return q

    # ── Create ────────────────────────────────────────────────────────────────

    @staticmethod
    def create(
        db: Session,
        message: str,
        level: str = NotificationLevel.WARNING,
        source: str | None = None,
        details: str | None = None,
        entity_id: int | None = None,
        scope: str = NotificationScope.ALL,
        recipient_id: int | None = None,
        thread_id: str | None = None,
    ) -> SystemNotification | None:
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
        except SQLAlchemyError as e:
            sentry_sdk.capture_exception(e)
            db.rollback()
            logger.error("Error creating notification: %s", e)
            return None

    @staticmethod
    def create_with_dedup(
        db: Session,
        message: str,
        level: str = NotificationLevel.WARNING,
        cooldown_minutes: int = settings.DEDUP_COOLDOWN_MINUTES,
        source: str | None = None,
        details: str | None = None,
        entity_id: int | None = None,
        scope: str = NotificationScope.ALL,
        recipient_id: int | None = None,
        thread_id: str | None = None,
    ) -> SystemNotification | None:
        """Create a notification unless an identical one exists recently.

        Used for recurring system events (tent disconnects, plan-limit hits)
        so the dashboard doesn't get spammed with duplicates every poll.

        Dedup keys on the message plus who/what it concerns (scope, recipient,
        entity), so two users hitting the same limit still each get their own
        notification instead of sharing the first one created.
        """
        cutoff = datetime.now(timezone.utc) - timedelta(minutes=cooldown_minutes)
        existing = (
            db.query(SystemNotification)
            .filter(
                SystemNotification.message == message,
                SystemNotification.scope == scope,
                SystemNotification.recipient_id == recipient_id,
                SystemNotification.entity_id == entity_id,
                SystemNotification.created_at >= cutoff,
            )
            .first()
        )
        if existing:
            return existing
        return SystemNotificationCRUD.create(
            db, message, level,
            source=source, details=details, entity_id=entity_id,
            scope=scope, recipient_id=recipient_id, thread_id=thread_id,
        )

    @staticmethod
    def notify_plan_over_limit(db: Session, company, recipient_ids: list[int]):
        """Bell-notify each recipient that chat is blocked by plan limits.

        Called once the PLAN_GRACE_DAYS grace period has run out with the
        company still over quota (and on chat attempts after that, deduped per
        recipient so it doesn't spam). No-op during the grace period — the
        company is left to use the product normally until it expires. The
        message mirrors the graph overlay / chat block.
        """
        status = plan_status(company)
        if not status["blocked"] or not recipient_ids:
            return
        message = status["message"]
        details = (
            "The grace period after the plan change has ended and chat is now "
            "blocked. Upgrade the plan or delete databases/tables to get within "
            "limits to re-enable chat."
        )
        for user_id in recipient_ids:
            SystemNotificationCRUD.create_with_dedup(
                db,
                message=message,
                level=NotificationLevel.WARNING,
                source=NotificationSource.PLAN,
                details=details,
                entity_id=company.company_id,
                scope=NotificationScope.USER,
                recipient_id=user_id,
            )

    @staticmethod
    def notify_plan_grace_warning(db: Session, company, recipient_ids: list[int], status: dict):
        """Bell-notify each recipient that the company is over its plan limits
        and the PLAN_GRACE_DAYS clock is running (chat still usable).

        Callers pass the already-computed ``status`` from ``plan_status`` (the
        plan gate computes it once). It only fires while over-quota and inside
        the grace window, and it self-dedups to once per grace period via a
        thread keyed on the grace start timestamp, so a new downgrade
        re-notifies while repeat detections never spam. No-op once the grace
        period expired (that's the block notification's job). The message
        mirrors the chat banner warning.
        """
        if status["blocked"] or not status["over_limits"] or not recipient_ids:
            return
        message = status["message"]
        started = getattr(company, "plan_grace_started_at", None)
        if not message or not started:
            return
        thread = f"plan-grace-{company.company_id}-{started}"
        already = (
            db.query(SystemNotification.notification_id)
            .filter(SystemNotification.thread_id == thread)
            .first()
        )
        if already:
            return
        details = (
            "Your plan change left the company over its limits. Chat stays "
            "available during the grace period — upgrade the plan or reduce "
            "usage below the limits before it expires."
        )
        for user_id in recipient_ids:
            SystemNotificationCRUD.create_with_dedup(
                db,
                message=message,
                level=NotificationLevel.WARNING,
                source=NotificationSource.PLAN,
                details=details,
                entity_id=company.company_id,
                scope=NotificationScope.USER,
                recipient_id=user_id,
                thread_id=thread,
            )

    # ── Read receipts ────────────────────────────────────────────────────────

    @staticmethod
    def _send_read_receipt(db: Session, record: SystemNotification):
        SystemNotificationCRUD.create(
            db,
            message=NotificationMessage.READ_RECEIPT,
            level=NotificationLevel.INFO,
            source=NotificationSource.READ_RECEIPT,
            details=record.message,
            entity_id=record.notification_id,
            scope=NotificationScope.USER,
            recipient_id=record.recipient_id,
            thread_id=record.thread_id,
        )

    @staticmethod
    def _send_read_receipts(db: Session, records: list[SystemNotification]):
        """Batched read receipts: one insert + one commit for N records.

        Same payload as _send_read_receipt (and same failure handling), but
        mark_all_read no longer opens one transaction per contact message.
        """
        if not records:
            return
        rows = [
            SystemNotification(
                message=NotificationMessage.READ_RECEIPT,
                level=NotificationLevel.INFO,
                source=NotificationSource.READ_RECEIPT,
                details=record.message,
                entity_id=record.notification_id,
                scope=NotificationScope.USER,
                recipient_id=record.recipient_id,
                thread_id=record.thread_id,
            )
            for record in records
        ]
        try:
            db.add_all(rows)
            db.commit()
            _notify_dashboard()
        except SQLAlchemyError as e:
            sentry_sdk.capture_exception(e)
            db.rollback()
            logger.error("Error sending read receipts: %s", e)

    # ── Super-admin dashboard (platform rows) ─────────────────────────────────

    @staticmethod
    def get_all(db: Session, unread_only: bool = False, user_id: int | None = None) -> list[SystemNotification]:
        # Super-admin list: platform-level rows only ('superadmin' contact messages +
        # 'all' system events / announcements). User-scoped rows (replies) live
        # in the recipient's bell, not on the dashboard. When user_id is given,
        # rows the super-admin has cleared are hidden (per-user read rows).
        return (
            SystemNotificationCRUD._platform_rows(db, user_id=user_id, unread_only=unread_only)
            .order_by(SystemNotification.created_at.desc())
            .limit(settings.NOTIFICATION_FEED_LIMIT)
            .all()
        )

    @staticmethod
    def get(db: Session, notification_id: int) -> SystemNotification | None:
        return SystemNotificationCRUD._get_by_id(db, notification_id)

    @staticmethod
    def get_unread_count(db: Session, user_id: int | None = None) -> int:
        return SystemNotificationCRUD._platform_rows(db, user_id=user_id, unread_only=True).count()

    @staticmethod
    def mark_read(db: Session, notification_id: int) -> bool:
        record = SystemNotificationCRUD._get_by_id(db, notification_id)
        if not record:
            return False
        try:
            was_unread = record.read_at is None
            record.read = True
            record.read_at = datetime.now(timezone.utc)
            db.commit()
            # First super-admin read of a contact message triggers a read receipt
            # to the user who sent it (deduped by the read_at transition).
            if was_unread and record.source == NotificationSource.CONTACT and record.recipient_id:
                SystemNotificationCRUD._send_read_receipt(db, record)
            return True
        except Exception as e:
            sentry_sdk.capture_exception(e)
            db.rollback()
            logger.error("SystemNotificationCRUD.mark_read | notification_id=%s error=%s", notification_id, e)
            return False

    @staticmethod
    def mark_all_read(db: Session):
        try:
            # Emit a read receipt for each contact message being marked read for
            # the first time, so the sender learns the team saw it (mirrors the
            # per-item mark_read behavior).
            unread_contacts = (
                db.query(SystemNotification)
                .filter(
                    SystemNotification.scope.in_(PLATFORM_SCOPES),
                    SystemNotification.source == NotificationSource.CONTACT,
                    SystemNotification.read == False,
                    SystemNotification.recipient_id.isnot(None),
                    SystemNotification.thread_id.isnot(None),
                )
                .all()
            )
            SystemNotificationCRUD._send_read_receipts(db, unread_contacts)
            db.query(SystemNotification).filter(
                SystemNotification.scope.in_(PLATFORM_SCOPES),
                SystemNotification.read == False,
            ).update({"read": True, "read_at": datetime.now(timezone.utc)})
            db.commit()
        except Exception as e:
            sentry_sdk.capture_exception(e)
            db.rollback()
            logger.error("SystemNotificationCRUD.mark_all_read | error=%s", e)

    # ── Per-user bell (scope 'all' + directed 'user' rows) ────────────────────

    @staticmethod
    def get_for_user(db: Session, user_id: int, unread_only: bool = False) -> list[SystemNotification]:
        return (
            SystemNotificationCRUD._user_feed(db, user_id, unread_only=unread_only)
            .order_by(SystemNotification.created_at.desc())
            .limit(settings.NOTIFICATION_FEED_LIMIT)
            .all()
        )

    @staticmethod
    def delete(db: Session, notification_id: int) -> bool:
        """Hard-delete a notification and its per-user read rows (announcements)."""
        record = SystemNotificationCRUD._get_by_id(db, notification_id)
        if not record:
            return False
        try:
            db.query(NotificationRead).filter(NotificationRead.notification_id == notification_id).delete()
            db.delete(record)
            db.commit()
            return True
        except Exception as e:
            sentry_sdk.capture_exception(e)
            db.rollback()
            logger.error("SystemNotificationCRUD.delete | notification_id=%s error=%s", notification_id, e)
            return False

    # ── Threads / announcements ────────────────────────────────────────────────

    @staticmethod
    def get_thread(db: Session, thread_id: str) -> list[SystemNotification]:
        return (
            db.query(SystemNotification)
            .filter(SystemNotification.thread_id == thread_id)
            .order_by(SystemNotification.created_at.asc())
            .all()
        )

    @staticmethod
    def get_announcements(db: Session) -> list[SystemNotification]:
        return (
            db.query(SystemNotification)
            .filter(
                SystemNotification.scope == NotificationScope.ALL,
                SystemNotification.source == NotificationSource.ANNOUNCEMENT,
            )
            .order_by(SystemNotification.created_at.desc())
            .limit(settings.NOTIFICATION_FEED_LIMIT)
            .all()
        )

    @staticmethod
    def has_recent_by_user(db: Session, user_id: int, source: str, since: datetime) -> bool:
        return db.query(SystemNotification).filter(
            SystemNotification.source == source,
            SystemNotification.recipient_id == user_id,
            SystemNotification.created_at >= since,
        ).first() is not None

    @staticmethod
    def count_by_user_since(db: Session, user_id: int, source: str, since: datetime) -> int:
        return db.query(SystemNotification).filter(
            SystemNotification.source == source,
            SystemNotification.recipient_id == user_id,
            SystemNotification.created_at >= since,
        ).count()
