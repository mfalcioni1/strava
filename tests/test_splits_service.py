"""Split normalization and the on-disk cache (no network)."""

import tempfile
import unittest
from pathlib import Path

from stravalib.model import DetailedActivity

from strava_data.activity_data_service import ActivityDataService
from strava_data.splits_service import (
    SplitsService,
    SplitsUnavailable,
    normalize_lap,
    splits_from_activity,
)


def _activity() -> DetailedActivity:
    return DetailedActivity.model_validate(
        {
            "id": 42,
            "name": "Tempo",
            "sport_type": "Run",
            "type": "Run",
            "start_date": "2026-11-11T12:00:00Z",
            "start_date_local": "2026-11-11T07:00:00",
            "splits_standard": [
                {
                    "distance": 1609.344,
                    "elapsed_time": 480,
                    "moving_time": 470,
                    "elevation_difference": 3.0,
                    "split": 1,
                    "average_speed": 3.4,
                    "average_heartrate": 150,
                    "pace_zone": 2,
                },
                {
                    "distance": 800,
                    "elapsed_time": 250,
                    "moving_time": 240,
                    "elevation_difference": -1.5,
                    "split": 2,
                    "average_speed": 3.3,
                    "average_heartrate": 158,
                    "pace_zone": 3,
                },
            ],
            "splits_metric": [],
        }
    )


class _Lap:
    lap_index = 2
    name = "Lap 2"
    distance = 1094.0
    moving_time = 240
    elapsed_time = 250
    average_heartrate = 151.5
    max_heartrate = 160.0
    total_elevation_gain = 4.0
    average_cadence = 180.0


class FakeClient:
    def __init__(self, activity: DetailedActivity) -> None:
        self.activity = activity
        self.calls: list[int] = []

    def get_activity(self, activity_id, include_all_efforts=False):
        self.calls.append(activity_id)
        return self.activity

    def get_activity_laps(self, activity_id):
        self.calls.append(("laps", activity_id))
        return [_Lap()]


class SplitsServiceTests(unittest.TestCase):
    def test_normalizes_mile_splits(self) -> None:
        payload = splits_from_activity(_activity())
        first, last = payload["splits_standard"]
        self.assertEqual(payload["activity_id"], 42)
        self.assertAlmostEqual(first["distance_mi"], 1.0, places=3)
        self.assertAlmostEqual(first["pace_min_per_mi"], 470 / 60.0, places=3)
        self.assertAlmostEqual(first["elevation_difference_ft"], 3.0 * 3.28084, places=2)
        self.assertEqual(first["average_heartrate"], 150.0)
        self.assertAlmostEqual(last["distance_mi"], 800 / 1609.344, places=3)
        self.assertLess(last["elevation_difference_ft"], 0)
        self.assertEqual(payload["splits_metric"], [])

    def test_second_read_uses_the_cache(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            env_path = Path(td) / ".env"
            env_path.write_text(
                "STRAVA_CLIENT_ID=123\nSTRAVA_CLIENT_SECRET=secret\nSTRAVA_REFRESH_TOKEN=refresh\n",
                encoding="utf-8",
            )
            client = FakeClient(_activity())
            service = SplitsService(
                str(Path(td) / "splits"),
                env_path=str(env_path),
                service_factory=lambda: ActivityDataService(auth=object(), client=client),  # type: ignore[arg-type]
            )
            first = service.get(42)
            second = service.get(42)
            self.assertEqual(client.calls, [42])
            self.assertEqual(second["splits_standard"][0]["split"], 1)
            self.assertEqual(first["activity_id"], second["activity_id"])

    def test_missing_token_does_not_call_strava(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            env_path = Path(td) / ".env"
            env_path.write_text("STRAVA_CLIENT_ID=123\nSTRAVA_CLIENT_SECRET=secret\n", encoding="utf-8")
            service = SplitsService(
                str(Path(td) / "splits"),
                env_path=str(env_path),
                service_factory=lambda: (_ for _ in ()).throw(AssertionError("API called")),
            )
            with self.assertRaises(SplitsUnavailable):
                service.get(42)

    def test_normalizes_a_watch_lap(self) -> None:
        lap = normalize_lap(_Lap())
        self.assertEqual(lap["lap_index"], 2)
        self.assertEqual(lap["name"], "Lap 2")
        self.assertAlmostEqual(lap["distance_mi"], 1094.0 / 1609.344, places=3)
        self.assertAlmostEqual(lap["pace_min_per_mi"], (240 / 60.0) / lap["distance_mi"], places=3)
        self.assertAlmostEqual(lap["total_elevation_gain_ft"], 4.0 * 3.28084, places=2)
        self.assertEqual(lap["average_heartrate"], 151.5)

    def test_laps_are_fetched_once_and_kept_beside_splits(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            env_path = Path(td) / ".env"
            env_path.write_text(
                "STRAVA_CLIENT_ID=123\nSTRAVA_CLIENT_SECRET=secret\nSTRAVA_REFRESH_TOKEN=refresh\n",
                encoding="utf-8",
            )
            client = FakeClient(_activity())
            service = SplitsService(
                str(Path(td) / "splits"),
                env_path=str(env_path),
                service_factory=lambda: ActivityDataService(auth=object(), client=client),  # type: ignore[arg-type]
            )
            service.get(42)
            first = service.get_laps(42)
            second = service.get_laps(42)
            self.assertEqual(client.calls, [42, ("laps", 42)])
            self.assertEqual(first["laps"][0]["name"], "Lap 2")
            self.assertEqual(second["splits_standard"][0]["split"], 1)
            self.assertEqual(first["laps"], second["laps"])

    def test_empty_lap_list_is_cached(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cache = Path(td) / "splits"
            cache.mkdir()
            (cache / "9.json").write_text('{"activity_id": 9, "laps": []}', encoding="utf-8")
            service = SplitsService(
                str(cache),
                env_path=str(Path(td) / ".env"),
                service_factory=lambda: (_ for _ in ()).throw(AssertionError("API called")),
            )
            self.assertEqual(service.get_laps(9)["laps"], [])

    def test_splits_only_cache_still_fetches_mile_splits(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            env_path = Path(td) / ".env"
            env_path.write_text(
                "STRAVA_CLIENT_ID=123\nSTRAVA_CLIENT_SECRET=secret\nSTRAVA_REFRESH_TOKEN=refresh\n",
                encoding="utf-8",
            )
            cache = Path(td) / "splits"
            cache.mkdir()
            (cache / "42.json").write_text(
                '{"activity_id": 42, "laps": [{"lap_index": 1, "name": "Lap 1"}]}',
                encoding="utf-8",
            )
            client = FakeClient(_activity())
            service = SplitsService(
                str(cache),
                env_path=str(env_path),
                service_factory=lambda: ActivityDataService(auth=object(), client=client),  # type: ignore[arg-type]
            )
            payload = service.get(42)
            self.assertEqual(client.calls, [42])
            self.assertEqual(payload["laps"][0]["name"], "Lap 1")
            self.assertEqual(payload["splits_standard"][0]["split"], 1)

    def test_missing_token_does_not_fetch_laps(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            env_path = Path(td) / ".env"
            env_path.write_text("STRAVA_CLIENT_ID=123\nSTRAVA_CLIENT_SECRET=secret\n", encoding="utf-8")
            service = SplitsService(
                str(Path(td) / "splits"),
                env_path=str(env_path),
                service_factory=lambda: (_ for _ in ()).throw(AssertionError("API called")),
            )
            with self.assertRaises(SplitsUnavailable):
                service.get_laps(42)

    def test_invalidate_removes_the_cached_file(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cache = Path(td) / "splits"
            cache.mkdir()
            path = cache / "7.json"
            path.write_text("{}", encoding="utf-8")
            SplitsService(str(cache)).invalidate(7)
            self.assertFalse(path.exists())


if __name__ == "__main__":
    unittest.main()
