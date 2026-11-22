"""Daniels VDOT and PaceForge-style threshold blending."""

import unittest
from datetime import date

from strava_data.threshold import (
    estimate_threshold,
    pace_min_per_mile,
    recency_weight,
    velocity_at_vdot_fraction,
    vdot_from_race,
)


class ThresholdTests(unittest.TestCase):
    def test_vdot_and_threshold_match_paceforge_5k_table(self) -> None:
        # PaceForge: 20:00 5K → VDOT 49.8, threshold ~6:52 /mi
        vdot = vdot_from_race(5000, 20 * 60)
        self.assertAlmostEqual(vdot, 49.8, delta=0.3)
        lt2 = velocity_at_vdot_fraction(vdot, 0.88)
        pace = pace_min_per_mile(lt2)
        self.assertAlmostEqual(pace, 6 + 52 / 60.0, delta=0.08)

        vdot_22 = vdot_from_race(5000, 22 * 60)
        self.assertAlmostEqual(vdot_22, 44.5, delta=0.3)
        pace_22 = pace_min_per_mile(velocity_at_vdot_fraction(vdot_22, 0.88))
        self.assertAlmostEqual(pace_22, 7 + 31 / 60.0, delta=0.08)

    def test_recency_weight_full_then_fades(self) -> None:
        as_of = date(2026, 11, 21)
        self.assertEqual(recency_weight(date(2026, 10, 1), as_of=as_of), 1.0)
        self.assertEqual(recency_weight(None, as_of=as_of), 0.5)
        self.assertAlmostEqual(recency_weight(date(2025, 11, 21), as_of=as_of), 0.1)
        mid = recency_weight(date(2026, 5, 21), as_of=as_of)
        self.assertTrue(0.1 < mid < 1.0)

    def test_blend_prefers_recent_race(self) -> None:
        races = [
            {
                "id": 1,
                "name": "Old 5k",
                "distance_m": 5000,
                "moving_time_s": 26 * 60,
                "start_date_local": "2025-11-21T09:00:00",
            },
            {
                "id": 2,
                "name": "Fresh 5k",
                "distance_m": 5000,
                "moving_time_s": 20 * 60,
                "start_date_local": "2026-10-01T09:00:00",
            },
        ]
        estimate = estimate_threshold(races, as_of=date(2026, 11, 21))
        assert estimate is not None
        fresh = pace_min_per_mile(velocity_at_vdot_fraction(vdot_from_race(5000, 20 * 60), 0.88))
        old = pace_min_per_mile(velocity_at_vdot_fraction(vdot_from_race(5000, 26 * 60), 0.88))
        self.assertLess(abs(estimate["lt2_pace_min_per_mi"] - fresh), abs(estimate["lt2_pace_min_per_mi"] - old))
        self.assertLess(estimate["lt2_pace_min_per_mi"], estimate["lt1_pace_min_per_mi"])
        self.assertGreater(estimate["confidence"], 0.3)

    def test_empty_races_return_none(self) -> None:
        self.assertIsNone(estimate_threshold([]))


if __name__ == "__main__":
    unittest.main()
