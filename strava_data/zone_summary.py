"""Bucket run time and distance into Easy / Golden / Above-threshold zones."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Callable

from strava_data.calendar_view import activity_local_date
from strava_data.labels_service import is_run
from strava_data.threshold import CAPTURE_SEC_PER_MI, METERS_PER_MILE, threshold_on

ZONE_KEYS = {
    "physiological": ("easy", "golden", "above"),
    "bakken": ("easy", "middle", "golden", "above"),
}
MODEL_NAMES = ("physiological", "bakken")


def _empty_bucket() -> dict[str, float]:
    return {"time_s": 0.0, "distance_mi": 0.0, "distance_km": 0.0}


def _empty_zones(model: str = "physiological") -> dict[str, dict[str, float]]:
    return {key: _empty_bucket() for key in ZONE_KEYS[model]}


def _add(target: dict[str, float], *, time_s: float, distance_mi: float) -> None:
    target["time_s"] += time_s
    target["distance_mi"] += distance_mi
    target["distance_km"] += distance_mi * METERS_PER_MILE / 1000.0


def _merge_zones(into: dict[str, dict[str, float]], part: dict[str, dict[str, float]]) -> None:
    for key, bucket in part.items():
        into.setdefault(key, _empty_bucket())
        _add(into[key], time_s=bucket["time_s"], distance_mi=bucket["distance_mi"])


def _round_zones(zones: dict[str, dict[str, float]]) -> dict[str, dict[str, float]]:
    return {
        key: {
            "time_s": round(bucket["time_s"], 1),
            "distance_mi": round(bucket["distance_mi"], 3),
            "distance_km": round(bucket["distance_km"], 3),
        }
        for key, bucket in zones.items()
    }


def _capture_min() -> float:
    return CAPTURE_SEC_PER_MI / 60.0


def split_pace(pace_min_per_mi: float | None, bounds: list[dict[str, Any]]) -> dict[str, float]:
    """
    Share a pace across the zones on either side of a boundary.

    Bounds are fast to slow. Within 10 sec/mi of a boundary the lap is split
    linearly: all of the faster zone at the fast edge, all of the slower zone
    at the slow edge. A pace clear of every shoulder stays in one zone.
    """
    if pace_min_per_mi is None or pace_min_per_mi <= 0 or not bounds:
        return {}
    pace = float(pace_min_per_mi)
    capture = _capture_min()
    ordered = sorted(bounds, key=lambda item: float(item["pace_min_per_mi"]))
    for bound in ordered:
        line = float(bound["pace_min_per_mi"])
        if abs(pace - line) <= capture:
            span = capture * 2.0
            toward_slower = (pace - (line - capture)) / span
            return {
                str(bound["faster"]): 1.0 - toward_slower,
                str(bound["slower"]): toward_slower,
            }
    if pace <= float(ordered[0]["pace_min_per_mi"]):
        return {str(ordered[0]["faster"]): 1.0}
    for index, bound in enumerate(ordered):
        next_line = float(ordered[index + 1]["pace_min_per_mi"]) if index + 1 < len(ordered) else None
        if next_line is None or pace <= next_line:
            return {str(bound["slower"]): 1.0}
    return {str(ordered[-1]["slower"]): 1.0}


def classify_pace(
    pace_min_per_mi: float | None,
    *,
    lt1_pace_min_per_mi: float,
    lt2_pace_min_per_mi: float,
) -> str | None:
    """Majority physiological zone for one pace. Ties on a boundary go to Golden."""
    fractions = split_pace(
        pace_min_per_mi,
        [
            {"pace_min_per_mi": lt2_pace_min_per_mi, "faster": "above", "slower": "golden"},
            {"pace_min_per_mi": lt1_pace_min_per_mi, "faster": "golden", "slower": "easy"},
        ],
    )
    if not fractions:
        return None
    return max(fractions, key=lambda key: (fractions[key], key == "golden"))


def _segment_pace(distance_mi: float | None, moving_s: float | None) -> float | None:
    if not isinstance(distance_mi, (int, float)) or not isinstance(moving_s, (int, float)):
        return None
    if distance_mi <= 0 or moving_s <= 0:
        return None
    return (moving_s / 60.0) / distance_mi


def _segment_rows(
    raw: list[Any],
) -> list[tuple[float | None, float | None, float | None]]:
    segments: list[tuple[float | None, float | None, float | None]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        pace = item.get("pace_min_per_mi")
        distance = item.get("distance_mi")
        moving = item.get("moving_time_s")
        if not isinstance(pace, (int, float)):
            pace = _segment_pace(distance, moving)
        segments.append((pace, distance, moving))
    return segments


def _median(values: list[float]) -> float:
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2.0


def _working_segments(
    segments: list[tuple[float | None, float | None, float | None]],
) -> list[tuple[float | None, float | None, float | None]]:
    """Drop a warmup and cooldown when both are clearly slower than the work."""
    if len(segments) < 4:
        return segments
    middle = segments[1:-1]
    middle_paces = [pace for pace, _distance, _moving in middle if isinstance(pace, (int, float)) and pace > 0]
    first = segments[0][0]
    last = segments[-1][0]
    if not middle_paces or not isinstance(first, (int, float)) or not isinstance(last, (int, float)):
        return segments
    typical = _median(middle_paces)
    margin = 15.0 / 60.0
    if first > typical + margin and last > typical + margin:
        return middle
    return segments


def _apply_fractions(
    zones: dict[str, dict[str, float]],
    fractions: dict[str, float],
    *,
    distance_mi: float,
    moving_s: float,
) -> None:
    for key, share in fractions.items():
        if share <= 0:
            continue
        zones.setdefault(key, _empty_bucket())
        _add(zones[key], time_s=moving_s * share, distance_mi=distance_mi * share)


def _bucket_segments(
    segments: list[tuple[float | None, float | None, float | None]],
    bounds: list[dict[str, Any]],
    model: str,
) -> dict[str, dict[str, float]]:
    zones = _empty_zones(model)
    for pace, distance_mi, moving_s in segments:
        if not isinstance(distance_mi, (int, float)) or not isinstance(moving_s, (int, float)):
            continue
        fractions = split_pace(pace, bounds)
        if not fractions:
            continue
        _apply_fractions(zones, fractions, distance_mi=float(distance_mi), moving_s=float(moving_s))
    return zones


def _majority_zone(zones: dict[str, dict[str, float]], model: str) -> str | None:
    keys = ZONE_KEYS[model]
    ranked = [key for key in keys if zones.get(key, _empty_bucket())["distance_mi"] > 0]
    if not ranked:
        return None
    top = max(zones[key]["distance_mi"] for key in ranked)
    tied = [key for key in ranked if abs(zones[key]["distance_mi"] - top) < 1e-6]
    if "golden" in tied:
        return "golden"
    return tied[0]


def _legacy_thresholds(lt1: float, lt2: float) -> dict[str, Any]:
    return {
        "models": {
            "physiological": {
                "bounds": [
                    {"pace_min_per_mi": lt2, "faster": "above", "slower": "golden"},
                    {"pace_min_per_mi": lt1, "faster": "golden", "slower": "easy"},
                ],
            },
            "bakken": {
                "bounds": [
                    {"pace_min_per_mi": lt2, "faster": "above", "slower": "golden"},
                    {"pace_min_per_mi": lt2 * 1.09, "faster": "golden", "slower": "middle"},
                    {"pace_min_per_mi": lt1, "faster": "middle", "slower": "easy"},
                ],
            },
        }
    }


def _representative_pace(
    segments: list[tuple[float | None, float | None, float | None]],
    *,
    is_workout: bool,
    fallback: float | None,
) -> float | None:
    chosen = _working_segments(segments) if is_workout else segments
    paces = [pace for pace, _distance, _moving in chosen if isinstance(pace, (int, float)) and pace > 0]
    if paces:
        return _median(paces)
    return fallback


def summarize_activity(
    row: dict[str, Any],
    *,
    lt1_pace_min_per_mi: float | None = None,
    lt2_pace_min_per_mi: float | None = None,
    thresholds: dict[str, Any] | None = None,
    cache: dict[str, Any] | None = None,
    is_workout: bool = False,
) -> dict[str, Any] | None:
    """Zone totals for one run using laps → mile splits → average pace."""
    if not is_run(row):
        return None
    if thresholds is None:
        if lt1_pace_min_per_mi is None or lt2_pace_min_per_mi is None:
            return None
        thresholds = _legacy_thresholds(float(lt1_pace_min_per_mi), float(lt2_pace_min_per_mi))

    cached = cache or {}
    resolution = "average"
    segments: list[tuple[float | None, float | None, float | None]] = []
    laps = cached.get("laps")
    splits = cached.get("splits_standard")
    if isinstance(laps, list) and laps:
        segments = _segment_rows(laps)
        resolution = "laps"
    elif isinstance(splits, list) and splits:
        segments = _segment_rows(splits)
        resolution = "splits"
    else:
        distance_mi = row.get("distance_mi")
        if not isinstance(distance_mi, (int, float)):
            meters = row.get("distance_m")
            distance_mi = float(meters) / METERS_PER_MILE if isinstance(meters, (int, float)) else None
        moving_s = row.get("moving_time_s")
        pace = row.get("average_pace_min_per_mi")
        if not isinstance(pace, (int, float)):
            pace = _segment_pace(distance_mi, moving_s)
        segments = [(pace, distance_mi, moving_s)]

    models: dict[str, dict[str, Any]] = {}
    for name in MODEL_NAMES:
        bounds = (thresholds.get("models") or {}).get(name, {}).get("bounds") or []
        zones = _bucket_segments(segments, bounds, name)
        label = _majority_zone(_bucket_segments(_working_segments(segments), bounds, name), name) if is_workout else None
        models[name] = {"zones": _round_zones(zones), "label": label}

    fallback = row.get("average_pace_min_per_mi")
    if not isinstance(fallback, (int, float)):
        fallback = segments[0][0] if segments else None
    pace = _representative_pace(segments, is_workout=is_workout, fallback=fallback if isinstance(fallback, (int, float)) else None)
    return {
        "activity_id": row.get("id"),
        "resolution": resolution,
        "zones": models["physiological"]["zones"],
        "models": models,
        "pace_min_per_mi": round(pace, 4) if isinstance(pace, (int, float)) else None,
        "label": models["physiological"]["label"],
    }


def _snapshot_for(thresholds: dict[str, Any], day: date) -> dict[str, Any] | None:
    if thresholds.get("segments"):
        return threshold_on(thresholds, day)
    return thresholds


def summarize_rows(
    rows: list[dict[str, Any]],
    *,
    thresholds: dict[str, Any],
    cache_lookup: Callable[[int], dict[str, Any] | None] | None = None,
    start: date | None = None,
    end: date | None = None,
    workout_ids: set[int] | None = None,
) -> dict[str, Any]:
    """Aggregate zone totals across activities, using the fitness active on each day."""
    totals = {name: _empty_zones(name) for name in MODEL_NAMES}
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
        snapshot = _snapshot_for(thresholds, day)
        if snapshot is None:
            continue
        activity_id = row.get("id")
        cache = None
        if cache_lookup is not None and activity_id is not None:
            cache = cache_lookup(int(activity_id))
        summary = summarize_activity(
            row,
            thresholds=snapshot,
            cache=cache,
            is_workout=activity_id is not None and workout_ids is not None and int(activity_id) in workout_ids,
        )
        if summary is None:
            continue
        for name in MODEL_NAMES:
            _merge_zones(totals[name], summary["models"][name]["zones"])
        resolution_counts[summary["resolution"]] += 1
        activities.append(summary)

    models = {name: _round_zones(totals[name]) for name in MODEL_NAMES}
    return {
        "zones": models["physiological"],
        "models": models,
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
    empty_models = {name: _round_zones(_empty_zones(name)) for name in MODEL_NAMES}
    empty = {
        **empty_models["physiological"],
        "models": empty_models,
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
    week_end = week_start + timedelta(days=6)
    return {
        **summary["zones"],
        "models": summary["models"],
        "resolution_counts": summary["resolution_counts"],
        "thresholds": _snapshot_for(thresholds, week_end),
    }


def summarize_by_week(
    rows: list[dict[str, Any]],
    *,
    thresholds: dict[str, Any],
    start: date,
    end: date,
    cache_lookup: Callable[[int], dict[str, Any] | None] | None = None,
    workout_ids: set[int] | None = None,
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
            workout_ids=workout_ids,
        )
        weeks.append(
            {
                "week_start": cursor.isoformat(),
                "week_end": week_end.isoformat(),
                "from": range_start.isoformat(),
                "to": range_end.isoformat(),
                "zones": summary["zones"],
                "models": summary["models"],
                "resolution_counts": summary["resolution_counts"],
                "activity_count": summary["activity_count"],
                "thresholds": _snapshot_for(thresholds, range_end),
            }
        )
        cursor += timedelta(days=7)
    return weeks
