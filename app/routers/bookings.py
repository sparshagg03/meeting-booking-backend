import logging
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends

from app import slots as slot_math
from app.auth import current_user
from app.calendar_svc import CalendarService
from app.config import get_settings
from app.db import BookingsRepo, ExecutivesRepo, iso_utc
from app.deps import get_bookings_repo, get_calendar, get_exec_repo, is_self
from app.errors import ApiError
from app.routers.availability import MAX_DAYS_AHEAD, busy_intervals
from app.schemas import BookingOut, BookingRequest, User

router = APIRouter(prefix="/bookings", tags=["bookings"])
log = logging.getLogger("booking")


def _overlaps(a_start, a_end, b_start, b_end) -> bool:
    return a_start < b_end and b_start < a_end


@router.post("", response_model=BookingOut, status_code=201)
def create_booking(
    body: BookingRequest,
    user: User = Depends(current_user),
    execs: ExecutivesRepo = Depends(get_exec_repo),
    cal: CalendarService = Depends(get_calendar),
    bookings: BookingsRepo = Depends(get_bookings_repo),
):
    s = get_settings()
    e = execs.get(body.executiveId)
    if e is None:
        raise ApiError(404, "executive_not_found", f"No active executive with id {body.executiveId}")
    if is_self(user, e):
        raise ApiError(403, "cannot_book_self", "You cannot book a meeting with yourself")
    if body.start.tzinfo is None:
        raise ApiError(
            422, "start_needs_timezone", "start must include a timezone, e.g. 2026-12-15T04:30:00Z"
        )

    start = body.start.astimezone(UTC).replace(second=0, microsecond=0)
    end = start + timedelta(minutes=body.durationMinutes)
    now = datetime.now(UTC)
    if not slot_math.is_bookable(
        start, body.durationMinutes, e.timezone, e.workStart, e.workEnd, now, s.min_notice_minutes
    ):
        raise ApiError(
            422, "slot_not_bookable", "Outside working hours, on a weekend, in the past or too short notice"
        )
    if start > now + timedelta(days=MAX_DAYS_AHEAD):
        raise ApiError(422, "date_too_far", f"Pick a date within the next {MAX_DAYS_AHEAD} days")

    # 1. Re-check live availability (the UI may be stale).
    for b_start, b_end in busy_intervals(e, start, end, cal, bookings):
        if _overlaps(start, end, b_start, b_end):
            raise ApiError(409, "slot_taken", "That time is no longer free; pick another slot")

    # 2. Claim the slot atomically (two requests for the same start time cannot both win).
    booking_id = str(uuid.uuid4())
    created = datetime.now(UTC)
    item = {
        "executiveId": e.executiveId,
        "startUtc": iso_utc(start),
        "endUtc": iso_utc(end),
        "bookingId": booking_id,
        "userSub": user.sub,
        "userEmail": user.email,
        "topic": body.topic.strip(),
        "notes": body.notes.strip(),
        "createdAt": iso_utc(created),
    }
    if not bookings.put_new(item):
        raise ApiError(409, "slot_taken", "That time was just booked by someone else")

    # 3. Put it on the executive's Google Calendar; undo the claim if that fails.
    who = user.name or user.email
    description = f"Booked by: {who} <{user.email}>\nTopic: {item['topic']}"
    if item["notes"]:
        description += f"\nNotes: {item['notes']}"
    description += f"\nBooking id: {booking_id}"
    try:
        event_id, html_link = cal.create_event(
            e.calendarId, start, end, f"Meeting: {item['topic'][:80]} — {who}", description, booking_id
        )
    except Exception:
        log.exception("Calendar insert failed for booking %s; rolling back", booking_id)
        # A timeout may hide an event Google did create: remove it so calendar and table agree.
        cal.delete_events_for_booking(e.calendarId, start, end, booking_id)
        try:
            bookings.delete(e.executiveId, item["startUtc"])
        except Exception:
            log.exception("ROLLBACK FAILED: booking row %s/%s remains", e.executiveId, item["startUtc"])
        raise  # the original calendar error
    try:
        bookings.set_event(e.executiveId, item["startUtc"], event_id, html_link)
    except Exception:
        # The booking exists (row + event); only the link-back failed. Don't tell the user it failed.
        log.exception("Booking %s created but event id not saved (event %s)", booking_id, event_id)
    log.info("Booked %s with %s at %s", booking_id, e.executiveId, item["startUtc"])

    return BookingOut(
        bookingId=booking_id,
        executiveId=e.executiveId,
        executiveName=e.name,
        topic=item["topic"],
        notes=item["notes"],
        startUtc=start,
        endUtc=end,
        htmlLink=html_link,
        createdAt=created,
    )


@router.get("/me", response_model=list[BookingOut])
def my_bookings(
    user: User = Depends(current_user),
    execs: ExecutivesRepo = Depends(get_exec_repo),
    bookings: BookingsRepo = Depends(get_bookings_repo),
):
    names = {e.executiveId: e.name for e in execs.list_active()}
    return [
        BookingOut(
            bookingId=i["bookingId"],
            executiveId=i["executiveId"],
            executiveName=names.get(i["executiveId"]),
            topic=i["topic"],
            notes=i.get("notes", ""),
            startUtc=i["startUtc"],
            endUtc=i["endUtc"],
            htmlLink=i.get("htmlLink"),
            createdAt=i["createdAt"],
        )
        for i in bookings.for_user(user.sub)
    ]
