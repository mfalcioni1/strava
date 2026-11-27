"""Training-period threshold and zone summaries, plus fetch candidates."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Callable

from strava_data.calendar_view import activity_local_date, archive_span
from strava_data.labels_service import LabelsService, is_run, looks_like_workout
from strava_data.threshold import estimate_threshold, threshold_on
from strava_data.zone_summary import summarize_activity, summarize_by_week, summarize_rows


def _majority_from_zones(zones: dict[str, Any] | None) -> str | None:
    if not zones:
        return None
    best: str | None = None
    best_mi = 0.0
    for key, bucket in zones.items():
        miles = float((bucket or {}).get("distance_mi") or 0)
        if miles > best_mi + 1e-9 or (abs(miles - best_mi) <= 1e-9 and key == "golden" and miles > 0):
            best = key
            best_mi = miles
    return best


def _parse_iso_date(raw: str) -> date:
    return date.fromisoformat(raw)


def default_period(earliest: str | None, latest: str | None, *, weeks: int = 8) -> tuple[date, date]:
    """Default training window ending at the latest archive day (or today)."""
    end = _parse_iso_date(latest) if latest else date.today()
    start = end - timedelta(days=weeks * 7 - 1)
    if earliest:
        start = max(start, _parse_iso_date(earliest))
    return start, end


def _session_entry(
    row: dict[str, Any],
    *,
    day: date,
    labels: LabelsService,
    cache_status: Callable[[int], dict[str, bool]] | None = None,
    thresholds: dict[str, Any] | None = None,
    cache: dict[str, Any] | None = None,
) -> dict[str, Any]:
    info = labels.annotate(row)
    activity_id = int(row["id"])
    status = cache_status(activity_id) if cache_status else {"has_splits": False, "has_laps": False}
    entry: dict[str, Any] = {
        "id": activity_id,
        "name": row.get("name"),
        "date": day.isoformat(),
        "sport_type": row.get("sport_type") or row.get("type"),
        "distance_mi": row.get("distance_mi"),
        "moving_time_s": row.get("moving_time_s"),
        "average_pace_min_per_mi": row.get("average_pace_min_per_mi"),
        "description": row.get("description"),
        "race_status": info.get("race_status"),
        "race_distance_m": info.get("race_distance_m"),
        "is_workout": info.get("is_workout"),
        "workout_status": info.get("workout_status"),
        "has_splits": status.get("has_splits", False),
        "has_laps": status.get("has_laps", False),
        "strava_activity_url": row.get("strava_activity_url"),
    }
    snapshot = threshold_on(thresholds, day) if thresholds is not None else None
    if snapshot is not None:
        summary = summarize_activity(
            row,
            thresholds=snapshot,
            cache=cache,
            is_workout=bool(info.get("is_workout")),
        )
        if summary is not None:
            entry["zones"] = summary["zones"]
            entry["models"] = summary["models"]
            entry["resolution"] = summary["resolution"]
            entry["pace_min_per_mi"] = summary.get("pace_min_per_mi")
            entry["zone_label"] = summary.get("label")
    return entry


def build_training_summary(
    rows: list[dict[str, Any]],
    labels: LabelsService,
    *,
    start: date,
    end: date,
    cache_lookup: Callable[[int], dict[str, Any] | None] | None = None,
    cache_status: Callable[[int], dict[str, bool]] | None = None,
) -> dict[str, Any]:
    races = labels.confirmed_races(rows)
    thresholds = estimate_threshold(races, as_of=end)
    thresholds_start = threshold_on(thresholds, start) if thresholds is not None else None
    workout_ids = {
        int(row["id"])
        for row in rows
        if row.get("id") is not None
        and (day := activity_local_date(row)) is not None
        and start <= day <= end
        and is_run(row)
        and labels.annotate(row).get("is_workout")
    }
    zone_summary = None
    weeks: list[dict[str, Any]] = []
    if thresholds is not None:
        zone_summary = summarize_rows(
            rows,
            thresholds=thresholds,
            cache_lookup=cache_lookup,
            start=start,
            end=end,
            workout_ids=workout_ids,
        )
        weeks = summarize_by_week(
            rows,
            thresholds=thresholds,
            start=start,
            end=end,
            cache_lookup=cache_lookup,
            workout_ids=workout_ids,
        )

    race_entries: list[dict[str, Any]] = []
    candidates: list[dict[str, Any]] = []
    sessions_by_week: dict[str, list[dict[str, Any]]] = {week["week_start"]: [] for week in weeks}
    for row in rows:
        day = activity_local_date(row)
        if day is None or day < start or day > end or not is_run(row):
            continue
        entry = _session_entry(
            row,
            day=day,
            labels=labels,
            cache_status=cache_status,
            thresholds=thresholds,
            cache=cache_lookup(int(row["id"])) if cache_lookup is not None else None,
        )
        week_key = (day - timedelta(days=day.weekday())).isoformat()
        if week_key in sessions_by_week:
            sessions_by_week[week_key].append(entry)
        if entry.get("race_status") in {"race", "suggested_race"}:
            race_entries.append(entry)
        needs_detail = not entry.get("has_splits") or (
            (entry.get("is_workout") or entry.get("race_status") in {"race", "suggested_race"})
            and not entry.get("has_laps")
        )
        if needs_detail and (
            entry.get("is_workout")
            or entry.get("race_status") in {"race", "suggested_race"}
            or looks_like_workout(row.get("name"))
        ):
            candidates.append(entry)

    for week in weeks:
        sessions = sessions_by_week.get(week["week_start"], [])
        sessions.sort(key=lambda item: (item.get("date") or "", item.get("name") or ""))
        week["sessions"] = sessions

    golden_mi = 0.0
    total_mi = 0.0
    if zone_summary:
        for key, bucket in zone_summary["zones"].items():
            total_mi += bucket["distance_mi"]
            if key == "golden":
                golden_mi = bucket["distance_mi"]

    efforts = [
        {
            "id": entry["id"],
            "name": entry.get("name"),
            "date": entry.get("date"),
            "pace_min_per_mi": entry.get("pace_min_per_mi"),
            "is_workout": entry.get("is_workout"),
            "models": {
                name: (entry.get("models") or {}).get(name, {}).get("label")
                or _majority_from_zones((entry.get("models") or {}).get(name, {}).get("zones"))
                for name in ("physiological", "bakken")
            },
        }
        for entry in (
            session
            for week in weeks
            for session in week.get("sessions", [])
        )
        if entry.get("pace_min_per_mi")
    ]

    earliest, latest = archive_span(rows)
    return {
        "from": start.isoformat(),
        "to": end.isoformat(),
        "earliest_date": earliest,
        "latest_date": latest,
        "thresholds": thresholds,
        "thresholds_start": thresholds_start,
        "zones": zone_summary["zones"] if zone_summary else None,
        "models": zone_summary["models"] if zone_summary else None,
        "efforts": efforts,
        "resolution_counts": zone_summary["resolution_counts"] if zone_summary else None,
        "activity_count": zone_summary["activity_count"] if zone_summary else 0,
        "golden_share": round(golden_mi / total_mi, 3) if total_mi > 0 else None,
        "weeks": weeks,
        "races": race_entries,
        "fetch_candidates": candidates,
        "request_cost_hint": "About 1 Strava request per activity for mile splits, plus 1 for laps when requested.",
    }


def fetch_activity_details(
    activity_ids: list[int],
    *,
    splits_get: Callable[[int], Any],
    splits_get_laps: Callable[[int], Any],
    include_laps: bool = True,
) -> dict[str, Any]:
    """
    Fetch splits (and optionally laps) serially. Stops on quota / auth errors.

    ``splits_get`` / ``splits_get_laps`` should raise the same exceptions as SplitsService.
    """
    from strava_data.activity_data_service import ApiQuotaExceeded
    from strava_data.splits_service import SplitsUnavailable

    fetched: list[dict[str, Any]] = []
    remaining = [int(activity_id) for activity_id in activity_ids]
    stopped_reason = None

    while remaining:
        activity_id = remaining[0]
        try:
            splits_get(activity_id)
            item: dict[str, Any] = {"id": activity_id, "splits": True, "laps": False}
            if include_laps:
                splits_get_laps(activity_id)
                item["laps"] = True
            fetched.append(item)
            remaining.pop(0)
        except SplitsUnavailable as exc:
            stopped_reason = str(exc)
            break
        except ApiQuotaExceeded as exc:
            stopped_reason = str(exc)
            break
        except Exception as exc:
            stopped_reason = str(exc).strip() or type(exc).__name__
            break

    return {
        "fetched": fetched,
        "remaining": remaining,
        "stopped_reason": stopped_reason,
        "completed": not remaining and stopped_reason is None,
    }
