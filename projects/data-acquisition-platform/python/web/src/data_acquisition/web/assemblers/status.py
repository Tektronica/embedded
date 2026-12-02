from datetime import datetime, timedelta
from enum import StrEnum


class OperationalStatus(StrEnum):
    ONLINE = "Online"
    OFFLINE = "Offline"
    DISABLED = "Disabled"
    AWAITING_DATA = "Awaiting data"


def operational_status(
    enabled: bool,
    last_seen_at: datetime | None,
    now: datetime,
    stale_after: timedelta,
) -> OperationalStatus:
    if not enabled:
        return OperationalStatus.DISABLED
    if last_seen_at is None:
        return OperationalStatus.AWAITING_DATA
    if now - last_seen_at > stale_after:
        return OperationalStatus.OFFLINE
    return OperationalStatus.ONLINE


def status_badge_class(status: OperationalStatus) -> str:
    if status is OperationalStatus.ONLINE:
        return "border-green-200 bg-green-50 text-green-700"
    if status is OperationalStatus.OFFLINE:
        return "border-destructive text-destructive"
    return "border-border text-muted-foreground"
