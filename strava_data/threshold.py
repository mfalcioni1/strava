"""PaceForge-style threshold estimates from race performances (Daniels VDOT)."""

from __future__ import annotations

import math
from datetime import date, datetime, timezone
from typing import Any

METERS_PER_MILE = 1609.344
METERS_PER_KM = 1000.0

# Daniels training intensities as fractions of VDOT velocity.
LT1_FRACTION = 0.82
LT2_FRACTION = 0.88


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
    # 0.000104 v^2 + 0.182258 v + (-4.60 - target) = 0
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
    PaceForge-style weight: full for ≤90 days, fades toward 0.1 by one year.
    Undated races count half.
    """
    if race_day is None:
        return 0.5
    today = as_of or date.today()
    age_days = max(0, (today - race_day).days)
    if age_days <= 90:
        return 1.0
    if age_days >= 365:
        return 0.1
    # Linear fade from 1.0 at day 90 to 0.1 at day 365.
    return 1.0 - (age_days - 90) * (0.9 / (365 - 90))


def _race_day(race: dict[str, Any]) -> date | None:
    return _parse_date(race.get("start_date_local")) or _parse_date(race.get("start_date"))


def estimate_threshold(
    races: list[dict[str, Any]],
    *,
    as_of: date | None = None,
) -> dict[str, Any] | None:
    """
    Blend race-implied threshold paces into LT1 / LT2 / Golden Zone.

    Each race needs ``distance_m`` and ``moving_time_s``. Optional dates drive
    recency weights. Returns None when there are no usable races.
    """
    used: list[dict[str, Any]] = []
    weighted_lt2_velocity = 0.0
    weighted_vdot = 0.0
    total_weight = 0.0
    lt2_velocities: list[float] = []

    for race in races:
        try:
            distance_m = float(race["distance_m"])
            time_s = float(race["moving_time_s"])
            vdot = vdot_from_race(distance_m, time_s)
            lt2_v = velocity_at_vdot_fraction(vdot, LT2_FRACTION)
        except (KeyError, TypeError, ValueError):
            continue
        day = _race_day(race)
        weight = recency_weight(day, as_of=as_of)
        weighted_lt2_velocity += lt2_v * weight
        weighted_vdot += vdot * weight
        total_weight += weight
        lt2_velocities.append(lt2_v)
        used.append(
            {
                "id": race.get("id"),
                "name": race.get("name"),
                "distance_m": distance_m,
                "moving_time_s": time_s,
                "vdot": round(vdot, 2),
                "lt2_pace_min_per_mi": round(pace_min_per_mile(lt2_v), 4),
                "weight": round(weight, 3),
                "date": day.isoformat() if day else None,
            }
        )

    if total_weight <= 0 or not used:
        return None

    blend_lt2_v = weighted_lt2_velocity / total_weight
    blend_vdot = weighted_vdot / total_weight
    # Place LT1 on the blended fitness the same way PaceForge places a curve on LT2.
    blend_lt1_v = velocity_at_vdot_fraction(blend_vdot, LT1_FRACTION)

    lt1_mi = pace_min_per_mile(blend_lt1_v)
    lt2_mi = pace_min_per_mile(blend_lt2_v)
    lt1_km = pace_min_per_km(blend_lt1_v)
    lt2_km = pace_min_per_km(blend_lt2_v)

    agreement = 1.0
    if len(lt2_velocities) >= 2:
        mean = sum(lt2_velocities) / len(lt2_velocities)
        spread = max(abs(v - mean) / mean for v in lt2_velocities)
        agreement = max(0.0, 1.0 - spread * 4.0)

    recent = sum(1 for item in used if item["weight"] >= 0.99)
    confidence = min(
        1.0,
        0.35 * min(len(used), 3) / 3.0
        + 0.35 * min(recent, 2) / 2.0
        + 0.30 * agreement,
    )

    return {
        "vdot": round(blend_vdot, 2),
        "lt1_pace_min_per_mi": round(lt1_mi, 4),
        "lt2_pace_min_per_mi": round(lt2_mi, 4),
        "lt1_pace_min_per_km": round(lt1_km, 4),
        "lt2_pace_min_per_km": round(lt2_km, 4),
        "golden": {
            "from_pace_min_per_mi": round(lt2_mi, 4),
            "to_pace_min_per_mi": round(lt1_mi, 4),
            "from_pace_min_per_km": round(lt2_km, 4),
            "to_pace_min_per_km": round(lt1_km, 4),
        },
        "races_used": used,
        "confidence": round(confidence, 3),
        "as_of": (as_of or date.today()).isoformat(),
        "estimated_at": datetime.now(timezone.utc).isoformat(),
    }
