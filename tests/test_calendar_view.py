"""Monday-Sunday month grids from archived activities (no Strava API)."""

import unittest

from strava_data.calendar_view import archive_span, build_month


def _row(
    activity_id: int,
    local: str,
    *,
    name: str = "Easy",
    description: str = "felt smooth",
    miles: float = 6.2,
    sport: str = "Run",
) -> dict:
    return {
        "id": activity_id,
        "name": name,
        "description": description,
        "sport_type": sport,
        "type": sport,
        "start_date": local + "+00:00" if not local.endswith("Z") else local,
        "start_date_local": local,
        "distance_mi": miles,
        "moving_time_s": 3000,
        "average_pace_min_per_mi": 8.1,
        "average_heartrate": 142,
        "strava_activity_url": f"https://www.strava.com/activities/{activity_id}",
    }


class CalendarViewTests(unittest.TestCase):
    def test_november_2026_weeks_start_on_monday(self) -> None:
        # 11 Nov 2026 is a Wednesday, so the grid opens on Monday 26 Oct.
        month = build_month([_row(1, "2026-11-11T07:15:00")], 2026, 11)
        self.assertEqual(month["weeks"][0]["week_start"], "2026-10-26")
        self.assertEqual(
            [day["date"] for day in month["weeks"][0]["days"]],
            [
                "2026-10-26",
                "2026-10-27",
                "2026-10-28",
                "2026-10-29",
                "2026-10-30",
                "2026-10-31",
                "2026-11-01",
            ],
        )
        self.assertFalse(month["weeks"][0]["days"][0]["in_month"])
        self.assertTrue(month["weeks"][0]["days"][6]["in_month"])
        self.assertEqual(month["weeks"][-1]["days"][-1]["date"], "2026-12-06")

    def test_december_grid_includes_the_leading_monday(self) -> None:
        month = build_month([], 2026, 12)
        self.assertEqual(month["weeks"][0]["week_start"], "2026-11-30")
        self.assertEqual(month["weeks"][0]["days"][0]["date"], "2026-11-30")
        self.assertFalse(month["weeks"][0]["days"][0]["in_month"])
        self.assertTrue(month["weeks"][0]["days"][1]["in_month"])

    def test_day_carries_training_mileage_and_notes(self) -> None:
        rows = [
            _row(2, "2026-11-10T18:00:00", name="Strides", description="quick", miles=3),
            _row(1, "2026-11-10T06:30:00", name="Easy", description="kept it honest", miles=6.2),
            _row(3, "2026-10-31T09:00:00", name="Shakeout", description="travel day", miles=4),
        ]
        month = build_month(rows, 2026, 11)
        saturday = month["weeks"][0]["days"][5]
        self.assertEqual(saturday["date"], "2026-10-31")
        self.assertEqual(saturday["activities"][0]["name"], "Shakeout")
        self.assertFalse(saturday["in_month"])

        tuesday = month["weeks"][2]["days"][1]
        self.assertEqual(tuesday["date"], "2026-11-10")
        self.assertEqual([item["name"] for item in tuesday["activities"]], ["Easy", "Strides"])
        self.assertEqual(tuesday["activities"][0]["description"], "kept it honest")
        self.assertAlmostEqual(tuesday["total_miles"], 9.2)
        self.assertAlmostEqual(month["weeks"][2]["total_miles"], 9.2)

    def test_archive_span_uses_local_dates(self) -> None:
        earliest, latest = archive_span(
            [
                _row(1, "2026-11-11T07:15:00"),
                _row(2, "2024-03-02T06:00:00"),
            ]
        )
        self.assertEqual(earliest, "2024-03-02")
        self.assertEqual(latest, "2026-11-11")
        self.assertEqual(archive_span([]), (None, None))

    def test_rejects_a_bad_month(self) -> None:
        with self.assertRaises(ValueError):
            build_month([], 2026, 13)


if __name__ == "__main__":
    unittest.main()
