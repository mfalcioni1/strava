"""Fetch Strava mile/kilometer splits and cache them next to the activity archive."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from strava_data.activity_data_service import (
    ActivityDataService,
    _quantity_num,
    _timedelta_seconds,
)
from strava_data.auth_service import StravaAuthService

_FEET_PER_METER = 3.28084


class SplitsUnavailable(Exception):
    """Raised when splits cannot be loaded (not connected, or Strava rejected the call)."""


def normalize_split(split: Any) -> dict[str, Any]:
    """One Strava split, in miles and kilometers, with pace from moving time."""
    distance_m = _quantity_num(getattr(split, "distance", None))
    moving_s = _timedelta_seconds(getattr(split, "moving_time", None))
    elapsed_s = _timedelta_seconds(getattr(split, "elapsed_time", None))
    elev_m = _quantity_num(getattr(split, "elevation_difference", None))
    distance_mi = (
        distance_m / ActivityDataService.METERS_PER_MILE if distance_m is not None else None
    )
    distance_km = distance_m / 1000.0 if distance_m is not None else None
    pace_mi = (moving_s / 60.0) / distance_mi if moving_s and distance_mi else None
    pace_km = (moving_s / 60.0) / distance_km if moving_s and distance_km else None
    heartrate = getattr(split, "average_heartrate", None)
    number = getattr(split, "split", None)
    return {
        "split": int(number) if number is not None else None,
        "distance_mi": distance_mi,
        "distance_km": distance_km,
        "moving_time_s": moving_s,
        "elapsed_time_s": elapsed_s,
        "elevation_difference_m": elev_m,
        "elevation_difference_ft": elev_m * _FEET_PER_METER if elev_m is not None else None,
        "average_heartrate": float(heartrate) if heartrate is not None else None,
        "pace_min_per_mi": pace_mi,
        "pace_min_per_km": pace_km,
    }


def normalize_lap(lap: Any) -> dict[str, Any]:
    """One Strava lap (the watch split, not an automatic mile split)."""
    distance_m = _quantity_num(getattr(lap, "distance", None))
    moving_s = _timedelta_seconds(getattr(lap, "moving_time", None))
    elapsed_s = _timedelta_seconds(getattr(lap, "elapsed_time", None))
    gain_m = _quantity_num(getattr(lap, "total_elevation_gain", None))
    distance_mi = (
        distance_m / ActivityDataService.METERS_PER_MILE if distance_m is not None else None
    )
    distance_km = distance_m / 1000.0 if distance_m is not None else None
    pace_mi = (moving_s / 60.0) / distance_mi if moving_s and distance_mi else None
    pace_km = (moving_s / 60.0) / distance_km if moving_s and distance_km else None
    heartrate = getattr(lap, "average_heartrate", None)
    max_heartrate = getattr(lap, "max_heartrate", None)
    cadence = getattr(lap, "average_cadence", None)
    number = getattr(lap, "lap_index", None)
    return {
        "lap_index": int(number) if number is not None else None,
        "name": getattr(lap, "name", None),
        "distance_mi": distance_mi,
        "distance_km": distance_km,
        "moving_time_s": moving_s,
        "elapsed_time_s": elapsed_s,
        "total_elevation_gain_m": gain_m,
        "total_elevation_gain_ft": gain_m * _FEET_PER_METER if gain_m is not None else None,
        "average_heartrate": float(heartrate) if heartrate is not None else None,
        "max_heartrate": float(max_heartrate) if max_heartrate is not None else None,
        "average_cadence": float(cadence) if cadence is not None else None,
        "pace_min_per_mi": pace_mi,
        "pace_min_per_km": pace_km,
    }


def splits_from_activity(activity: Any) -> dict[str, Any]:
    standard = getattr(activity, "splits_standard", None) or []
    metric = getattr(activity, "splits_metric", None) or []
    return {
        "activity_id": int(activity.id),
        "splits_standard": [normalize_split(split) for split in standard],
        "splits_metric": [normalize_split(split) for split in metric],
    }


class SplitsService:
    """Returns cached splits, fetching from Strava the first time a day is opened."""

    def __init__(
        self,
        cache_dir: str,
        *,
        env_path: str | None = None,
        service_factory: Any = None,
    ) -> None:
        self.cache_dir = cache_dir
        self.env_path = env_path
        self._service_factory = service_factory or (
            lambda: ActivityDataService(StravaAuthService(env_path))
        )

    def _path(self, activity_id: int) -> Path:
        return Path(self.cache_dir) / f"{int(activity_id)}.json"

    def invalidate(self, activity_id: int) -> None:
        path = self._path(activity_id)
        if path.is_file():
            path.unlink()

    def peek(self, activity_id: int) -> dict[str, Any] | None:
        """Return the on-disk cache for an activity without calling Strava."""
        return self._read(activity_id)

    def cache_status(self, activity_id: int) -> dict[str, bool]:
        cached = self._read(activity_id) or {}
        return {
            "has_splits": "splits_standard" in cached,
            "has_laps": "laps" in cached,
        }

    def get(self, activity_id: int) -> dict[str, Any]:
        cached = self._read(activity_id)
        if cached is not None and "splits_standard" in cached:
            return cached
        if not StravaAuthService(self.env_path).has_refresh_token():
            raise SplitsUnavailable("Connect Strava to load splits.")
        detail = self._service_factory().get_detailed_activity(int(activity_id))
        payload = splits_from_activity(detail)
        payload["fetched_at"] = datetime.now(timezone.utc).isoformat()
        return self._store(activity_id, payload)

    def get_laps(self, activity_id: int) -> dict[str, Any]:
        """
        Return cached watch laps, fetching them from Strava on a miss.

        Laps are not collected during the history sync. Each activity is its own
        request, so a full backfill would spend the daily quota one activity at a time.
        """
        cached = self._read(activity_id)
        if cached is not None and "laps" in cached:
            return cached
        if not StravaAuthService(self.env_path).has_refresh_token():
            raise SplitsUnavailable("Connect Strava to load laps.")
        laps = self._service_factory().get_activity_laps(int(activity_id))
        payload = {
            "activity_id": int(activity_id),
            "laps": [normalize_lap(lap) for lap in laps],
            "laps_fetched_at": datetime.now(timezone.utc).isoformat(),
        }
        return self._store(activity_id, payload)

    def _store(self, activity_id: int, updates: dict[str, Any]) -> dict[str, Any]:
        current = self._read(activity_id) or {}
        current.update(updates)
        current["activity_id"] = int(activity_id)
        self._write(activity_id, current)
        return current

    def _read(self, activity_id: int) -> dict[str, Any] | None:
        path = self._path(activity_id)
        if not path.is_file():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        if not isinstance(data, dict):
            return None
        return data

    def _write(self, activity_id: int, payload: dict[str, Any]) -> None:
        path = self._path(activity_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload), encoding="utf-8")
        os.replace(tmp, path)
