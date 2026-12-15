"""End-to-end API tests: moto DynamoDB, fake Google Calendar, fake matcher. No network."""

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import boto3
import pytest
from fastapi.testclient import TestClient
from moto import mock_aws

from app import auth as auth_mod
from app.config import Settings
from app.db import BookingsRepo, ExecutivesRepo
from app.deps import get_bookings_repo, get_calendar, get_exec_repo, get_matcher
from app.errors import ApiError
from app.main import app
from app.schemas import NO_MATCH_MESSAGE, ExecutiveOut, SearchResponse

IST = ZoneInfo("Asia/Kolkata")
ME = "neha.kapoor@demo-exec.example"  # the caller is also an executive
OTHER = "tester@example.com"

EXECS = [
    {
        "executiveId": eid,
        "name": name,
        "email": email,
        "title": title,
        "bio": "",
        "topics": topics,
        "calendarId": f"{eid}@cal",
        "timezone": "Asia/Kolkata",
        "workStart": "09:00",
        "workEnd": "18:00",
        "active": True,
    }
    for eid, name, email, title, topics in [
        ("exec-cto", "Priya Raman", "priya.raman@demo-exec.example", "CTO", ["cloud"]),
        ("exec-cfo", "Arjun Mehta", "arjun.mehta@demo-exec.example", "CFO", ["budgeting"]),
        ("exec-chro", "Neha Kapoor", ME, "CHRO", ["hiring"]),
    ]
]


class FakeCalendar:
    def __init__(self):
        self.busy_blocks: list[tuple[datetime, datetime]] = []
        self.events: list[dict] = []
        self.fail_insert = False

    def busy(self, calendar_id, start, end):
        return [(s, e) for s, e in self.busy_blocks if s < end and start < e]

    def create_event(self, calendar_id, start, end, summary, description, booking_id):
        if self.fail_insert:
            raise ApiError(502, "calendar_error", "boom")
        self.events.append({"calendarId": calendar_id, "start": start, "end": end, "summary": summary})
        return f"evt-{len(self.events)}", f"https://calendar.example/evt-{len(self.events)}"

    def delete_events_for_booking(self, calendar_id, start, end, booking_id):
        self.rollbacks = getattr(self, "rollbacks", 0) + 1
        return 0


class FakeMatcher:
    """Matches by checking the topic contains a topic tag; enough to test the routing."""

    def search(self, topic, executives):
        hits = [e for e in executives if any(t in topic.lower() for t in e.topics)]
        if not hits:
            return SearchResponse(
                matched=False,
                message=NO_MATCH_MESSAGE,
                method="none",
                executives=[ExecutiveOut.from_exec(e) for e in sorted(executives, key=lambda e: e.name)],
            )
        return SearchResponse(
            matched=True,
            method="llm",
            executives=[ExecutiveOut.from_exec(e, 0.9, "fits") for e in hits],
        )


def next_weekday_10am_ist(days_ahead: int = 2) -> datetime:
    d = datetime.now(IST).date() + timedelta(days=days_ahead)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return datetime(d.year, d.month, d.day, 10, 0, tzinfo=IST)


@pytest.fixture
def ctx(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-south-1")
    monkeypatch.setattr(auth_mod, "get_settings", lambda: Settings(dev_auth=True))
    with mock_aws():
        ddb = boto3.resource("dynamodb", region_name="ap-south-1")
        ex = ddb.create_table(
            TableName="ex",
            KeySchema=[{"AttributeName": "executiveId", "KeyType": "HASH"}],
            AttributeDefinitions=[{"AttributeName": "executiveId", "AttributeType": "S"}],
            BillingMode="PAY_PER_REQUEST",
        )
        bk = ddb.create_table(
            TableName="bk",
            KeySchema=[
                {"AttributeName": "executiveId", "KeyType": "HASH"},
                {"AttributeName": "startUtc", "KeyType": "RANGE"},
            ],
            AttributeDefinitions=[
                {"AttributeName": "executiveId", "AttributeType": "S"},
                {"AttributeName": "startUtc", "AttributeType": "S"},
                {"AttributeName": "userSub", "AttributeType": "S"},
            ],
            GlobalSecondaryIndexes=[
                {
                    "IndexName": "userSub-index",
                    "KeySchema": [
                        {"AttributeName": "userSub", "KeyType": "HASH"},
                        {"AttributeName": "startUtc", "KeyType": "RANGE"},
                    ],
                    "Projection": {"ProjectionType": "ALL"},
                }
            ],
            BillingMode="PAY_PER_REQUEST",
        )
        for e in EXECS:
            ex.put_item(Item=e)
        cal = FakeCalendar()
        app.dependency_overrides = {
            get_exec_repo: lambda: ExecutivesRepo(table=ex),
            get_bookings_repo: lambda: BookingsRepo(table=bk),
            get_calendar: lambda: cal,
            get_matcher: lambda: FakeMatcher(),
        }
        yield TestClient(app), cal
        app.dependency_overrides = {}


def h(email=ME):
    return {"X-Dev-Email": email}


def ids(resp):
    return [e["id"] for e in resp.json()["executives"]]


def test_requires_auth(ctx):
    client, _ = ctx
    r = client.get("/executives")
    assert r.status_code == 401 and r.json()["error"] == "unauthorized"


def test_list_excludes_caller(ctx):
    client, _ = ctx
    r = client.get("/executives", headers=h())
    assert r.status_code == 200
    assert "exec-chro" not in [e["id"] for e in r.json()]
    assert {"email", "calendarId"}.isdisjoint(r.json()[0])  # internal fields never leak


def test_search_match_excludes_caller(ctx):
    client, _ = ctx
    r = client.post("/executives/search", json={"topic": "hiring plus cloud migration"}, headers=h())
    assert r.json()["matched"] is True
    assert ids(r) == ["exec-cto"]  # exec-chro matched "hiring" but is the caller


def test_search_no_match_returns_all_but_caller(ctx):
    client, _ = ctx
    r = client.post("/executives/search", json={"topic": "underwater basket weaving"}, headers=h())
    body = r.json()
    assert body["matched"] is False and body["message"] == NO_MATCH_MESSAGE
    assert sorted(ids(r)) == ["exec-cfo", "exec-cto"]


def test_cannot_view_or_book_self(ctx):
    client, _ = ctx
    assert client.get("/executives/exec-chro/dates", headers=h()).status_code == 403
    start = next_weekday_10am_ist()
    r = client.post(
        "/bookings",
        json={"executiveId": "exec-chro", "start": start.isoformat(), "topic": "x y"},
        headers=h(),
    )
    assert r.status_code == 403 and r.json()["error"] == "cannot_book_self"


def test_slots_hide_busy_time(ctx):
    client, cal = ctx
    start = next_weekday_10am_ist()
    cal.busy_blocks = [(start, start + timedelta(hours=1))]
    r = client.get(f"/executives/exec-cto/slots?date={start.date()}", headers=h(OTHER))
    assert r.status_code == 200
    starts = [datetime.fromisoformat(s["startLocal"]).strftime("%H:%M") for s in r.json()["slots"]]
    assert "09:30" in starts and "10:00" not in starts and "10:30" not in starts and "11:00" in starts


def test_dates_skip_fully_busy_day(ctx):
    client, cal = ctx
    busy_day = next_weekday_10am_ist().date()
    day_start = datetime(busy_day.year, busy_day.month, busy_day.day, tzinfo=IST)
    cal.busy_blocks = [(day_start, day_start + timedelta(days=1))]
    r = client.get("/executives/exec-cto/dates?days=7", headers=h(OTHER))
    dates = [date.fromisoformat(d) for d in r.json()["dates"]]
    assert dates and busy_day not in dates and all(d.weekday() < 5 for d in dates)


def test_book_then_double_book_conflicts(ctx):
    client, cal = ctx
    start = next_weekday_10am_ist()
    body = {"executiveId": "exec-cto", "start": start.isoformat(), "topic": "Cloud costs", "notes": "n"}
    r = client.post("/bookings", json=body, headers=h(OTHER))
    assert r.status_code == 201, r.text
    assert r.json()["htmlLink"].startswith("https://") and len(cal.events) == 1
    assert cal.events[0]["start"] == start.astimezone(UTC)

    r2 = client.post("/bookings", json=body, headers=h(ME))
    assert r2.status_code == 409 and r2.json()["error"] == "slot_taken"

    # Booked slot disappears from availability and shows in "my bookings".
    slots = client.get(f"/executives/exec-cto/slots?date={start.date()}", headers=h(OTHER)).json()["slots"]
    assert all(datetime.fromisoformat(s["startUtc"]) != start for s in slots)
    mine = client.get("/bookings/me", headers=h(OTHER)).json()
    assert [b["executiveName"] for b in mine] == ["Priya Raman"]


def test_booking_busy_on_google_conflicts(ctx):
    client, cal = ctx
    start = next_weekday_10am_ist()
    cal.busy_blocks = [(start + timedelta(minutes=15), start + timedelta(minutes=45))]
    r = client.post(
        "/bookings",
        json={"executiveId": "exec-cfo", "start": start.isoformat(), "topic": "Budget"},
        headers=h(OTHER),
    )
    assert r.status_code == 409


def test_booking_outside_hours_or_past_rejected(ctx):
    client, _ = ctx
    late = next_weekday_10am_ist().replace(hour=19)
    past = datetime.now(UTC) - timedelta(days=1)
    for start in (late, past):
        r = client.post(
            "/bookings",
            json={"executiveId": "exec-cfo", "start": start.isoformat(), "topic": "Budget"},
            headers=h(OTHER),
        )
        assert r.status_code == 422 and r.json()["error"] == "slot_not_bookable"


def test_calendar_failure_rolls_back(ctx):
    client, cal = ctx
    cal.fail_insert = True
    start = next_weekday_10am_ist()
    body = {"executiveId": "exec-cfo", "start": start.isoformat(), "topic": "Budget"}
    assert client.post("/bookings", json=body, headers=h(OTHER)).status_code == 502
    assert client.get("/bookings/me", headers=h(OTHER)).json() == []
    cal.fail_insert = False
    assert client.post("/bookings", json=body, headers=h(OTHER)).status_code == 201


def test_booking_too_far_ahead_rejected(ctx):
    client, _ = ctx
    far = next_weekday_10am_ist(days_ahead=90)
    r = client.post(
        "/bookings",
        json={"executiveId": "exec-cfo", "start": far.isoformat(), "topic": "Budget"},
        headers=h(OTHER),
    )
    assert r.status_code == 422 and r.json()["error"] == "date_too_far"


def test_blank_topic_rejected(ctx):
    client, _ = ctx
    start = next_weekday_10am_ist()
    r = client.post(
        "/bookings",
        json={"executiveId": "exec-cfo", "start": start.isoformat(), "topic": "    "},
        headers=h(OTHER),
    )
    assert r.status_code == 422
    assert client.post("/executives/search", json={"topic": "  "}, headers=h(OTHER)).status_code == 422


def test_link_back_failure_still_books(ctx, monkeypatch):
    client, cal = ctx

    def boom(*a, **k):
        raise ApiError(503, "aws_session_expired", "expired")

    monkeypatch.setattr(BookingsRepo, "set_event", boom)
    start = next_weekday_10am_ist()
    r = client.post(
        "/bookings",
        json={"executiveId": "exec-cfo", "start": start.isoformat(), "topic": "Budget"},
        headers=h(OTHER),
    )
    assert r.status_code == 201 and len(cal.events) == 1


def test_rollback_failure_returns_original_error(ctx, monkeypatch):
    client, cal = ctx
    cal.fail_insert = True

    def boom(*a, **k):
        raise ApiError(503, "aws_session_expired", "expired")

    monkeypatch.setattr(BookingsRepo, "delete", boom)
    start = next_weekday_10am_ist()
    r = client.post(
        "/bookings",
        json={"executiveId": "exec-cfo", "start": start.isoformat(), "topic": "Budget"},
        headers=h(OTHER),
    )
    assert r.status_code == 502 and r.json()["error"] == "calendar_error"
    assert cal.rollbacks == 1


def test_unexpected_error_keeps_error_shape(ctx):
    client, _ = ctx

    class Broken:
        def search(self, *a):
            raise RuntimeError("kaboom")

    app.dependency_overrides[get_matcher] = lambda: Broken()
    r = TestClient(app, raise_server_exceptions=False).post(
        "/executives/search", json={"topic": "anything"}, headers=h(OTHER)
    )
    assert r.status_code == 500 and r.json() == {
        "error": "internal_error",
        "detail": "Unexpected server error",
    }
