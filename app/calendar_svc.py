"""Google Calendar access through a service account.

The executive's calendar must be shared with the service account's email with the
"Make changes to events" permission. Events are created without attendees: a service
account without domain-wide delegation cannot invite attendees.
"""

import logging
import os
from datetime import UTC, datetime
from typing import Any

from googleapiclient.errors import HttpError

from app.config import get_settings
from app.errors import ApiError

log = logging.getLogger("booking.calendar")

SCOPES = ["https://www.googleapis.com/auth/calendar"]

_SHARE_HINT = (
    "Share the calendar with the service account's email (Calendar settings > "
    "Share with specific people) with the permission 'Make changes to events'."
)


def _rfc3339(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _parse(value: str) -> datetime:
    dt = datetime.fromisoformat(value)
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


# Client-facing details stay generic: calendar ids (often executives' emails) and raw Google
# errors go to the server log only.
NOT_ACCESSIBLE = "This executive's calendar is not available right now. Please try again later."
CALENDAR_FAILED = "The calendar service failed. Please try again."


def _not_accessible(calendar_id: str, why: str) -> ApiError:
    log.error("Calendar %s not accessible to the service account (%s). %s", calendar_id, why, _SHARE_HINT)
    return ApiError(502, "calendar_not_accessible", NOT_ACCESSIBLE)


def _wrap_http_error(exc: HttpError, calendar_id: str) -> ApiError:
    status = getattr(exc.resp, "status", None)
    try:
        status = int(status) if status is not None else None
    except (TypeError, ValueError):
        status = None
    if status in (403, 404):
        return _not_accessible(calendar_id, f"HTTP {status}")
    log.error("Google Calendar request failed for %s (HTTP %s): %s", calendar_id, status, exc)
    return ApiError(502, "calendar_error", CALENDAR_FAILED)


def _wrap_other(exc: Exception, calendar_id: str) -> ApiError:
    """Transport/auth errors (timeouts, DNS, RefreshError...) -> 502 with the standard shape."""
    log.error("Google Calendar call failed for %s: %s: %s", calendar_id, type(exc).__name__, exc)
    return ApiError(502, "calendar_error", CALENDAR_FAILED)


class CalendarService:
    def __init__(self, service: Any = None):
        self._service = service

    def _svc(self) -> Any:
        if self._service is None:
            path = get_settings().google_sa_key_path
            if not path or not os.path.isfile(path):
                log.error("Service account key not found at %s (GOOGLE_SA_KEY_PATH)", path)
                raise ApiError(
                    500,
                    "calendar_not_configured",
                    "Calendar integration is not configured (service account key missing).",
                )
            from google.oauth2.service_account import Credentials
            from googleapiclient.discovery import build

            try:
                creds = Credentials.from_service_account_file(path, scopes=SCOPES)
            except (OSError, ValueError) as exc:
                raise ApiError(
                    500, "calendar_not_configured", "Calendar integration is not configured (bad key)."
                ) from exc
            self._service = build("calendar", "v3", credentials=creds, cache_discovery=False)
        return self._service

    def busy(self, calendar_id: str, start: datetime, end: datetime) -> list[tuple[datetime, datetime]]:
        body = {"timeMin": _rfc3339(start), "timeMax": _rfc3339(end), "items": [{"id": calendar_id}]}
        try:
            resp = self._svc().freebusy().query(body=body).execute()
        except HttpError as exc:
            raise _wrap_http_error(exc, calendar_id) from exc
        except ApiError:
            raise
        except Exception as exc:
            raise _wrap_other(exc, calendar_id) from exc
        cal = (resp.get("calendars") or {}).get(calendar_id)
        if cal is None:
            log.error("Free/busy response did not include calendar %s", calendar_id)
            raise ApiError(502, "calendar_error", CALENDAR_FAILED)
        errors = cal.get("errors") or []
        if errors:
            reasons = ", ".join(str(e.get("reason", "unknown")) for e in errors)
            raise _not_accessible(calendar_id, reasons)
        return [(_parse(b["start"]), _parse(b["end"])) for b in cal.get("busy") or []]

    def create_event(
        self,
        calendar_id: str,
        start: datetime,
        end: datetime,
        summary: str,
        description: str,
        booking_id: str,
    ) -> tuple[str, str]:
        body = {
            "summary": summary,
            "description": description,
            "start": {"dateTime": _rfc3339(start)},
            "end": {"dateTime": _rfc3339(end)},
            "extendedProperties": {"private": {"bookingId": booking_id}},
        }
        try:
            event = (
                self._svc().events().insert(calendarId=calendar_id, body=body, sendUpdates="none").execute()
            )
        except HttpError as exc:
            raise _wrap_http_error(exc, calendar_id) from exc
        except ApiError:
            raise
        except Exception as exc:
            raise _wrap_other(exc, calendar_id) from exc
        return event["id"], event.get("htmlLink", "")

    def delete_event(self, calendar_id: str, event_id: str) -> None:
        try:
            self._svc().events().delete(
                calendarId=calendar_id, eventId=event_id, sendUpdates="none"
            ).execute()
        except HttpError as exc:
            if getattr(exc.resp, "status", None) in (410, "410"):
                return  # already deleted
            raise _wrap_http_error(exc, calendar_id) from exc

    def delete_events_for_booking(
        self, calendar_id: str, start: datetime, end: datetime, booking_id: str
    ) -> int:
        """Best-effort rollback: delete any event tagged with this bookingId. Never raises."""
        try:
            items = (
                self._svc()
                .events()
                .list(
                    calendarId=calendar_id,
                    timeMin=_rfc3339(start),
                    timeMax=_rfc3339(end),
                    privateExtendedProperty=f"bookingId={booking_id}",
                    singleEvents=True,
                )
                .execute()
                .get("items", [])
            )
            for ev in items:
                self.delete_event(calendar_id, ev["id"])
            if items:
                log.warning("Rolled back %d calendar event(s) for booking %s", len(items), booking_id)
            return len(items)
        except Exception:
            log.exception("Could not check/remove calendar events for booking %s", booking_id)
            return 0
