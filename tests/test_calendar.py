from datetime import date

from conftest import requires_data

from policy_pilot.tools import calendar as cal


@requires_data
def test_ten_business_days_skips_thanksgiving():
    r = cal.deadline(date(2026, 11, 25), 10, "business_days")
    assert r["due_date"] == "2026-12-10"
    assert any("Thanksgiving" in h for h in r["holidays_skipped"])


@requires_data
def test_juneteenth_and_columbus_day_are_skipped():
    assert cal.deadline(date(2026, 6, 15), 10, "business_days")["due_date"] == "2026-06-30"
    assert cal.deadline(date(2026, 10, 7), 10, "business_days")["due_date"] == "2026-10-22"


@requires_data
def test_five_business_days_over_christmas():
    assert cal.deadline(date(2026, 12, 18), 5, "business_days")["due_date"] == "2026-12-28"


@requires_data
def test_calendar_days_do_not_roll_unless_asked():
    r = cal.deadline(date(2026, 10, 5), 90, "calendar_days")
    assert r["due_date"] == "2027-01-03"  # a Sunday: Reg Z 90-day limit does not roll
    rolled = cal.deadline(date(2026, 10, 5), 90, "calendar_days", roll_forward=True)
    assert rolled["due_date"] == "2027-01-04"


@requires_data
def test_saturday_holiday_friday_is_a_business_day():
    # July 4, 2026 is a Saturday; the Federal Reserve stays open on Friday July 3.
    assert cal.is_business_day(date(2026, 7, 3))


@requires_data
def test_elapsed_counts_after_start():
    e = cal.elapsed(date(2021, 1, 12), date(2021, 2, 1))
    assert e["business_days"] == 13  # MLK day 2021-01-18 excluded
    assert cal.elapsed(date(2026, 9, 25), date(2026, 11, 25))["calendar_days"] == 61
