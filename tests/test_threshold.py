"""Daniels VDOT and seasonal threshold curve."""

import unittest
from datetime import date

from strava_data.threshold import (
    estimate_threshold,
    pace_min_per_mile,
    paces_from_vdot,
    recency_weight,
    threshold_on,
    velocity_at_vdot_fraction,
    vdot_from_race,
)


def _race(race_id: int, name: str, seconds: int, day: str) -> dict:
    return {
        "id": race_id,
        "name": name,
        "distance_m": 5000,
        "moving_time_s": seconds,
        "start_date_local": f"{day}T09:00:00",
    }


class ThresholdTests(unittest.TestCase):
    def test_vdot_and_threshold_match_paceforge_5k_table(self) -> None:
        # PaceForge: 20:00 5K → VDOT 49.8, threshold ~6:52 /mi. LT1 is the top of easy.
        vdot = vdot_from_race(5000, 20 * 60)
        self.assertAlmostEqual(vdot, 49.8, delta=0.3)
        lt2 = velocity_at_vdot_fraction(vdot, 0.88)
        pace = pace_min_per_mile(lt2)
        self.assertAlmostEqual(pace, 6 + 52 / 60.0, delta=0.08)
        bounds = paces_from_vdot(vdot)
        self.assertAlmostEqual(bounds["lt1_pace_min_per_mi"], 7 + 54 / 60.0, delta=0.08)
        bakken = bounds["models"]["bakken"]["bounds"]
        self.assertAlmostEqual(bakken[2]["pace_min_per_mi"], 8 + 59 / 60.0, delta=0.08)
        self.assertAlmostEqual(bakken[1]["pace_min_per_mi"], pace * 1.09, delta=0.02)

        vdot_22 = vdot_from_race(5000, 22 * 60)
        self.assertAlmostEqual(vdot_22, 44.5, delta=0.3)
        pace_22 = pace_min_per_mile(velocity_at_vdot_fraction(vdot_22, 0.88))
        self.assertAlmostEqual(pace_22, 7 + 31 / 60.0, delta=0.08)

    def test_recency_weight_full_then_fades_to_zero(self) -> None:
        as_of = date(2026, 11, 21)
        self.assertEqual(recency_weight(date(2026, 10, 1), as_of=as_of), 1.0)
        self.assertEqual(recency_weight(None, as_of=as_of), 0.5)
        self.assertEqual(recency_weight(date(2025, 11, 21), as_of=as_of), 0.0)
        mid = recency_weight(date(2026, 5, 21), as_of=as_of)
        self.assertTrue(0.0 < mid < 1.0)

    def test_curve_prefers_recent_fast_race(self) -> None:
        races = [
            _race(1, "Old 5k", 26 * 60, "2025-11-21"),
            _race(2, "Fresh 5k", 20 * 60, "2026-10-01"),
        ]
        estimate = estimate_threshold(races, as_of=date(2026, 11, 21))
        assert estimate is not None
        fresh = pace_min_per_mile(velocity_at_vdot_fraction(vdot_from_race(5000, 20 * 60), 0.88))
        old = pace_min_per_mile(velocity_at_vdot_fraction(vdot_from_race(5000, 26 * 60), 0.88))
        self.assertLess(abs(estimate["lt2_pace_min_per_mi"] - fresh), abs(estimate["lt2_pace_min_per_mi"] - old))
        self.assertLess(estimate["lt2_pace_min_per_mi"], estimate["lt1_pace_min_per_mi"])
        self.assertGreater(estimate["confidence"], 0.3)
        roles = {item["name"]: item["role"] for item in estimate["races_used"]}
        self.assertEqual(roles["Fresh 5k"], "used")
        self.assertEqual(roles["Old 5k"], "replaced")

    def test_year_old_race_has_no_weight_and_decays(self) -> None:
        estimate = estimate_threshold([_race(1, "Old 5k", 20 * 60, "2025-11-21")], as_of=date(2026, 11, 21))
        assert estimate is not None
        self.assertEqual(estimate["races_used"][0]["weight"], 0.0)
        self.assertEqual(estimate["races_used"][0]["role"], "decayed")
        self.assertAlmostEqual(estimate["vdot"], vdot_from_race(5000, 20 * 60) - 3.0, delta=0.05)

    def test_one_slow_race_does_not_drop_a_recent_fast_one(self) -> None:
        races = [
            _race(1, "Fast 5k", 20 * 60, "2026-10-01"),
            _race(2, "Slow 5k", 26 * 60, "2026-10-15"),
        ]
        estimate = estimate_threshold(races, as_of=date(2026, 10, 20))
        assert estimate is not None
        fresh = vdot_from_race(5000, 20 * 60)
        self.assertAlmostEqual(estimate["vdot"], fresh, delta=0.05)
        roles = {item["id"]: item["role"] for item in estimate["races_used"]}
        self.assertEqual(roles[1], "held")
        self.assertEqual(roles[2], "ignored")

    def test_two_slow_races_after_a_gap_lower_fitness(self) -> None:
        races = [
            _race(1, "Peak 5k", 20 * 60, "2026-01-01"),
            _race(2, "Slow 5k", 26 * 60, "2026-05-01"),
            _race(3, "Slower 5k", 27 * 60, "2026-05-20"),
        ]
        estimate = estimate_threshold(races, as_of=date(2026, 5, 20))
        assert estimate is not None
        self.assertLess(estimate["vdot"], vdot_from_race(5000, 22 * 60))
        self.assertAlmostEqual(estimate["vdot"], vdot_from_race(5000, 26 * 60), delta=0.05)
        roles = {item["id"]: item["role"] for item in estimate["races_used"]}
        self.assertEqual(roles[1], "replaced")
        self.assertEqual(roles[2], "held")
        self.assertEqual(roles[3], "ignored")

    def test_january_threshold_is_not_novembers(self) -> None:
        races = [
            _race(1, "Winter 5k", 26 * 60, "2026-01-10"),
            _race(2, "Fall 5k", 20 * 60, "2026-11-01"),
        ]
        curve = estimate_threshold(races, as_of=date(2026, 11, 11))
        january = threshold_on(curve, date(2026, 1, 15))
        november = threshold_on(curve, date(2026, 11, 11))
        assert january is not None and november is not None
        self.assertGreater(january["lt2_pace_min_per_mi"], november["lt2_pace_min_per_mi"])

    def test_empty_races_return_none(self) -> None:
        self.assertIsNone(estimate_threshold([]))


if __name__ == "__main__":
    unittest.main()
