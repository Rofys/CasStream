from datetime import datetime, timedelta, timezone


def utcnow() -> datetime:
    """Returns timezone-aware current UTC datetime."""
    return datetime.now(timezone.utc)


def ensure_utc(dt: datetime | None) -> datetime | None:
    """Ensures a datetime is timezone-aware in UTC."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


# All CasStream records postdate Moscow's switch to permanent UTC+3.
MSK = timezone(timedelta(hours=3), "MSK")


def moscow_time(dt: datetime | None, fmt: str = "%d.%m %H:%M МСК") -> str:
    utc = ensure_utc(dt)
    return utc.astimezone(MSK).strftime(fmt) if utc else ""
