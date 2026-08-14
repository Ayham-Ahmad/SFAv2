import asyncio

from backend.core.event_bus import event_bus as app_event_bus

from ..constants import NotificationScope, NotificationSource
from ..database.models import SystemNotification

PLATFORM_SCOPES = (NotificationScope.SUPERADMIN, NotificationScope.ALL)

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


def kind_of(rows: list[SystemNotification]) -> str:
    """Classify unread rows for the bell dot color.

    Priority: system/error events (tent/plan/csv/…) → "system";
    otherwise announcements → "announcement"; otherwise replies /
    read receipts → "reply".
    """
    has_system = any(
        r.source not in (
            NotificationSource.ANNOUNCEMENT,
            NotificationSource.REPLY,
            NotificationSource.READ_RECEIPT,
        )
        for r in rows
    )
    if has_system:
        return "system"
    if any(r.source == NotificationSource.ANNOUNCEMENT for r in rows):
        return "announcement"
    return "reply"
