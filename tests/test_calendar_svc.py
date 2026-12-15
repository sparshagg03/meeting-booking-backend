from datetime import UTC, datetime
from unittest.mock import MagicMock

import httplib2
import pytest
from googleapiclient.errors import HttpError

from app.calendar_svc import CalendarService
from app.errors import ApiError

CAL = "exec@example.com"
START = datetime(2026, 12, 14, 0, tzinfo=UTC)
END = datetime(2026, 12, 15, 0, tzinfo=UTC)


def http_error(status: int) -> HttpError:
    return HttpError(httplib2.Response({"status": status}), b'{"error": {"message": "x"}}')


def svc_with_freebusy(response=None, error=None):
    service = MagicMock()
    execute = service.freebusy.return_value.query.return_value.execute
    if error is not None:
        execute.side_effect = error
    else:
        execute.return_value = response
    return service


def test_init_without_key_file_does_not_build():
    CalendarService()  # must not raise or touch the network


def test_missing_key_file_raises_not_configured(monkeypatch):
    from app import calendar_svc

    settings = MagicMock(google_sa_key_path="does/not/exist.json")
    monkeypatch.setattr(calendar_svc, "get_settings", lambda: settings)
    with pytest.raises(ApiError) as ei:
        CalendarService().busy(CAL, START, END)
    assert ei.value.status == 500 and ei.value.error == "calendar_not_configured"


def test_busy_parses_intervals_and_sends_query():
    service = svc_with_freebusy(
        {
            "calendars": {
                CAL: {
                    "busy": [
                        {"start": "2026-12-14T04:00:00Z", "end": "2026-12-14T05:00:00Z"},
                        {"start": "2026-12-14T10:00:00+05:30", "end": "2026-12-14T10:30:00+05:30"},
                    ]
                }
            }
        }
    )
    out = CalendarService(service).busy(CAL, START, END)
    assert out == [
        (datetime(2026, 12, 14, 4, tzinfo=UTC), datetime(2026, 12, 14, 5, tzinfo=UTC)),
        (datetime(2026, 12, 14, 4, 30, tzinfo=UTC), datetime(2026, 12, 14, 5, tzinfo=UTC)),
    ]
    assert all(s.tzinfo is not None for s, _ in out)
    body = service.freebusy.return_value.query.call_args.kwargs["body"]
    assert body["items"] == [{"id": CAL}]
    assert body["timeMin"] == "2026-12-14T00:00:00Z"
    assert body["timeMax"] == "2026-12-15T00:00:00Z"


def test_busy_empty():
    service = svc_with_freebusy({"calendars": {CAL: {"busy": []}}})
    assert CalendarService(service).busy(CAL, START, END) == []


def test_busy_calendar_errors_not_accessible():
    errors = [{"domain": "global", "reason": "notFound"}]
    service = svc_with_freebusy({"calendars": {CAL: {"errors": errors}}})
    with pytest.raises(ApiError) as ei:
        CalendarService(service).busy(CAL, START, END)
    assert ei.value.status == 502 and ei.value.error == "calendar_not_accessible"
    # Client sees a generic message; the calendar id and sharing hint stay in the server log.
    assert CAL not in ei.value.detail and "notFound" not in ei.value.detail


def test_transport_error_maps_to_502():
    service = MagicMock()
    service.freebusy.return_value.query.return_value.execute.side_effect = TimeoutError("timed out")
    with pytest.raises(ApiError) as ei:
        CalendarService(service).busy(CAL, START, END)
    assert ei.value.status == 502 and ei.value.error == "calendar_error"


def test_delete_events_for_booking_is_best_effort():
    service = MagicMock()
    service.events.return_value.list.return_value.execute.return_value = {"items": [{"id": "e1"}]}
    assert CalendarService(service).delete_events_for_booking(CAL, START, END, "b-1") == 1
    kwargs = service.events.return_value.list.call_args.kwargs
    assert kwargs["privateExtendedProperty"] == "bookingId=b-1"
    service.events.return_value.list.return_value.execute.side_effect = RuntimeError("down")
    assert CalendarService(service).delete_events_for_booking(CAL, START, END, "b-1") == 0


@pytest.mark.parametrize("status", [403, 404])
def test_busy_http_403_404_not_accessible(status):
    service = svc_with_freebusy(error=http_error(status))
    with pytest.raises(ApiError) as ei:
        CalendarService(service).busy(CAL, START, END)
    assert ei.value.status == 502 and ei.value.error == "calendar_not_accessible"


def test_busy_http_500_calendar_error():
    service = svc_with_freebusy(error=http_error(500))
    with pytest.raises(ApiError) as ei:
        CalendarService(service).busy(CAL, START, END)
    assert ei.value.status == 502 and ei.value.error == "calendar_error"


def test_create_event_body():
    service = MagicMock()
    insert = service.events.return_value.insert
    insert.return_value.execute.return_value = {"id": "ev1", "htmlLink": "https://cal/ev1"}
    out = CalendarService(service).create_event(
        CAL, START, datetime(2026, 12, 14, 0, 30, tzinfo=UTC), "Meeting", "desc", "bk-1"
    )
    assert out == ("ev1", "https://cal/ev1")
    kwargs = insert.call_args.kwargs
    assert kwargs["calendarId"] == CAL
    assert kwargs["sendUpdates"] == "none"
    body = kwargs["body"]
    assert "attendees" not in body
    assert body["extendedProperties"] == {"private": {"bookingId": "bk-1"}}
    assert body["summary"] == "Meeting" and body["description"] == "desc"
    assert body["start"] == {"dateTime": "2026-12-14T00:00:00Z"}
    assert body["end"] == {"dateTime": "2026-12-14T00:30:00Z"}


def test_create_event_http_error():
    service = MagicMock()
    service.events.return_value.insert.return_value.execute.side_effect = http_error(403)
    with pytest.raises(ApiError) as ei:
        CalendarService(service).create_event(CAL, START, END, "s", "d", "b")
    assert ei.value.error == "calendar_not_accessible"


def test_delete_event():
    service = MagicMock()
    CalendarService(service).delete_event(CAL, "ev1")
    kwargs = service.events.return_value.delete.call_args.kwargs
    assert kwargs["calendarId"] == CAL and kwargs["eventId"] == "ev1"


def test_delete_event_gone_is_ok():
    service = MagicMock()
    service.events.return_value.delete.return_value.execute.side_effect = http_error(410)
    CalendarService(service).delete_event(CAL, "ev1")


def test_delete_event_error():
    service = MagicMock()
    service.events.return_value.delete.return_value.execute.side_effect = http_error(500)
    with pytest.raises(ApiError) as ei:
        CalendarService(service).delete_event(CAL, "ev1")
    assert ei.value.error == "calendar_error"
