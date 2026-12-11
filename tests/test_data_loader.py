import json
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd
from streamlit.testing.v1 import AppTest

import data_loader


class OpenF1LoaderTests(unittest.TestCase):
    def setUp(self):
        data_loader._get_meeting.cache_clear()
        data_loader._get_session.cache_clear()
        data_loader._load_lap_telemetry.cache_clear()
        data_loader.load_qualifying_session.cache_clear()
        data_loader.load_replay_telemetry.cache_clear()

        self.start = pd.Timestamp("2023-03-04T15:00:00+00:00")
        self.meeting = {
            "meeting_key": 1,
            "meeting_name": "Bahrain Grand Prix",
            "country_name": "Bahrain",
        }
        self.qualifying = {
            "session_key": 10,
            "meeting_key": 1,
            "session_name": "Qualifying",
        }
        self.race = {
            "session_key": 11,
            "meeting_key": 1,
            "session_name": "Race",
        }
        self.drivers = [
            {"driver_number": 1, "name_acronym": "VER"},
            {"driver_number": 16, "name_acronym": "LEC"},
        ]
        self.laps = [
            {
                "driver_number": number,
                "lap_number": 1,
                "date_start": self.start.isoformat(),
                "lap_duration": 1.0,
                "is_pit_out_lap": False,
            }
            for number in (1, 16)
        ]
        self.openf1_mock = patch(
            "data_loader._get_openf1_records",
            side_effect=self.get_records,
        )
        self.openf1_api = self.openf1_mock.start()
        self.addCleanup(self.openf1_mock.stop)

    def tearDown(self):
        data_loader._get_meeting.cache_clear()
        data_loader._get_session.cache_clear()
        data_loader._load_lap_telemetry.cache_clear()
        data_loader.load_qualifying_session.cache_clear()
        data_loader.load_replay_telemetry.cache_clear()

    def get_records(self, endpoint, parameters):
        params = dict(parameters)
        if endpoint == "meetings":
            return (self.meeting,)
        if endpoint == "sessions":
            session = self.race if params.get("session_name") == "Race" else self.qualifying
            return (session,)
        if endpoint == "drivers":
            return tuple(self.drivers)
        if endpoint == "laps":
            return tuple(self.laps)

        records = []
        for index in range(4):
            date = (self.start + pd.Timedelta(seconds=index * 0.3)).isoformat()
            if endpoint == "car_data":
                records.append({
                    "date": date,
                    "speed": 100 + index,
                    "throttle": 70 + index,
                    "brake": 100 if index >= 2 else 0,
                    "n_gear": 5 if index >= 2 else 4,
                    "rpm": 9000 + index,
                    "drs": 0,
                })
            elif endpoint == "location":
                records.append({
                    "date": date,
                    "x": index * 30,
                    "y": index * 10,
                    "z": 0,
                })
        return tuple(records)

    def test_loads_qualifying_laps_and_telemetry(self):
        session = data_loader.load_qualifying_session(2023, "Bahrain Grand Prix")

        self.assertEqual(
            data_loader.get_qualifying_lap_choices(session, "VER"),
            [(1, "Lap 1 - 1.000s")],
        )
        lap, telemetry = data_loader.get_qualifying_lap_telemetry(session, "VER", 1)

        self.assertEqual(lap["lap_number"], 1)
        self.assertGreater(telemetry["Distance"].iloc[-1], 0)
        self.assertIn("Throttle", telemetry)
        self.assertIn("X", telemetry)
        _, car_filters = next(
            call.args
            for call in self.openf1_api.call_args_list
            if call.args[0] == "car_data"
        )
        self.assertIn("date>", dict(car_filters))
        self.assertIn("date<", dict(car_filters))

    def test_builds_replay_comparison_from_fastest_laps(self):
        replay = data_loader.load_replay_telemetry(
            2023,
            "Bahrain Grand Prix",
            "R",
            "VER",
            "LEC",
        )

        self.assertTrue({
            "Distance",
            "VER_Speed",
            "VER_X",
            "LEC_Speed",
            "LEC_Y",
        }.issubset(replay.columns))
        self.assertEqual(replay["VER_Throttle"].iloc[0], 70)
        self.assertEqual(replay["VER_RPM"].iloc[0], 9000)
        self.assertEqual(replay["VER_Brake"].tolist(), [0, 0, 100])
        self.assertEqual(replay["VER_nGear"].tolist(), [4, 4, 5])

    def test_rejects_years_without_openf1_historical_data(self):
        with self.assertRaisesRegex(ValueError, "2023 season onward"):
            data_loader.load_qualifying_session(2022, "Bahrain Grand Prix")

    def test_qualifying_app_renders_all_laps(self):
        app_path = Path(__file__).resolve().parents[1] / "app.py"
        app = AppTest.from_file(str(app_path)).run(timeout=10)

        self.assertFalse(app.exception, str(app.exception))
        self.assertTrue(
            any("all recorded laps" in item.value for item in app.subheader)
        )
        self.assertEqual(len(app.dataframe), 1)
        player = app.get("iframe")[0].proto.srcdoc
        self.assertIn('aria-label="VER telemetry"', player)
        self.assertIn('aria-label="LEC telemetry"', player)
        self.assertIn('id="scrubber"', player)
        self.assertIn('"Throttle": [70, 71, 72, 73]', player)
        self.assertIn('"Brake": [0, 0, 100, 100]', player)

    def test_race_and_practice_use_browser_playback(self):
        app_path = Path(__file__).resolve().parents[1] / "app.py"
        for session in ("R", "FP1"):
            with self.subTest(session=session):
                app = AppTest.from_file(str(app_path)).run(timeout=10)
                app.selectbox(key="replay_session").set_value(session).run()
                self.assertFalse(app.exception, str(app.exception))
                player = app.get("iframe")[0].proto.srcdoc
                self.assertIn('aria-label="VER telemetry"', player)
                self.assertIn('aria-label="LEC telemetry"', player)
                self.assertIn('id="play"', player)
                self.assertIn('id="pause"', player)
                self.assertIn('id="forward"', player)
                self.assertIn('id="rewind"', player)
                payload, _, _ = player.split('id="lap-data">', 1)[1].partition("</script>")
                self.assertEqual(json.loads(payload)["drivers"][0]["samples"]["Distance"], [0, 10, 20])


if __name__ == "__main__":
    unittest.main()
