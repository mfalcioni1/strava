"""Incremental archive updates for the calendar (no network)."""

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from stravalib.model import DetailedActivity

from strava_data.activity_data_service import ActivityDataService
from strava_data.archive_sync import SyncCoordinator, sync_archive
from strava_data.splits_service import SplitsService


def _activity(
    activity_id: int,
    start_utc: str,
    *,
    name: str = "Easy",
    description: str | None = "notes",
    distance: float = 8000.0,
) -> DetailedActivity:
    return DetailedActivity.model_validate(
        {
            "id": activity_id,
            "name": name,
            "description": description,
            "sport_type": "Run",
            "type": "Run",
            "start_date": start_utc,
            "start_date_local": start_utc.replace("Z", ""),
            "timezone": "(GMT-05:00) America/New_York",
            "utc_offset": -14400.0,
            "distance": distance,
            "moving_time": 2400,
            "elapsed_time": 2500,
            "total_elevation_gain": 30.0,
            "average_speed": 3.3,
            "max_heartrate": 160,
        }
    )


class FakeClient:
    def __init__(self, activities: list[DetailedActivity]) -> None:
        self.activities = activities
        self.detail_calls: list[int] = []

    def get_activities(self, before=None, after=None, limit=None):
        items = sorted(
            (a for a in self.activities if after is None or a.start_date > after),
            key=lambda activity: activity.start_date,
        )
        return iter(items[:limit])

    def get_activity(self, activity_id, include_all_efforts=False):
        self.detail_calls.append(activity_id)
        return next(activity for activity in self.activities if activity.id == activity_id)


def _service(activities: list[DetailedActivity]) -> tuple[ActivityDataService, FakeClient]:
    client = FakeClient(activities)
    return ActivityDataService(auth=object(), client=client), client  # type: ignore[arg-type]


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


def _read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


class ArchiveSyncTests(unittest.TestCase):
    def test_empty_archive_backfills_history(self) -> None:
        activities = [
            _activity(1, "2026-11-09T12:00:00Z", name="Monday"),
            _activity(2, "2026-11-11T12:00:00Z", name="Wednesday"),
        ]
        svc, client = _service(activities)
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "activities.jsonl"
            result = sync_archive(svc, str(path), now=datetime(2026, 11, 11, tzinfo=timezone.utc))
            self.assertTrue(result.history_complete)
            self.assertIsNone(result.stop_reason)
            rows = _read_jsonl(path)
            self.assertEqual({row["id"] for row in rows}, {1, 2})
            self.assertIn(1, client.detail_calls)
            self.assertIn(2, client.detail_calls)

    def test_unchanged_activity_is_not_fetched_again(self) -> None:
        activity = _activity(7, "2026-11-11T12:00:00Z")
        svc, client = _service([activity])
        record = svc.activity_to_record(activity, fetch_detail=False)
        record.fetched_detail = True
        client.detail_calls.clear()
        now = datetime(2026, 11, 11, 18, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "activities.jsonl"
            _write_jsonl(path, [record.to_json_dict()])
            state = {
                "history_complete": True,
                "last_detail_refresh_at": (now - timedelta(hours=1)).isoformat(),
            }
            (Path(td) / "web_sync_state.json").write_text(json.dumps(state), encoding="utf-8")
            splits = SplitsService(str(Path(td) / "splits"))
            (Path(td) / "splits").mkdir()
            cached = Path(td) / "splits" / "7.json"
            cached.write_text("{}", encoding="utf-8")
            result = sync_archive(svc, str(path), splits=splits, now=now)
            self.assertEqual(client.detail_calls, [])
            self.assertEqual(result.added, 0)
            self.assertEqual(result.updated, 0)
            self.assertTrue(cached.exists())

    def test_edited_name_is_refetched_and_drops_cached_splits(self) -> None:
        activity = _activity(7, "2026-11-11T12:00:00Z", name="Renamed")
        svc, client = _service([activity])
        stored = svc.activity_to_record(
            _activity(7, "2026-11-11T12:00:00Z", name="Easy"), fetch_detail=False
        )
        stored.fetched_detail = True
        now = datetime(2026, 11, 11, 18, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "activities.jsonl"
            _write_jsonl(path, [stored.to_json_dict()])
            (Path(td) / "web_sync_state.json").write_text(
                json.dumps(
                    {
                        "history_complete": True,
                        "last_detail_refresh_at": now.isoformat(),
                    }
                ),
                encoding="utf-8",
            )
            splits_dir = Path(td) / "splits"
            splits_dir.mkdir()
            (splits_dir / "7.json").write_text("{}", encoding="utf-8")
            result = sync_archive(
                svc,
                str(path),
                splits=SplitsService(str(splits_dir)),
                now=now,
            )
            self.assertEqual(client.detail_calls, [7])
            self.assertEqual(result.updated, 1)
            self.assertEqual(_read_jsonl(path)[0]["name"], "Renamed")
            self.assertFalse((splits_dir / "7.json").exists())

    def test_detail_refresh_keeps_notes_when_strava_omits_the_description(self) -> None:
        activity = _activity(7, "2026-11-11T12:00:00Z", description=None)
        svc, client = _service([activity])
        stored = svc.activity_to_record(activity, fetch_detail=False)
        stored.fetched_detail = True
        stored.description = "kept from the archive"
        now = datetime(2026, 11, 11, 18, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "activities.jsonl"
            _write_jsonl(path, [stored.to_json_dict()])
            (Path(td) / "web_sync_state.json").write_text(
                json.dumps({"history_complete": True}),
                encoding="utf-8",
            )
            sync_archive(svc, str(path), now=now)
            self.assertEqual(client.detail_calls, [7])
            self.assertEqual(_read_jsonl(path)[0]["description"], "kept from the archive")

    def test_new_activity_in_the_lookback_is_added(self) -> None:
        old = _activity(1, "2026-11-10T12:00:00Z", name="Old")
        new = _activity(2, "2026-11-11T15:00:00Z", name="New")
        svc, client = _service([old, new])
        stored = svc.activity_to_record(old, fetch_detail=False)
        stored.fetched_detail = True
        client.detail_calls.clear()
        now = datetime(2026, 11, 11, 18, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "activities.jsonl"
            _write_jsonl(path, [stored.to_json_dict()])
            (Path(td) / "web_sync_state.json").write_text(
                json.dumps(
                    {
                        "history_complete": True,
                        "last_detail_refresh_at": now.isoformat(),
                    }
                ),
                encoding="utf-8",
            )
            result = sync_archive(svc, str(path), now=now)
            self.assertEqual(result.added, 1)
            self.assertEqual(client.detail_calls, [2])
            names = {row["id"]: row["name"] for row in _read_jsonl(path)}
            self.assertEqual(names[2], "New")
            self.assertEqual(names[1], "Old")


class CoordinatorTests(unittest.TestCase):
    def test_sync_does_not_call_strava_without_a_refresh_token(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            env_path = Path(td) / ".env"
            env_path.write_text("STRAVA_CLIENT_ID=123\nSTRAVA_CLIENT_SECRET=secret\n", encoding="utf-8")
            called: list[int] = []
            coordinator = SyncCoordinator(
                str(Path(td) / "activities.jsonl"),
                env_path=str(env_path),
                service_factory=lambda: called.append(1),  # type: ignore[return-value]
            )
            coordinator.sync_once()
            self.assertEqual(called, [])
            snapshot = coordinator.snapshot()
            self.assertEqual(snapshot["state"], "needs_auth")
            self.assertFalse(snapshot["connected"])


if __name__ == "__main__":
    unittest.main()
