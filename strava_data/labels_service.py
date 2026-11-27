"""Local activity labels (race / workout) stored next to the archive."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

METERS_PER_MILE = 1609.344

_WORKOUT_RE = re.compile(
    r"\b(intervals?|tempo|fartlek|workout|repeats?|threshold|cruise|track)\b",
    re.IGNORECASE,
)
_RACE_WORD_RE = re.compile(
    r"\b(race|racing|5k|10k|15k|half(?:[\s-]?marathon)?|marathon|mile)\b",
    re.IGNORECASE,
)
_DISTANCE_PATTERNS: list[tuple[re.Pattern[str], float]] = [
    (re.compile(r"\bmarathon\b(?!\s*pace)", re.I), 42195.0),
    (re.compile(r"\bhalf(?:[\s-]?marathon)?\b", re.I), 21097.5),
    (re.compile(r"\b15k\b", re.I), 15000.0),
    (re.compile(r"\b10k\b", re.I), 10000.0),
    (re.compile(r"\b5k\b", re.I), 5000.0),
    (re.compile(r"\bmile\b", re.I), METERS_PER_MILE),
]


def looks_like_workout(name: str | None) -> bool:
    return bool(_WORKOUT_RE.search(name or ""))


def looks_like_race(name: str | None) -> bool:
    return bool(_RACE_WORD_RE.search(name or ""))


def infer_race_distance_m(name: str | None, activity_distance_m: float | None = None) -> float | None:
    text = name or ""
    for pattern, meters in _DISTANCE_PATTERNS:
        if pattern.search(text):
            return meters
    if isinstance(activity_distance_m, (int, float)) and activity_distance_m > 0:
        return float(activity_distance_m)
    return None


def is_run(row: dict[str, Any]) -> bool:
    sport = (row.get("sport_type") or row.get("type") or "").lower()
    return sport in {"run", "virtualrun", "trailrun"}


def _activity_distance_m(row: dict[str, Any]) -> float | None:
    meters = row.get("distance_m")
    if isinstance(meters, (int, float)) and meters > 0:
        return float(meters)
    miles = row.get("distance_mi")
    if isinstance(miles, (int, float)) and miles > 0:
        return float(miles) * METERS_PER_MILE
    return None


class LabelsService:
    """Persist race / workout labels keyed by activity id."""

    def __init__(self, path: str) -> None:
        self.path = path

    def _read(self) -> dict[str, Any]:
        if not os.path.isfile(self.path):
            return {}
        try:
            data = json.loads(Path(self.path).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        return data if isinstance(data, dict) else {}

    def _write(self, data: dict[str, Any]) -> None:
        path = Path(self.path)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
        os.replace(tmp, path)

    def get(self, activity_id: int) -> dict[str, Any] | None:
        raw = self._read().get(str(int(activity_id)))
        return raw if isinstance(raw, dict) else None

    def set_label(
        self,
        activity_id: int,
        *,
        kind: str | None = None,
        distance_m: float | None = None,
        workout: bool | None = None,
        confirmed: bool = True,
    ) -> dict[str, Any]:
        if kind is not None and kind not in {"race", "not_race"}:
            raise ValueError("kind must be 'race' or 'not_race'")
        if kind is None and workout is None:
            raise ValueError("Provide kind and/or workout")
        data = self._read()
        key = str(int(activity_id))
        payload = dict(data.get(key) or {})
        if kind is not None:
            payload["kind"] = kind
            payload["confirmed"] = bool(confirmed)
            if kind == "race":
                if distance_m is not None:
                    payload["distance_m"] = float(distance_m)
            else:
                payload.pop("distance_m", None)
        if workout is not None:
            payload["workout"] = bool(workout)
        data[key] = payload
        self._write(data)
        return payload

    def clear(self, activity_id: int) -> None:
        data = self._read()
        data.pop(str(int(activity_id)), None)
        self._write(data)

    def annotate(self, row: dict[str, Any]) -> dict[str, Any]:
        """Attach race/workout labels for API responses."""
        activity_id = row.get("id")
        name = row.get("name")
        stored = self.get(int(activity_id)) if activity_id is not None else None
        distance_m = _activity_distance_m(row)
        suggested = looks_like_race(name) if not (stored and stored.get("confirmed")) else False
        if stored and stored.get("kind") == "race":
            status = "race"
            race_distance_m = stored.get("distance_m") or infer_race_distance_m(name, distance_m)
        elif stored and stored.get("kind") == "not_race":
            status = "not_race"
            race_distance_m = None
            suggested = False
        elif suggested:
            status = "suggested_race"
            race_distance_m = infer_race_distance_m(name, distance_m)
        else:
            status = None
            race_distance_m = None

        if stored is not None and "workout" in stored:
            is_workout = bool(stored.get("workout"))
            workout_status = "workout" if is_workout else "not_workout"
        elif looks_like_workout(name):
            is_workout = True
            workout_status = "suggested_workout"
        else:
            is_workout = False
            workout_status = None

        return {
            "race_status": status,
            "race_distance_m": race_distance_m,
            "is_workout": is_workout,
            "workout_status": workout_status,
            "label": stored,
        }

    def confirmed_races(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        races: list[dict[str, Any]] = []
        for row in rows:
            if not is_run(row) or row.get("id") is None:
                continue
            stored = self.get(int(row["id"]))
            if not stored or stored.get("kind") != "race" or not stored.get("confirmed"):
                continue
            distance_m = stored.get("distance_m") or _activity_distance_m(row)
            moving = row.get("moving_time_s")
            if not isinstance(distance_m, (int, float)) or not isinstance(moving, (int, float)):
                continue
            if distance_m <= 0 or moving <= 0:
                continue
            races.append(
                {
                    "id": int(row["id"]),
                    "name": row.get("name"),
                    "distance_m": float(distance_m),
                    "moving_time_s": float(moving),
                    "elapsed_time_s": row.get("elapsed_time_s"),
                    "start_date_local": row.get("start_date_local"),
                    "start_date": row.get("start_date"),
                }
            )
        return races
