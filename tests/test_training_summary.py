"""Training-period aggregation and quota-aware detail fetch helpers."""

import unittest
from datetime import date

from strava_data.activity_data_service import ApiQuotaExceeded
from strava_data.labels_service import LabelsService
from strava_data.splits_service import SplitsUnavailable
from strava_data.training_summary import build_training_summary, fetch_activity_details


class TrainingSummaryTests(unittest.TestCase):
    def test_summary_includes_fetch_candidates(self) -> None:
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as td:
            labels = LabelsService(str(Path(td) / "labels.json"))
            rows = [
                {
                    "id": 1,
                    "name": "City 5k",
                    "sport_type": "Run",
                    "start_date_local": "2026-11-01T08:00:00",
                    "distance_m": 5000,
                    "distance_mi": 3.1,
                    "moving_time_s": 1200,
                },
                {
                    "id": 2,
                    "name": "Threshold repeats",
                    "sport_type": "Run",
                    "start_date_local": "2026-11-05T07:00:00",
                    "distance_mi": 8.0,
                    "moving_time_s": 3600,
                    "average_pace_min_per_mi": 7.5,
                },
            ]
            labels.set_label(1, kind="race", distance_m=5000)
            summary = build_training_summary(
                rows,
                labels,
                start=date(2026, 11, 1),
                end=date(2026, 11, 11),
                cache_lookup=lambda _activity_id: None,
                cache_status=lambda _activity_id: {"has_splits": False, "has_laps": False},
            )
            self.assertIsNotNone(summary["thresholds"])
            self.assertEqual({item["id"] for item in summary["fetch_candidates"]}, {1, 2})
            self.assertGreater(summary["zones"]["golden"]["distance_mi"] + summary["zones"]["easy"]["distance_mi"] + summary["zones"]["above"]["distance_mi"], 0)
            week = next(item for item in summary["weeks"] if item["week_start"] == "2026-11-02")
            self.assertEqual([session["name"] for session in week["sessions"]], ["Threshold repeats"])
            self.assertIn("zones", week["sessions"][0])
            self.assertGreater(
                week["sessions"][0]["zones"]["easy"]["distance_mi"]
                + week["sessions"][0]["zones"]["golden"]["distance_mi"]
                + week["sessions"][0]["zones"]["above"]["distance_mi"],
                0,
            )
            first = next(item for item in summary["weeks"] if item["week_start"] == "2026-10-26")
            self.assertEqual(first["sessions"][0]["name"], "City 5k")

    def test_january_run_uses_the_january_threshold(self) -> None:
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as td:
            labels = LabelsService(str(Path(td) / "labels.json"))
            rows = [
                {
                    "id": 1,
                    "name": "Winter 5k",
                    "sport_type": "Run",
                    "start_date_local": "2026-01-10T08:00:00",
                    "distance_m": 5000,
                    "distance_mi": 3.1,
                    "moving_time_s": 26 * 60,
                },
                {
                    "id": 2,
                    "name": "Fall 5k",
                    "sport_type": "Run",
                    "start_date_local": "2026-11-01T08:00:00",
                    "distance_m": 5000,
                    "distance_mi": 3.1,
                    "moving_time_s": 20 * 60,
                },
                {
                    "id": 3,
                    "name": "January easy",
                    "sport_type": "Run",
                    "start_date_local": "2026-01-15T08:00:00",
                    "distance_mi": 5.0,
                    "moving_time_s": 8 * 60 * 5,
                    "average_pace_min_per_mi": 8.0,
                },
                {
                    "id": 4,
                    "name": "November easy",
                    "sport_type": "Run",
                    "start_date_local": "2026-11-05T08:00:00",
                    "distance_mi": 5.0,
                    "moving_time_s": 8 * 60 * 5,
                    "average_pace_min_per_mi": 8.0,
                },
            ]
            labels.set_label(1, kind="race", distance_m=5000)
            labels.set_label(2, kind="race", distance_m=5000)
            summary = build_training_summary(
                rows,
                labels,
                start=date(2026, 1, 1),
                end=date(2026, 11, 11),
            )
            january = next(
                session
                for week in summary["weeks"]
                for session in week["sessions"]
                if session["name"] == "January easy"
            )
            november = next(
                session
                for week in summary["weeks"]
                for session in week["sessions"]
                if session["name"] == "November easy"
            )
            self.assertGreater(january["zones"]["above"]["distance_mi"], january["zones"]["easy"]["distance_mi"])
            self.assertGreater(november["zones"]["easy"]["distance_mi"], november["zones"]["above"]["distance_mi"])

    def test_fetch_stops_on_quota(self) -> None:
        calls: list[int] = []

        def get_splits(activity_id: int):
            calls.append(activity_id)
            if activity_id == 2:
                raise ApiQuotaExceeded("daily quota")
            return {"splits_standard": []}

        def get_laps(activity_id: int):
            return {"laps": []}

        result = fetch_activity_details(
            [1, 2, 3],
            splits_get=get_splits,
            splits_get_laps=get_laps,
            include_laps=True,
        )
        self.assertEqual([item["id"] for item in result["fetched"]], [1])
        self.assertEqual(result["remaining"], [2, 3])
        self.assertIn("quota", result["stopped_reason"].lower())

    def test_fetch_stops_when_disconnected(self) -> None:
        result = fetch_activity_details(
            [9],
            splits_get=lambda _activity_id: (_ for _ in ()).throw(SplitsUnavailable("Connect Strava")),
            splits_get_laps=lambda _activity_id: None,
        )
        self.assertEqual(result["fetched"], [])
        self.assertEqual(result["remaining"], [9])


if __name__ == "__main__":
    unittest.main()
