"""Threshold estimates from race performances (Daniels VDOT), dated by season."""

from __future__ import annotations

import math
from datetime import date, datetime, timezone
from typing import Any

METERS_PER_MILE = 1609.344
METERS_PER_KM = 1000.0

# Physiological zones: top of Daniels easy, and Daniels' one-hour pace.
LT1_FRACTION = 0.74
LT2_FRACTION = 0.88
# Pace stand-in for Bakken's easy ceiling (under ~70% of max heart rate).
BAKKEN_EASY_FRACTION = 0.63
# Long-rep edge of Bakken's Golden Zone: 9% slower than LT2 pace.
BAKKEN_GOLDEN_SLOW = 1.09
CAPTURE_SEC_PER_MI = 10

# A race inside eight weeks can nudge fitness. A slower season shows up after 90 days.
CLOSE_DAYS = 56
CLOSE_VDOT = 1.5
SEASON_GAP_DAYS = 90
DECAY_PER_DAY = 1.0 / 42.0  # about 1 VDOT every six weeks
DECAY_FLOOR = 3.0
FULL_DURATION_MIN = 15.0
FULL_DURATION_MAX = 75.0


def _parse_date(raw: Any) -> date | None:
    if isinstance(raw, date) and not isinstance(raw, datetime):
        return raw
    if not isinstance(raw, str) or not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.date()


def oxygen_cost(velocity_m_per_min: float) -> float:
    """Daniels–Gilbert oxygen cost of running at ``velocity_m_per_min`` (mL/kg/min)."""
    v = float(velocity_m_per_min)
    return -4.60 + 0.182258 * v + 0.000104 * v * v


def percent_vo2max(duration_min: float) -> float:
    """Fraction of VO2max sustainable for ``duration_min`` minutes."""
    t = float(duration_min)
    return 0.8 + 0.1894393 * math.exp(-0.012778 * t) + 0.2989558 * math.exp(-0.1932605 * t)


def vdot_from_race(distance_m: float, time_s: float) -> float:
    """Effective VDOT implied by a race distance and finishing time."""
    if distance_m <= 0 or time_s <= 0:
        raise ValueError("distance and time must be positive")
    duration_min = time_s / 60.0
    velocity = (distance_m / time_s) * 60.0  # m/min
    return oxygen_cost(velocity) / percent_vo2max(duration_min)


def velocity_at_vdot_fraction(vdot: float, fraction: float) -> float:
    """
    Running speed (m/min) at ``fraction`` of VDOT.

    Solves oxygen_cost(v) = vdot * fraction for velocity with the quadratic formula.
    """
    target = float(vdot) * float(fraction)
    a = 0.000104
    b = 0.182258
    c = -4.60 - target
    disc = b * b - 4 * a * c
    if disc < 0:
        raise ValueError("no real velocity for that VDOT fraction")
    return (-b + math.sqrt(disc)) / (2 * a)


def pace_min_per_mile(velocity_m_per_min: float) -> float:
    return METERS_PER_MILE / float(velocity_m_per_min)


def pace_min_per_km(velocity_m_per_min: float) -> float:
    return METERS_PER_KM / float(velocity_m_per_min)


def velocity_from_pace_min_per_mile(pace: float) -> float:
    return METERS_PER_MILE / float(pace)


def recency_weight(race_day: date | None, *, as_of: date | None = None) -> float:
    """
    Full weight for 90 days, then a linear fade to 0 once decay has reached its floor.

    Undated races count half. A year-old race contributes nothing.
    """
    if race_day is None:
        return 0.5
    today = as_of or date.today()
    age_days = max(0, (today - race_day).days)
    if age_days <= SEASON_GAP_DAYS:
        return 1.0
    span = DECAY_FLOOR / DECAY_PER_DAY
    if age_days >= SEASON_GAP_DAYS + span:
        return 0.0
    return 1.0 - (age_days - SEASON_GAP_DAYS) / span


def _race_day(race: dict[str, Any]) -> date | None:
    return _parse_date(race.get("start_date_local")) or _parse_date(race.get("start_date"))


def _race_time_s(race: dict[str, Any]) -> float:
    """Elapsed time when it is within 3% of moving time, otherwise moving time."""
    moving = float(race["moving_time_s"])
    elapsed = race.get("elapsed_time_s")
    if isinstance(elapsed, (int, float)) and moving > 0 and float(elapsed) >= moving:
        if float(elapsed) <= moving * 1.03:
            return float(elapsed)
    return moving


def _round_pace(pace: float) -> float:
    return round(float(pace), 4)


def _bound(pace_mi: float, *, faster: str, slower: str) -> dict[str, Any]:
    pace_km = pace_mi * METERS_PER_KM / METERS_PER_MILE
    return {
        "pace_min_per_mi": _round_pace(pace_mi),
        "pace_min_per_km": _round_pace(pace_km),
        "faster": faster,
        "slower": slower,
    }


def paces_from_vdot(vdot: float, *, as_of: date | None = None) -> dict[str, Any]:
    """LT1/LT2 and both zone models for one fitness value."""
    lt2_pace = pace_min_per_mile(velocity_at_vdot_fraction(vdot, LT2_FRACTION))
    lt1_pace = pace_min_per_mile(velocity_at_vdot_fraction(vdot, LT1_FRACTION))
    easy_pace = pace_min_per_mile(velocity_at_vdot_fraction(vdot, BAKKEN_EASY_FRACTION))
    golden_slow = lt2_pace * BAKKEN_GOLDEN_SLOW
    if golden_slow >= easy_pace:
        golden_slow = (lt2_pace + easy_pace) / 2.0
    lt2_km = pace_min_per_km(velocity_at_vdot_fraction(vdot, LT2_FRACTION))
    lt1_km = pace_min_per_km(velocity_at_vdot_fraction(vdot, LT1_FRACTION))
    return {
        "vdot": round(float(vdot), 2),
        "lt1_pace_min_per_mi": _round_pace(lt1_pace),
        "lt2_pace_min_per_mi": _round_pace(lt2_pace),
        "lt1_pace_min_per_km": _round_pace(lt1_km),
        "lt2_pace_min_per_km": _round_pace(lt2_km),
        "golden": {
            "from_pace_min_per_mi": _round_pace(lt2_pace),
            "to_pace_min_per_mi": _round_pace(lt1_pace),
            "from_pace_min_per_km": _round_pace(lt2_km),
            "to_pace_min_per_km": _round_pace(lt1_km),
        },
        "models": {
            "physiological": {
                "bounds": [
                    _bound(lt2_pace, faster="above", slower="golden"),
                    _bound(lt1_pace, faster="golden", slower="easy"),
                ],
            },
            "bakken": {
                "bounds": [
                    _bound(lt2_pace, faster="above", slower="golden"),
                    _bound(golden_slow, faster="golden", slower="middle"),
                    _bound(easy_pace, faster="middle", slower="easy"),
                ],
            },
        },
        "capture_sec_per_mi": CAPTURE_SEC_PER_MI,
        "as_of": (as_of or date.today()).isoformat(),
    }


def _prepare_races(races: list[dict[str, Any]]) -> list[dict[str, Any]]:
    prepared: list[dict[str, Any]] = []
    for race in races:
        try:
            distance_m = float(race["distance_m"])
            moving = float(race["moving_time_s"])
            time_s = _race_time_s(race)
            vdot = vdot_from_race(distance_m, time_s)
        except (KeyError, TypeError, ValueError):
            continue
        if distance_m <= 0 or moving <= 0:
            continue
        minutes = time_s / 60.0
        full = FULL_DURATION_MIN <= minutes <= FULL_DURATION_MAX
        prepared.append(
            {
                "id": race.get("id"),
                "name": race.get("name"),
                "distance_m": distance_m,
                "moving_time_s": moving,
                "time_s": time_s,
                "vdot": vdot,
                "day": _race_day(race),
                "duration_factor": 1.0 if full else 0.5,
                "outcome": "ignored",
            }
        )
    dated = sorted((item for item in prepared if item["day"] is not None), key=lambda item: (item["day"], item["id"] or 0))
    undated = [item for item in prepared if item["day"] is None]
    return dated + undated


def _build_segments(prepared: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Walk races in order and keep the VDOT that actually represents each stretch."""
    segments: list[dict[str, Any]] = []
    current: float | None = None
    peak_day: date | None = None
    slower_streak = 0
    dated_exists = any(item["day"] is not None for item in prepared)

    for race in prepared:
        vdot = float(race["vdot"])
        day: date | None = race["day"]
        if day is None and dated_exists:
            race["outcome"] = "ignored"
            continue
        full = race["duration_factor"] >= 1.0
        gap = (day - peak_day).days if day is not None and peak_day is not None else 0
        much_slower = current is not None and vdot < current - CLOSE_VDOT
        adopt = False
        if current is None:
            adopt = True
        elif vdot + 1e-9 >= current:
            adopt = True
        elif not full:
            adopt = False
        elif not much_slower and gap <= CLOSE_DAYS:
            adopt = True
        elif much_slower and (slower_streak + 1 >= 2 or gap > SEASON_GAP_DAYS):
            adopt = True
        else:
            adopt = False

        if much_slower and full and not adopt:
            slower_streak += 1
        if adopt:
            slower_streak = 0
            current = vdot
            race["outcome"] = "accepted"
            anchor = day or date.min
            if day is not None:
                peak_day = day
            if segments and segments[-1]["from"] == anchor.isoformat():
                segments[-1] = {"from": anchor.isoformat(), "vdot": vdot, "race_id": race["id"]}
            else:
                segments.append({"from": anchor.isoformat(), "vdot": vdot, "race_id": race["id"]})
        else:
            race["outcome"] = "ignored"
    return segments


def _segment_on(segments: list[dict[str, Any]], day: date) -> dict[str, Any] | None:
    prior = [item for item in segments if date.fromisoformat(item["from"]) <= day]
    if not prior:
        return None
    return prior[-1]


def _vdot_on_segment(segment: dict[str, Any], day: date) -> float:
    anchor = date.fromisoformat(segment["from"])
    if anchor == date.min:
        return float(segment["vdot"])
    age = max(0, (day - anchor).days)
    vdot = float(segment["vdot"])
    if age <= SEASON_GAP_DAYS:
        return vdot
    decayed = vdot - (age - SEASON_GAP_DAYS) * DECAY_PER_DAY
    return max(vdot - DECAY_FLOOR, decayed)


def threshold_on(snapshot: dict[str, Any] | None, day: date) -> dict[str, Any] | None:
    """Zone bounds in force on ``day``, including decay after a quiet stretch."""
    if not snapshot:
        return None
    segments = snapshot.get("segments") or []
    if not segments:
        return snapshot
    segment = _segment_on(segments, day)
    if segment is None:
        return None
    return paces_from_vdot(_vdot_on_segment(segment, day), as_of=day)


def _roles(prepared: list[dict[str, Any]], segments: list[dict[str, Any]], as_of: date) -> None:
    segment = _segment_on(segments, as_of)
    active_id = segment["race_id"] if segment else None
    active_from = date.fromisoformat(segment["from"]) if segment else None
    age = (as_of - active_from).days if active_from and active_from != date.min else 0
    later_ignored = any(
        race["outcome"] == "ignored"
        and race["day"] is not None
        and active_from is not None
        and active_from < race["day"] <= as_of
        for race in prepared
    )
    for race in prepared:
        if race["day"] is not None and race["day"] > as_of:
            race["role"] = "future"
            continue
        if race["outcome"] != "accepted":
            race["role"] = "ignored"
            continue
        if race["id"] == active_id and (race["day"] == active_from or active_from == date.min):
            if age > SEASON_GAP_DAYS:
                race["role"] = "decayed"
            elif later_ignored:
                race["role"] = "held"
            else:
                race["role"] = "used"
        else:
            race["role"] = "replaced"


def _confidence(prepared: list[dict[str, Any]], as_of: date) -> float:
    active = next((race for race in prepared if race.get("role") in {"used", "held", "decayed"}), None)
    if active is None:
        return 0.0
    if active["day"] is None:
        age = 0
    else:
        age = max(0, (as_of - active["day"]).days)
    role = active["role"]
    if role == "used" and age <= CLOSE_DAYS and active["duration_factor"] >= 1.0:
        score = 0.75
    elif role == "used":
        score = 0.55
    elif role == "held":
        score = 0.4
    else:
        score = 0.25
    neighbors = [
        race
        for race in prepared
        if race is not active
        and race.get("role") != "future"
        and abs(race["vdot"] - active["vdot"]) <= CLOSE_VDOT
    ]
    if neighbors:
        score += 0.15
    return round(min(1.0, score), 3)


def estimate_threshold(
    races: list[dict[str, Any]],
    *,
    as_of: date | None = None,
) -> dict[str, Any] | None:
    """
    Fitness on ``as_of`` from confirmed races, plus the curve that got there.

    A faster race updates the curve. One much slower race does not, unless it
    is the second slower race in a row or the previous peak is more than 90
    days old. After that quiet stretch the value decays by about 1 VDOT every
    six weeks and stops 3 VDOT below the last peak.
    """
    prepared = _prepare_races(races)
    if not prepared:
        return None
    today = as_of or date.today()
    segments = _build_segments(prepared)
    if not segments:
        return None
    _roles(prepared, segments, today)
    current = threshold_on({"segments": segments}, today)
    if current is None:
        return None

    listed: list[dict[str, Any]] = []
    for race in prepared:
        if race.get("role") == "future":
            continue
        weight = 1.0 if race["role"] in {"used", "held"} else 0.0
        listed.append(
            {
                "id": race["id"],
                "name": race["name"],
                "distance_m": race["distance_m"],
                "moving_time_s": race["moving_time_s"],
                "vdot": round(race["vdot"], 2),
                "weight": weight,
                "role": race["role"],
                "date": race["day"].isoformat() if race["day"] else None,
            }
        )

    return {
        **current,
        "races_used": listed,
        "segments": segments,
        "confidence": _confidence(prepared, today),
        "estimated_at": datetime.now(timezone.utc).isoformat(),
    }

