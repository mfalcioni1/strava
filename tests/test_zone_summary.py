"""Zone bucketing: laps → mile splits → average."""

import unittest

from strava_data.threshold import paces_from_vdot, vdot_from_race
from strava_data.zone_summary import classify_pace, split_pace, summarize_activity


class ZoneSummaryTests(unittest.TestCase):
    def test_classify_pace_boundaries(self) -> None:
        self.assertEqual(classify_pace(8.0, lt1_pace_min_per_mi=7.5, lt2_pace_min_per_mi=6.8), "easy")
        self.assertEqual(classify_pace(7.0, lt1_pace_min_per_mi=7.5, lt2_pace_min_per_mi=6.8), "golden")
        self.assertEqual(classify_pace(6.5, lt1_pace_min_per_mi=7.5, lt2_pace_min_per_mi=6.8), "above")

    def test_prefers_laps_over_splits_over_average(self) -> None:
        row = {
            "id": 1,
            "sport_type": "Run",
            "distance_mi": 6.0,
            "moving_time_s": 3600,
            "average_pace_min_per_mi": 10.0,
        }
        lt1, lt2 = 8.0, 7.0
        with_laps = summarize_activity(
            row,
            lt1_pace_min_per_mi=lt1,
            lt2_pace_min_per_mi=lt2,
            cache={
                "laps": [
                    {"distance_mi": 2.0, "moving_time_s": 960, "pace_min_per_mi": 8.0},
                    {"distance_mi": 1.0, "moving_time_s": 390, "pace_min_per_mi": 6.5},
                ],
                "splits_standard": [
                    {"distance_mi": 1.0, "moving_time_s": 600, "pace_min_per_mi": 10.0},
                ],
            },
        )
        assert with_laps is not None
        self.assertEqual(with_laps["resolution"], "laps")
        self.assertGreater(with_laps["zones"]["above"]["distance_mi"], 0)

        with_splits = summarize_activity(
            row,
            lt1_pace_min_per_mi=lt1,
            lt2_pace_min_per_mi=lt2,
            cache={
                "splits_standard": [
                    {"distance_mi": 3.0, "moving_time_s": 1296, "pace_min_per_mi": 7.2},
                    {"distance_mi": 3.0, "moving_time_s": 1620, "pace_min_per_mi": 9.0},
                ]
            },
        )
        assert with_splits is not None
        self.assertEqual(with_splits["resolution"], "splits")
        self.assertGreater(with_splits["zones"]["golden"]["distance_mi"], 0)
        self.assertGreater(with_splits["zones"]["easy"]["distance_mi"], 0)

        average = summarize_activity(row, lt1_pace_min_per_mi=lt1, lt2_pace_min_per_mi=lt2, cache={})
        assert average is not None
        self.assertEqual(average["resolution"], "average")
        self.assertAlmostEqual(average["zones"]["easy"]["distance_mi"], 6.0)

    def test_boundary_lap_splits_across_the_shoulder(self) -> None:
        bounds = paces_from_vdot(vdot_from_race(5000, 20 * 60))
        lt2 = bounds["lt2_pace_min_per_mi"]
        fractions = split_pace(lt2, bounds["models"]["physiological"]["bounds"])
        self.assertAlmostEqual(fractions["golden"], 0.5, places=2)
        self.assertAlmostEqual(fractions["above"], 0.5, places=2)
        clear = split_pace(lt2 + 20 / 60.0, bounds["models"]["physiological"]["bounds"])
        self.assertEqual(clear, {"golden": 1.0})

    def test_steady_pace_is_golden_or_bakken_middle(self) -> None:
        bounds = paces_from_vdot(vdot_from_race(5000, 20 * 60))
        pace = 7 + 40 / 60.0
        wide = split_pace(pace, bounds["models"]["physiological"]["bounds"])
        narrow = split_pace(pace, bounds["models"]["bakken"]["bounds"])
        self.assertEqual(wide, {"golden": 1.0})
        self.assertEqual(narrow, {"middle": 1.0})

    def test_workout_label_ignores_warmup_and_cooldown(self) -> None:
        bounds = paces_from_vdot(vdot_from_race(5000, 20 * 60))
        lt2 = bounds["lt2_pace_min_per_mi"]
        row = {"id": 9, "sport_type": "Run", "distance_mi": 6, "moving_time_s": 3000}
        summary = summarize_activity(
            row,
            thresholds=bounds,
            is_workout=True,
            cache={
                "laps": [
                    {"distance_mi": 1, "moving_time_s": 600, "pace_min_per_mi": 10},
                    {"distance_mi": 1, "moving_time_s": lt2 * 60, "pace_min_per_mi": lt2},
                    {"distance_mi": 1, "moving_time_s": lt2 * 60, "pace_min_per_mi": lt2},
                    {"distance_mi": 1, "moving_time_s": lt2 * 60, "pace_min_per_mi": lt2},
                    {"distance_mi": 1, "moving_time_s": 600, "pace_min_per_mi": 10},
                ]
            },
        )
        assert summary is not None
        self.assertEqual(summary["models"]["physiological"]["label"], "golden")
        self.assertGreater(summary["zones"]["easy"]["distance_mi"], 0)

    def test_skips_non_runs(self) -> None:
        self.assertIsNone(
            summarize_activity(
                {"id": 2, "sport_type": "Ride", "distance_mi": 20, "moving_time_s": 3600},
                lt1_pace_min_per_mi=8.0,
                lt2_pace_min_per_mi=7.0,
            )
        )


if __name__ == "__main__":
    unittest.main()
