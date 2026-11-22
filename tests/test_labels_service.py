"""Race / workout name heuristics and label persistence."""

import tempfile
import unittest
from pathlib import Path

from strava_data.labels_service import (
    LabelsService,
    infer_race_distance_m,
    looks_like_race,
    looks_like_workout,
)


class LabelsServiceTests(unittest.TestCase):
    def test_name_heuristics(self) -> None:
        self.assertTrue(looks_like_race("Great Race 10k"))
        self.assertTrue(looks_like_race("Fall Half Marathon"))
        self.assertFalse(looks_like_race("Easy Shakeout"))
        self.assertTrue(looks_like_workout("Threshold repeats"))
        self.assertEqual(infer_race_distance_m("City 5k"), 5000.0)
        self.assertEqual(infer_race_distance_m("Mystery Race", 10050.0), 10050.0)

    def test_confirm_and_reject_persist(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            service = LabelsService(str(Path(td) / "labels.json"))
            row = {
                "id": 10,
                "name": "Park 10k",
                "sport_type": "Run",
                "distance_m": 10020,
                "moving_time_s": 2400,
            }
            suggested = service.annotate(row)
            self.assertEqual(suggested["race_status"], "suggested_race")
            service.set_label(10, kind="race", distance_m=10000)
            confirmed = service.annotate(row)
            self.assertEqual(confirmed["race_status"], "race")
            self.assertEqual(confirmed["race_distance_m"], 10000.0)
            races = service.confirmed_races([row])
            self.assertEqual(len(races), 1)
            service.set_label(10, kind="not_race")
            rejected = service.annotate(row)
            self.assertEqual(rejected["race_status"], "not_race")
            self.assertEqual(service.confirmed_races([row]), [])

    def test_workout_label_overrides_name_heuristic(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            service = LabelsService(str(Path(td) / "labels.json"))
            easy = {"id": 3, "name": "Easy miles", "sport_type": "Run"}
            workout = {"id": 4, "name": "Threshold repeats", "sport_type": "Run"}
            self.assertFalse(service.annotate(easy)["is_workout"])
            self.assertEqual(service.annotate(workout)["workout_status"], "suggested_workout")
            service.set_label(3, workout=True)
            service.set_label(4, workout=False)
            self.assertTrue(service.annotate(easy)["is_workout"])
            self.assertEqual(service.annotate(easy)["workout_status"], "workout")
            self.assertFalse(service.annotate(workout)["is_workout"])
            self.assertEqual(service.annotate(workout)["workout_status"], "not_workout")


if __name__ == "__main__":
    unittest.main()
