"""HTTP calendar: Monday weeks, notes, and cached splits (no Strava API)."""

import json
import tempfile
import unittest
from pathlib import Path

from strava_data.archive_sync import SyncCoordinator
from strava_data.splits_service import SplitsService
from webapp.server import create_app


class WebCalendarTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.env_path = root / ".env"
        self.env_path.write_text(
            "STRAVA_CLIENT_ID=123\nSTRAVA_CLIENT_SECRET=secret\n",
            encoding="utf-8",
        )
        self.activities = root / "activities.jsonl"
        self.activities.write_text(
            json.dumps(
                {
                    "id": 11,
                    "name": "Easy",
                    "description": "kept it honest",
                    "sport_type": "Run",
                    "type": "Run",
                    "start_date": "2026-11-11T12:15:00+00:00",
                    "start_date_local": "2026-11-11T07:15:00",
                    "distance_mi": 6.2,
                    "moving_time_s": 3000,
                    "average_pace_min_per_mi": 8.04,
                    "average_heartrate": 141,
                    "strava_activity_url": "https://www.strava.com/activities/11",
                }
            )
            + "\n",
            encoding="utf-8",
        )
        splits_dir = root / "splits"
        splits_dir.mkdir()
        (splits_dir / "11.json").write_text(
            json.dumps(
                {
                    "activity_id": 11,
                    "splits_standard": [
                        {
                            "split": 1,
                            "distance_mi": 1.0,
                            "pace_min_per_mi": 8.0,
                            "moving_time_s": 480,
                            "average_heartrate": 140,
                            "elevation_difference_ft": 12,
                        }
                    ],
                    "splits_metric": [],
                }
            ),
            encoding="utf-8",
        )
        self.coordinator = SyncCoordinator(
            str(self.activities),
            env_path=str(self.env_path),
            service_factory=self._boom,
        )
        self.splits = SplitsService(
            str(splits_dir),
            env_path=str(self.env_path),
            service_factory=self._boom,
        )
        self.client = create_app(
            activities_path=str(self.activities),
            env_path=str(self.env_path),
            coordinator=self.coordinator,
            splits=self.splits,
        ).test_client()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _boom(self):
        raise AssertionError("Strava API should not be called")

    def test_calendar_is_monday_first_and_shows_the_session(self) -> None:
        response = self.client.get("/api/calendar?year=2026&month=11")
        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertEqual(body["archive_count"], 1)
        self.assertEqual(body["weeks"][0]["days"][0]["date"], "2026-10-26")
        wednesday = body["weeks"][2]["days"][2]
        self.assertEqual(wednesday["date"], "2026-11-11")
        activity = wednesday["activities"][0]
        self.assertEqual(activity["name"], "Easy")
        self.assertEqual(activity["description"], "kept it honest")
        self.assertAlmostEqual(activity["distance_mi"], 6.2)
        self.assertAlmostEqual(wednesday["total_miles"], 6.2)
        self.assertEqual(body["earliest_date"], "2026-11-11")
        self.assertEqual(body["latest_date"], "2026-11-11")

    def test_bad_month_is_rejected(self) -> None:
        response = self.client.get("/api/calendar?year=2026&month=13")
        self.assertEqual(response.status_code, 400)

    def test_cached_splits_load_without_strava(self) -> None:
        response = self.client.get("/api/activities/11/splits")
        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertEqual(body["splits_standard"][0]["split"], 1)
        self.assertAlmostEqual(body["splits_standard"][0]["pace_min_per_mi"], 8.0)

    def test_home_page_is_the_calendar(self) -> None:
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Training log", response.data)
        self.assertIn(b"Laps", response.data)

    def test_cached_laps_load_without_strava(self) -> None:
        path = Path(self.tmp.name) / "splits" / "11.json"
        cached = json.loads(path.read_text(encoding="utf-8"))
        cached["laps"] = [{"lap_index": 1, "name": "Lap 1", "distance_mi": 1.0}]
        path.write_text(json.dumps(cached), encoding="utf-8")
        response = self.client.get("/api/activities/11/laps")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["laps"][0]["name"], "Lap 1")
        self.assertEqual(response.get_json()["splits_standard"][0]["split"], 1)

    def test_uncached_laps_without_a_token_do_not_call_strava(self) -> None:
        response = self.client.get("/api/activities/99/laps")
        self.assertEqual(response.status_code, 401)
        self.assertIn("laps", response.get_json()["error"])

    def test_sync_without_a_token_asks_to_connect(self) -> None:
        response = self.client.post("/api/sync")
        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertFalse(body["connected"])
        self.assertEqual(body["state"], "needs_auth")
        status = self.client.get("/api/status").get_json()
        self.assertIn("strava.com/oauth", status["authorize_url"])

    def test_confirming_a_race_unlocks_threshold_and_zones(self) -> None:
        race = {
            "id": 22,
            "name": "City 5k",
            "sport_type": "Run",
            "type": "Run",
            "start_date": "2026-11-01T12:00:00+00:00",
            "start_date_local": "2026-11-01T07:00:00",
            "distance_m": 5000,
            "distance_mi": 5000 / 1609.344,
            "moving_time_s": 20 * 60,
            "average_pace_min_per_mi": 6.44,
        }
        with self.activities.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(race) + "\n")
        suggested = self.client.get("/api/activities/22/label").get_json()
        self.assertEqual(suggested["race_status"], "suggested_race")
        confirm = self.client.post(
            "/api/activities/22/label",
            json={"kind": "race", "distance_m": 5000},
        )
        self.assertEqual(confirm.status_code, 200)
        self.assertIsNotNone(confirm.get_json()["thresholds"])
        summary = self.client.get(
            "/api/training-summary?from=2026-11-01&to=2026-11-11"
        ).get_json()
        self.assertAlmostEqual(summary["thresholds"]["vdot"], 49.8, delta=0.5)
        self.assertIn("easy", summary["zones"])
        self.assertTrue(any(item["id"] == 22 for item in summary["races"]))

    def test_detail_fetch_without_a_token_stops_cleanly(self) -> None:
        response = self.client.post(
            "/api/detail-fetch",
            json={"activity_ids": [11], "include_laps": True},
        )
        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertEqual(body["fetched"], [])
        self.assertEqual(body["remaining"], [11])
        self.assertIn("Connect Strava", body["stopped_reason"])

    def test_home_page_includes_training_nav(self) -> None:
        response = self.client.get("/")
        self.assertIn(b"Training", response.data)
        self.assertIn(b"training-from", response.data)
        self.assertIn(b"Mark workouts", response.data)

    def test_workout_label_can_be_set_without_race_kind(self) -> None:
        response = self.client.post(
            "/api/activities/11/label",
            json={"workout": True},
        )
        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertTrue(body["is_workout"])
        self.assertEqual(body["workout_status"], "workout")
        calendar = self.client.get("/api/calendar?year=2026&month=11").get_json()
        wednesday = calendar["weeks"][2]["days"][2]
        self.assertTrue(wednesday["activities"][0]["is_workout"])


if __name__ == "__main__":
    unittest.main()
