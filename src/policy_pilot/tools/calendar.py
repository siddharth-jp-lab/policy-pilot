"""Business-day and calendar-day deadline maths.

Business day (CPS-SOP-231 / 12 CFR 1005.2(d) as applied by Harborline):
Monday-Friday, excluding federal holidays observed by the Federal Reserve
Banks. When a holiday falls on a Saturday the Federal Reserve stays open on
the Friday before, so only ``federal_reserve_closed`` dates are skipped.
"""

from __future__ import annotations

import csv
from datetime import date, timedelta
from functools import lru_cache

from policy_pilot.config import get_settings


@lru_cache(maxsize=1)
def holidays() -> dict[date, str]:
    path = get_settings().real_dir / "calendar/us_federal_holidays.csv"
    out: dict[date, str] = {}
    with open(path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            if row["federal_reserve_closed"].strip().lower() == "true":
                out[date.fromisoformat(row["date"])] = row["name"]
    return out


def is_business_day(d: date) -> bool:
    return d.weekday() < 5 and d not in holidays()


def add_business_days(start: date, n: int) -> tuple[date, list[str]]:
    """The n-th business day after ``start`` (start itself is day 0).

    Returns the date and the holidays skipped on the way.
    """
    d = start
    skipped: list[str] = []
    counted = 0
    step = 1 if n >= 0 else -1
    while counted < abs(n):
        d += timedelta(days=step)
        if d.weekday() >= 5:
            continue
        if d in holidays():
            skipped.append(f"{d.isoformat()} {holidays()[d]}")
            continue
        counted += 1
    return d, skipped


def business_days_between(start: date, end: date) -> int:
    """Business days after ``start`` up to and including ``end``."""
    if end <= start:
        return -business_days_between(end, start) if end < start else 0
    n = 0
    d = start
    while d < end:
        d += timedelta(days=1)
        if is_business_day(d):
            n += 1
    return n


def next_business_day(d: date) -> date:
    while not is_business_day(d):
        d += timedelta(days=1)
    return d


def deadline(
    start: date, amount: int, unit: str = "business_days", roll_forward: bool = False
) -> dict:
    """Compute a deadline and explain it.

    unit: business_days | calendar_days
    roll_forward: for calendar-day deadlines, move a weekend/holiday result to
    the next business day (only when a procedure says so; Reg E and Reg Z
    calendar-day limits do not roll).
    """
    if unit == "business_days":
        due, skipped = add_business_days(start, amount)
        explanation = (
            f"{amount} business days after {start:%A, %B %d, %Y} -> {due:%A, %B %d, %Y}"
            + (f"; skipped holidays: {', '.join(skipped)}" if skipped else "")
            + "; weekends excluded"
        )
    elif unit == "calendar_days":
        due = start + timedelta(days=amount)
        skipped = []
        explanation = f"{amount} calendar days after {start:%A, %B %d, %Y} -> {due:%A, %B %d, %Y}"
        if roll_forward and not is_business_day(due):
            rolled = next_business_day(due)
            explanation += f"; falls on a non-business day, rolled to {rolled:%A, %B %d, %Y}"
            due = rolled
    else:
        raise ValueError("unit must be business_days or calendar_days")
    return {
        "start": start.isoformat(),
        "amount": amount,
        "unit": unit,
        "due_date": due.isoformat(),
        "due_weekday": due.strftime("%A"),
        "holidays_skipped": skipped,
        "explanation": explanation,
    }


def elapsed(start: date, end: date) -> dict:
    return {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "calendar_days": (end - start).days,
        "business_days": business_days_between(start, end),
        "start_weekday": start.strftime("%A"),
        "end_weekday": end.strftime("%A"),
        "holidays_in_between": [
            f"{d.isoformat()} {n}" for d, n in sorted(holidays().items()) if start < d <= end
        ],
    }
