"""Month calendar (Monday–Sunday weeks) built from archived activities."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

METERS_PER_MILE = 1609.344


def _parse_local(raw: Any) -> datetime | None:
    if not isinstance(raw, str) or not raw:
        return None
    try:
        return datetime.fromisoformat(raw)
    except ValueError:
        return None


def activity_local_date(row: dict[str, Any]) -> date | None:
    """Calendar day of an activity in the timezone it was recorded."""
    local = _parse_local(row.get("start_date_local"))
    if local is None:
        local = _parse_local(row.get("start_date"))
    if local is None:
        return None
    return local.date()


def _miles(row: dict[str, Any]) -> float | None:
    miles = row.get("distance_mi")
    if isinstance(miles, (int, float)):
        return float(miles)
    meters = row.get("distance_m")
    if isinstance(meters, (int, float)):
        return float(meters) / METERS_PER_MILE
    return None


def _public_activity(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row.get("id"),
        "name": row.get("name"),
        "description": row.get("description"),
        "sport_type": row.get("sport_type") or row.get("type"),
        "start_date_local": row.get("start_date_local"),
        "distance_mi": _miles(row),
        "moving_time_s": row.get("moving_time_s"),
        "elapsed_time_s": row.get("elapsed_time_s"),
        "average_pace_min_per_mi": row.get("average_pace_min_per_mi"),
        "average_heartrate": row.get("average_heartrate"),
        "total_elevation_gain_ft": row.get("total_elevation_gain_ft"),
        "strava_activity_url": row.get("strava_activity_url"),
    }


def archive_span(rows: list[dict[str, Any]]) -> tuple[str | None, str | None]:
    """Earliest and latest local activity dates in the archive, as ISO dates."""
    dates = [day for row in rows if (day := activity_local_date(row)) is not None]
    if not dates:
        return None, None
    return min(dates).isoformat(), max(dates).isoformat()


def month_grid(year: int, month: int) -> tuple[date, date]:
    """First Monday and last Sunday of the grid that covers ``month``."""
    first = date(year, month, 1)
    start = first - timedelta(days=first.weekday())
    if month == 12:
        next_month = date(year + 1, 1, 1)
    else:
        next_month = date(year, month + 1, 1)
    last = next_month - timedelta(days=1)
    end = last + timedelta(days=(6 - last.weekday()))
    return start, end


def build_month(rows: list[dict[str, Any]], year: int, month: int) -> dict[str, Any]:
    """
    Weeks covering ``month``, Monday through Sunday.

    Days from the neighboring months are included so every week is complete.
    Activities on those days stay visible; ``in_month`` marks the rest.
    """
    if month < 1 or month > 12:
        raise ValueError(f"month must be 1-12, got {month}")
    start, end = month_grid(year, month)
    by_day: dict[date, list[dict[str, Any]]] = {}
    for row in rows:
        day = activity_local_date(row)
        if day is None or day < start or day > end:
            continue
        by_day.setdefault(day, []).append(_public_activity(row))

    for activities in by_day.values():
        activities.sort(key=lambda activity: activity.get("start_date_local") or "")

    weeks: list[dict[str, Any]] = []
    cursor = start
    while cursor <= end:
        days: list[dict[str, Any]] = []
        week_miles = 0.0
        for offset in range(7):
            day = cursor + timedelta(days=offset)
            activities = by_day.get(day, [])
            miles = 0.0
            moving = 0.0
            for activity in activities:
                distance = activity.get("distance_mi")
                if isinstance(distance, (int, float)):
                    miles += float(distance)
                moving_s = activity.get("moving_time_s")
                if isinstance(moving_s, (int, float)):
                    moving += float(moving_s)
            week_miles += miles
            days.append(
                {
                    "date": day.isoformat(),
                    "in_month": day.month == month and day.year == year,
                    "total_miles": miles,
                    "total_moving_time_s": moving,
                    "activities": activities,
                }
            )
        weeks.append(
            {
                "week_start": cursor.isoformat(),
                "total_miles": week_miles,
                "days": days,
            }
        )
        cursor += timedelta(days=7)

    return {"year": year, "month": month, "weeks": weeks}
