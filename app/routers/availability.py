from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query

from app import slots as slot_math
from app.calendar_svc import CalendarService
from app.config import get_settings
from app.db import BookingsRepo
from app.deps import bookable_executive, get_bookings_repo, get_calendar
from app.errors import ApiError
from app.schemas import DatesResponse, Executive, SlotsResponse

MAX_DAYS_AHEAD = 60  # bookings/slots beyond this are refused

router = APIRouter(prefix="/executives/{executive_id}", tags=["availability"])


def busy_intervals(
    e: Executive, start: datetime, end: datetime, cal: CalendarService, bookings: BookingsRepo
) -> list[tuple[datetime, datetime]]:
    """Google free/busy plus our own bookings (covers the moment between booking and event sync)."""
    busy = list(cal.busy(e.calendarId, start, end))
    for b in bookings.for_executive_between(e.executiveId, start - timedelta(hours=4), end):
        busy.append((_parse(b["startUtc"]), _parse(b["endUtc"])))
    return busy


def _parse(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


@router.get("/dates", response_model=DatesResponse)
def free_dates(
    e: Executive = Depends(bookable_executive),
    duration: int = Query(default=None, ge=15, le=120, description="Meeting length in minutes"),
    days: int = Query(default=None, ge=1, le=60),
    cal: CalendarService = Depends(get_calendar),
    bookings: BookingsRepo = Depends(get_bookings_repo),
):
    s = get_settings()
    duration = duration or s.default_slot_minutes
    days = days or s.booking_window_days
    tz = ZoneInfo(e.timezone)
    now = datetime.now(UTC)
    today = now.astimezone(tz).date()
    start = datetime.combine(today, datetime.min.time(), tz)
    end = start + timedelta(days=days)
    busy = busy_intervals(e, start, end, cal, bookings)
    dates = slot_math.free_dates(
        today, days, e.timezone, e.workStart, e.workEnd, busy, duration, now, s.min_notice_minutes
    )
    return DatesResponse(
        executiveId=e.executiveId, timezone=e.timezone, durationMinutes=duration, dates=dates
    )


@router.get("/slots", response_model=SlotsResponse)
def free_slots(
    date_: date = Query(alias="date", description="YYYY-MM-DD in the executive's timezone"),
    e: Executive = Depends(bookable_executive),
    duration: int = Query(default=None, ge=15, le=120),
    cal: CalendarService = Depends(get_calendar),
    bookings: BookingsRepo = Depends(get_bookings_repo),
):
    s = get_settings()
    duration = duration or s.default_slot_minutes
    now = datetime.now(UTC)
    tz = ZoneInfo(e.timezone)
    if date_ < now.astimezone(tz).date():
        raise ApiError(422, "date_in_past", "Pick today or a later date")
    if date_ > now.astimezone(tz).date() + timedelta(days=MAX_DAYS_AHEAD):
        raise ApiError(422, "date_too_far", f"Pick a date within the next {MAX_DAYS_AHEAD} days")
    win_start, win_end = slot_math.day_window(date_, e.timezone, e.workStart, e.workEnd)
    busy = busy_intervals(e, win_start, win_end, cal, bookings)
    result = slot_math.free_slots(
        date_, e.timezone, e.workStart, e.workEnd, busy, duration, now, s.min_notice_minutes
    )
    return SlotsResponse(
        executiveId=e.executiveId, date=date_, timezone=e.timezone, durationMinutes=duration, slots=result
    )
