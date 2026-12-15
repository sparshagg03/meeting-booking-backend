"""Free-slot computation. Pure functions: no I/O, no clock reads (callers pass `now`).

All interval arithmetic is done on absolute instants (UTC), so DST days are handled
correctly: a slot is always exactly `duration_min` long in real time.
"""

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from app.schemas import Slot

Interval = tuple[datetime, datetime]  # tz-aware, any tz


def _hhmm(value: str) -> time:
    hours, minutes = value.split(":")
    return time(int(hours), int(minutes))


def _is_weekend(day: date) -> bool:
    return day.weekday() >= 5  # Sat=5, Sun=6


def day_window(day: date, tz: str, work_start: str, work_end: str) -> Interval:
    """Local work hours on `day` as aware datetimes in `tz`."""
    zone = ZoneInfo(tz)
    start = datetime.combine(day, _hhmm(work_start), tzinfo=zone)
    end = datetime.combine(day, _hhmm(work_end), tzinfo=zone)
    return start, end


def _overlaps(a_start: datetime, a_end: datetime, b_start: datetime, b_end: datetime) -> bool:
    # Half-open intervals: touching edges do not overlap.
    return a_start < b_end and b_start < a_end


def free_slots(
    day: date,
    tz: str,
    work_start: str,
    work_end: str,
    busy: list[Interval],
    duration_min: int,
    now: datetime,
    min_notice_min: int,
) -> list[Slot]:
    if duration_min <= 0 or _is_weekend(day):
        return []
    zone = ZoneInfo(tz)
    win_start, win_end = day_window(day, tz, work_start, work_end)
    start_utc = win_start.astimezone(UTC)
    end_utc = win_end.astimezone(UTC)
    earliest = now.astimezone(UTC) + timedelta(minutes=min_notice_min)
    step = timedelta(minutes=duration_min)

    # Only busy intervals touching this day's window matter.
    day_busy = [
        (b0.astimezone(UTC), b1.astimezone(UTC)) for b0, b1 in busy if _overlaps(b0, b1, start_utc, end_utc)
    ]

    slots: list[Slot] = []
    cur = start_utc
    while cur + step <= end_utc:
        nxt = cur + step
        if cur >= earliest and not any(_overlaps(cur, nxt, b0, b1) for b0, b1 in day_busy):
            slots.append(
                Slot(
                    startUtc=cur,
                    endUtc=nxt,
                    startLocal=cur.astimezone(zone),
                    endLocal=nxt.astimezone(zone),
                )
            )
        cur = nxt
    return slots


def free_dates(
    start_day: date,
    days: int,
    tz: str,
    work_start: str,
    work_end: str,
    busy: list[Interval],
    duration_min: int,
    now: datetime,
    min_notice_min: int,
) -> list[date]:
    out: list[date] = []
    for i in range(max(days, 0)):
        day = start_day + timedelta(days=i)
        if free_slots(day, tz, work_start, work_end, busy, duration_min, now, min_notice_min):
            out.append(day)
    return out


def is_bookable(
    start: datetime,
    duration_min: int,
    tz: str,
    work_start: str,
    work_end: str,
    now: datetime,
    min_notice_min: int,
) -> bool:
    """True if [start, start+duration] is inside work hours on a weekday in `tz` and respects notice.

    Naive `start` is rejected (returns False). Off-grid starts are allowed.
    """
    if start.tzinfo is None or start.utcoffset() is None or duration_min <= 0:
        return False
    zone = ZoneInfo(tz)
    local_day = start.astimezone(zone).date()
    if _is_weekend(local_day):
        return False
    win_start, win_end = day_window(local_day, tz, work_start, work_end)
    s = start.astimezone(UTC)
    e = s + timedelta(minutes=duration_min)
    if s < win_start.astimezone(UTC) or e > win_end.astimezone(UTC):
        return False
    return s >= now.astimezone(UTC) + timedelta(minutes=min_notice_min)
