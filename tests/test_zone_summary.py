"""Zone bucketing: laps → mile splits → average."""

import unittest

from strava_data.zone_summary import classify_pace, summarize_activity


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
