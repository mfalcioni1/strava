"""Bucket run time and distance into Easy / Golden / Above-threshold zones."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Callable

from strava_data.calendar_view import activity_local_date
from strava_data.labels_service import is_run
from strava_data.threshold import METERS_PER_MILE

ZONE_KEYS = ("easy", "golden", "above")


def _empty_bucket() -> dict[str, float]:
    return {"time_s": 0.0, "distance_mi": 0.0, "distance_km": 0.0}


def _empty_zones() -> dict[str, dict[str, float]]:
    return {key: _empty_bucket() for key in ZONE_KEYS}


def _add(target: dict[str, float], *, time_s: float, distance_mi: float) -> None:
    target["time_s"] += time_s
    target["distance_mi"] += distance_mi
    target["distance_km"] += distance_mi * METERS_PER_MILE / 1000.0


def _merge_zones(into: dict[str, dict[str, float]], part: dict[str, dict[str, float]]) -> None:
    for key in ZONE_KEYS:
        _add(
            into[key],
            time_s=part[key]["time_s"],
            distance_mi=part[key]["distance_mi"],
        )


def _round_zones(zones: dict[str, dict[str, float]]) -> dict[str, dict[str, float]]:
    return {
        key: {
            "time_s": round(bucket["time_s"], 1),
            "distance_mi": round(bucket["distance_mi"], 3),
            "distance_km": round(bucket["distance_km"], 3),
        }
        for key, bucket in zones.items()
    }


def classify_pace(
    pace_min_per_mi: float | None,
    *,
    lt1_pace_min_per_mi: float,
    lt2_pace_min_per_mi: float,
) -> str | None:
    """
    Map a pace to a zone. Faster paces are smaller numbers.

    Easy: slower than LT1 (pace > LT1).
    Golden: LT1 ≥ pace > LT2.
    Above: pace ≤ LT2.
    """
    if pace_min_per_mi is None or pace_min_per_mi <= 0:
        return None
    if pace_min_per_mi > lt1_pace_min_per_mi:
        return "easy"
    if pace_min_per_mi > lt2_pace_min_per_mi:
        return "golden"
    return "above"


def _segment_pace(distance_mi: float | None, moving_s: float | None) -> float | None:
    if not isinstance(distance_mi, (int, float)) or not isinstance(moving_s, (int, float)):
        return None
    if distance_mi <= 0 or moving_s <= 0:
        return None
    return (moving_s / 60.0) / distance_mi


def _bucket_segments(
    segments: list[tuple[float | None, float | None, float | None]],
    *,
    lt1: float,
    lt2: float,
) -> dict[str, dict[str, float]]:
    zones = _empty_zones()
    for pace, distance_mi, moving_s in segments:
        zone = classify_pace(pace, lt1_pace_min_per_mi=lt1, lt2_pace_min_per_mi=lt2)
        if zone is None or not isinstance(distance_mi, (int, float)) or not isinstance(moving_s, (int, float)):
            continue
        _add(zones[zone], time_s=float(moving_s), distance_mi=float(distance_mi))
    return zones


def summarize_activity(
    row: dict[str, Any],
    *,
    lt1_pace_min_per_mi: float,
    lt2_pace_min_per_mi: float,
    cache: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Zone totals for one run using laps → mile splits → average pace."""
    if not is_run(row):
        return None

    lt1 = float(lt1_pace_min_per_mi)
    lt2 = float(lt2_pace_min_per_mi)
    cached = cache or {}

    laps = cached.get("laps")
    if isinstance(laps, list) and laps:
        segments = [
            (
                lap.get("pace_min_per_mi")
                if isinstance(lap.get("pace_min_per_mi"), (int, float))
                else _segment_pace(lap.get("distance_mi"), lap.get("moving_time_s")),
                lap.get("distance_mi"),
                lap.get("moving_time_s"),
            )
            for lap in laps
            if isinstance(lap, dict)
        ]
        zones = _bucket_segments(segments, lt1=lt1, lt2=lt2)
        return {
            "activity_id": row.get("id"),
            "resolution": "laps",
            "zones": _round_zones(zones),
        }

    splits = cached.get("splits_standard")
    if isinstance(splits, list) and splits:
        segments = [
            (
                split.get("pace_min_per_mi")
                if isinstance(split.get("pace_min_per_mi"), (int, float))
                else _segment_pace(split.get("distance_mi"), split.get("moving_time_s")),
                split.get("distance_mi"),
                split.get("moving_time_s"),
            )
            for split in splits
            if isinstance(split, dict)
        ]
        zones = _bucket_segments(segments, lt1=lt1, lt2=lt2)
        return {
            "activity_id": row.get("id"),
            "resolution": "splits",
            "zones": _round_zones(zones),
        }

    distance_mi = row.get("distance_mi")
    if not isinstance(distance_mi, (int, float)):
        meters = row.get("distance_m")
        distance_mi = float(meters) / METERS_PER_MILE if isinstance(meters, (int, float)) else None
    moving_s = row.get("moving_time_s")
    pace = row.get("average_pace_min_per_mi")
    if not isinstance(pace, (int, float)):
        pace = _segment_pace(distance_mi, moving_s)
    zone = classify_pace(pace, lt1_pace_min_per_mi=lt1, lt2_pace_min_per_mi=lt2)
    zones = _empty_zones()
    if zone is not None and isinstance(distance_mi, (int, float)) and isinstance(moving_s, (int, float)):
        _add(zones[zone], time_s=float(moving_s), distance_mi=float(distance_mi))
    return {
        "activity_id": row.get("id"),
        "resolution": "average",
        "zones": _round_zones(zones),
    }


def summarize_rows(
    rows: list[dict[str, Any]],
    *,
    thresholds: dict[str, Any],
    cache_lookup: Callable[[int], dict[str, Any] | None] | None = None,
    start: date | None = None,
    end: date | None = None,
) -> dict[str, Any]:
    """Aggregate zone totals across activities, optionally filtered by local date."""
    lt1 = float(thresholds["lt1_pace_min_per_mi"])
    lt2 = float(thresholds["lt2_pace_min_per_mi"])
    totals = _empty_zones()
    resolution_counts = {"laps": 0, "splits": 0, "average": 0}
    activities: list[dict[str, Any]] = []

    for row in rows:
        day = activity_local_date(row)
        if day is None:
            continue
        if start is not None and day < start:
            continue
        if end is not None and day > end:
            continue
        activity_id = row.get("id")
        cache = None
        if cache_lookup is not None and activity_id is not None:
            cache = cache_lookup(int(activity_id))
        summary = summarize_activity(
            row,
            lt1_pace_min_per_mi=lt1,
            lt2_pace_min_per_mi=lt2,
            cache=cache,
        )
        if summary is None:
            continue
        _merge_zones(totals, summary["zones"])
        resolution_counts[summary["resolution"]] += 1
        activities.append(summary)

    return {
        "zones": _round_zones(totals),
        "resolution_counts": resolution_counts,
        "activity_count": len(activities),
        "activities": activities,
    }


def week_zone_totals(
    rows: list[dict[str, Any]],
    *,
    week_start: date,
    thresholds: dict[str, Any] | None,
    cache_lookup: Callable[[int], dict[str, Any] | None] | None = None,
) -> dict[str, Any]:
    """Zone totals for one Monday-start week."""
    empty = {
        "easy": _empty_bucket(),
        "golden": _empty_bucket(),
        "above": _empty_bucket(),
        "resolution_counts": {"laps": 0, "splits": 0, "average": 0},
    }
    if thresholds is None:
        return empty
    summary = summarize_rows(
        rows,
        thresholds=thresholds,
        cache_lookup=cache_lookup,
        start=week_start,
        end=week_start + timedelta(days=6),
    )
    return {
        **summary["zones"],
        "resolution_counts": summary["resolution_counts"],
    }


def summarize_by_week(
    rows: list[dict[str, Any]],
    *,
    thresholds: dict[str, Any],
    start: date,
    end: date,
    cache_lookup: Callable[[int], dict[str, Any] | None] | None = None,
) -> list[dict[str, Any]]:
    """Monday-aligned week breakdown inside a date range."""
    cursor = start - timedelta(days=start.weekday())
    weeks: list[dict[str, Any]] = []
    while cursor <= end:
        week_end = cursor + timedelta(days=6)
        range_start = max(cursor, start)
        range_end = min(week_end, end)
        summary = summarize_rows(
            rows,
            thresholds=thresholds,
            cache_lookup=cache_lookup,
            start=range_start,
            end=range_end,
        )
        weeks.append(
            {
                "week_start": cursor.isoformat(),
                "week_end": week_end.isoformat(),
                "from": range_start.isoformat(),
                "to": range_end.isoformat(),
                "zones": summary["zones"],
                "resolution_counts": summary["resolution_counts"],
                "activity_count": summary["activity_count"],
            }
        )
        cursor += timedelta(days=7)
    return weeks
