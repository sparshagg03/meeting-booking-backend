from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from app.slots import day_window, free_dates, free_slots, is_bookable

IST = "Asia/Kolkata"
NY = "America/New_York"
MON = date(2026, 12, 14)  # Monday
SAT = date(2026, 12, 19)
SUN = date(2026, 12, 20)
LONG_AGO = datetime(2020, 1, 1, tzinfo=UTC)


def utc(y, mo, d, h, mi=0):
    return datetime(y, mo, d, h, mi, tzinfo=UTC)


def local(tz, y, mo, d, h, mi=0):
    return datetime(y, mo, d, h, mi, tzinfo=ZoneInfo(tz))


def starts_local(slots):
    return [s.startLocal.strftime("%H:%M") for s in slots]


# ---------- day_window ----------


def test_day_window_utc():
    s, e = day_window(MON, "UTC", "09:00", "17:00")
    assert s == utc(2026, 12, 14, 9) and e == utc(2026, 12, 14, 17)


def test_day_window_kolkata():
    s, e = day_window(MON, IST, "09:00", "18:00")
    assert s.astimezone(UTC) == utc(2026, 12, 14, 3, 30)
    assert e.astimezone(UTC) == utc(2026, 12, 14, 12, 30)


def test_day_window_dst_spring_forward_is_shorter():
    # US DST starts 2027-03-14 02:00 local; 01:00-04:00 local spans only 2 real hours.
    s, e = day_window(date(2027, 3, 14), NY, "01:00", "04:00")
    assert e.astimezone(UTC) - s.astimezone(UTC) == timedelta(hours=2)


# ---------- free_slots ----------


def test_grid_aligned_to_work_start():
    slots = free_slots(MON, "UTC", "09:00", "11:00", [], 30, LONG_AGO, 0)
    assert starts_local(slots) == ["09:00", "09:30", "10:00", "10:30"]
    assert slots[0].endUtc - slots[0].startUtc == timedelta(minutes=30)


def test_slot_fields_utc_and_local():
    slots = free_slots(MON, IST, "09:00", "10:00", [], 30, LONG_AGO, 0)
    first = slots[0]
    assert first.startUtc == utc(2026, 12, 14, 3, 30)
    assert first.startUtc.utcoffset() == timedelta(0)
    assert first.startLocal.utcoffset() == timedelta(hours=5, minutes=30)
    assert first.startLocal == first.startUtc
    assert first.endLocal.strftime("%H:%M") == "09:30"


def test_partial_last_slot_dropped():
    slots = free_slots(MON, "UTC", "09:00", "10:45", [], 30, LONG_AGO, 0)
    assert starts_local(slots) == ["09:00", "09:30", "10:00"]
    assert slots[-1].endUtc <= utc(2026, 12, 14, 10, 45)


def test_duration_60():
    slots = free_slots(MON, "UTC", "09:00", "12:00", [], 60, LONG_AGO, 0)
    assert starts_local(slots) == ["09:00", "10:00", "11:00"]


def test_busy_overlap_excludes_slots():
    busy = [(utc(2026, 12, 14, 9, 15), utc(2026, 12, 14, 10, 5))]
    slots = free_slots(MON, "UTC", "09:00", "11:00", busy, 30, LONG_AGO, 0)
    assert starts_local(slots) == ["10:30"]


def test_touching_edges_not_overlap():
    busy = [(utc(2026, 12, 14, 9, 30), utc(2026, 12, 14, 10, 0))]
    slots = free_slots(MON, "UTC", "09:00", "10:30", busy, 30, LONG_AGO, 0)
    assert starts_local(slots) == ["09:00", "10:00"]


def test_busy_in_other_timezone():
    # 10:00-10:30 IST busy given as 04:30-05:00 UTC.
    busy = [(utc(2026, 12, 14, 4, 30), utc(2026, 12, 14, 5, 0))]
    slots = free_slots(MON, IST, "09:00", "11:00", busy, 30, LONG_AGO, 0)
    assert starts_local(slots) == ["09:00", "09:30", "10:30"]


def test_busy_spanning_whole_day():
    busy = [(utc(2026, 12, 13, 0), utc(2026, 12, 15, 0))]
    assert free_slots(MON, "UTC", "09:00", "17:00", busy, 30, LONG_AGO, 0) == []


def test_weekend_has_no_slots():
    assert free_slots(SAT, "UTC", "09:00", "17:00", [], 30, LONG_AGO, 0) == []
    assert free_slots(SUN, "UTC", "09:00", "17:00", [], 30, LONG_AGO, 0) == []


def test_weekend_judged_in_exec_timezone():
    # Friday 2026-12-18 evening in New York is a weekday although it is Saturday in UTC.
    slots = free_slots(date(2026, 12, 18), NY, "18:00", "20:00", [], 30, LONG_AGO, 0)
    assert len(slots) == 4
    assert slots[-1].startUtc.date() == date(2026, 12, 19)  # Saturday in UTC


def test_past_and_notice_excluded():
    now = utc(2026, 12, 14, 9, 10)
    slots = free_slots(MON, "UTC", "09:00", "12:00", [], 30, now, 60)
    # earliest = 10:10 -> first allowed slot 10:30
    assert starts_local(slots) == ["10:30", "11:00", "11:30"]


def test_notice_boundary_inclusive():
    now = utc(2026, 12, 14, 9, 0)
    slots = free_slots(MON, "UTC", "09:00", "11:00", [], 30, now, 60)
    assert starts_local(slots) == ["10:00", "10:30"]


def test_whole_day_in_past():
    now = utc(2026, 12, 15, 0)
    assert free_slots(MON, "UTC", "09:00", "17:00", [], 30, now, 0) == []


def test_now_in_other_tz():
    # now = 10:00 IST expressed in New York time
    now = local(IST, 2026, 12, 14, 10).astimezone(ZoneInfo(NY))
    slots = free_slots(MON, IST, "09:00", "12:00", [], 30, now, 0)
    assert starts_local(slots) == ["10:00", "10:30", "11:00", "11:30"]


def test_new_york_offsets_before_and_after_dst():
    fri = free_slots(date(2027, 3, 12), NY, "09:00", "10:00", [], 30, LONG_AGO, 0)
    mon = free_slots(date(2027, 3, 15), NY, "09:00", "10:00", [], 30, LONG_AGO, 0)
    assert fri[0].startUtc == utc(2027, 3, 12, 14)  # EST, UTC-5
    assert mon[0].startUtc == utc(2027, 3, 15, 13)  # EDT, UTC-4
    assert starts_local(mon) == ["09:00", "09:30"]


def test_dst_day_is_sunday_no_slots():
    assert free_slots(date(2027, 3, 14), NY, "09:00", "17:00", [], 30, LONG_AGO, 0) == []


def test_invalid_duration():
    assert free_slots(MON, "UTC", "09:00", "17:00", [], 0, LONG_AGO, 0) == []


# ---------- free_dates ----------


def test_free_dates_skips_weekend_and_busy_day():
    tue_busy = [(utc(2026, 12, 15, 0), utc(2026, 12, 16, 0))]
    out = free_dates(MON, 7, "UTC", "09:00", "17:00", tue_busy, 30, LONG_AGO, 0)
    assert out == [date(2026, 12, 14), date(2026, 12, 16), date(2026, 12, 17), date(2026, 12, 18)]


def test_free_dates_skips_today_when_too_late():
    now = utc(2026, 12, 14, 16, 45)
    out = free_dates(MON, 2, "UTC", "09:00", "17:00", [], 30, now, 0)
    assert out == [date(2026, 12, 15)]


def test_free_dates_kolkata_busy_whole_workday():
    # Busy 09:00-18:00 IST on Monday only.
    busy = [(local(IST, 2026, 12, 14, 9), local(IST, 2026, 12, 14, 18))]
    out = free_dates(MON, 2, IST, "09:00", "18:00", busy, 30, LONG_AGO, 0)
    assert out == [date(2026, 12, 15)]


def test_free_dates_zero_days():
    assert free_dates(MON, 0, "UTC", "09:00", "17:00", [], 30, LONG_AGO, 0) == []


# ---------- is_bookable ----------


def test_is_bookable_basic():
    assert is_bookable(utc(2026, 12, 14, 9), 30, "UTC", "09:00", "17:00", LONG_AGO, 0)
    assert is_bookable(utc(2026, 12, 14, 16, 30), 30, "UTC", "09:00", "17:00", LONG_AGO, 0)


def test_is_bookable_off_grid_ok():
    assert is_bookable(utc(2026, 12, 14, 9, 7), 30, "UTC", "09:00", "17:00", LONG_AGO, 0)


def test_is_bookable_outside_hours():
    assert not is_bookable(utc(2026, 12, 14, 8, 59), 30, "UTC", "09:00", "17:00", LONG_AGO, 0)
    assert not is_bookable(utc(2026, 12, 14, 16, 45), 30, "UTC", "09:00", "17:00", LONG_AGO, 0)


def test_is_bookable_weekend():
    assert not is_bookable(utc(2026, 12, 19, 10), 30, "UTC", "09:00", "17:00", LONG_AGO, 0)


def test_is_bookable_notice():
    now = utc(2026, 12, 14, 9)
    assert not is_bookable(utc(2026, 12, 14, 9, 30), 30, "UTC", "09:00", "17:00", now, 60)
    assert is_bookable(utc(2026, 12, 14, 10), 30, "UTC", "09:00", "17:00", now, 60)


def test_is_bookable_kolkata():
    start = utc(2026, 12, 14, 3, 30)  # 09:00 IST
    assert is_bookable(start, 30, IST, "09:00", "18:00", LONG_AGO, 0)
    assert not is_bookable(utc(2026, 12, 14, 3), 30, IST, "09:00", "18:00", LONG_AGO, 0)


def test_is_bookable_weekday_in_exec_tz():
    # Saturday 00:30 UTC == Friday 19:30 in New York.
    assert is_bookable(utc(2026, 12, 19, 0, 30), 30, NY, "09:00", "20:00", LONG_AGO, 0)
    # Monday 03:00 IST == Sunday 21:30 UTC; Monday in Kolkata but before work hours.
    assert not is_bookable(utc(2026, 12, 13, 21, 30), 30, IST, "09:00", "18:00", LONG_AGO, 0)


def test_is_bookable_naive_rejected():
    assert not is_bookable(datetime(2026, 12, 14, 10), 30, "UTC", "09:00", "17:00", LONG_AGO, 0)
