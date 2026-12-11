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
        self.sample_count = 4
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
        for index in range(self.sample_count):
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
        dashboard = app.get("html")[0].proto.body
        self.assertIn('aria-label="VER telemetry"', dashboard)
        self.assertIn('aria-label="LEC telemetry"', dashboard)
        self.assertIn("<strong>Off</strong>", dashboard)

        key = "qual_2023_Bahrain Grand Prix_VER_1_LEC_1"
        scrubber = app.slider(key=f"{key}_scrubber")
        end = scrubber.max
        scrubber.set_value(20.0).run()
        dashboard = app.get("html")[0].proto.body
        self.assertIn("72%", dashboard)
        self.assertIn("<strong>On</strong>", dashboard)
        app.button(key=f"{key}_forward").click().run()
        self.assertEqual(app.slider(key=f"{key}_scrubber").value, end)
        app.button(key=f"{key}_rewind").click().run()
        self.assertEqual(app.slider(key=f"{key}_scrubber").value, 0.0)
        app.button(key=f"{key}_play").click().run()
        self.assertFalse(app.button(key=f"{key}_pause").disabled)
        app.button(key=f"{key}_pause").click().run()
        self.assertTrue(app.button(key=f"{key}_pause").disabled)
        self.assertFalse(app.exception, str(app.exception))

    def test_replay_can_pause_finish_and_restart(self):
        self.sample_count = 40
        for lap in self.laps:
            lap["lap_duration"] = 12.0
        app_path = Path(__file__).resolve().parents[1] / "app.py"
        app = AppTest.from_file(str(app_path)).run(timeout=10)
        app.selectbox(key="replay_session").set_value("R").run()
        dashboard = app.get("html")[0].proto.body
        self.assertIn('aria-label="VER telemetry"', dashboard)
        self.assertIn('aria-label="LEC telemetry"', dashboard)
        self.assertIn("70%", dashboard)
        self.assertIn("<strong>Off</strong>", dashboard)
        slider = app.slider(key="replay_scrubber")
        end = slider.max
        slider.set_value(10.0).run()

        app.button(key="replay_play").click().run()
        self.assertFalse(app.button(key="replay_pause").disabled)
        previous_distance = 10.0
        for _ in range(3):
            app.session_state["replay_scrubber"] = 0.0
            app.session_state["replay_started_at"] -= 1
            expected_start = app.session_state["replay_started_at"]
            app.run()
            self.assertEqual(app.session_state["replay_started_at"], expected_start)
            distance = app.session_state["replay_distance"]
            self.assertGreater(distance, previous_distance)
            self.assertFalse(app.slider)
            previous_distance = distance

        app.button(key="replay_forward").click().run()
        forward_distance = app.session_state["replay_distance"]
        self.assertGreater(forward_distance, previous_distance)
        app.button(key="replay_rewind").click().run()
        self.assertLess(app.session_state["replay_distance"], forward_distance)
        self.assertFalse(app.button(key="replay_pause").disabled)

        app.button(key="replay_pause").click().run()
        self.assertFalse(app.button(key="replay_play").disabled)
        paused_distance = app.slider(key="replay_scrubber").value
        app.run()
        self.assertEqual(app.slider(key="replay_scrubber").value, paused_distance)

        app.button(key="replay_play").click().run()
        app.session_state["replay_started_at"] -= 60
        app.run()
        self.assertEqual(app.slider(key="replay_scrubber").value, end)
        self.assertFalse(app.button(key="replay_play").disabled)
        self.assertIn("<strong>On</strong>", app.get("html")[0].proto.body)
        app.run()
        self.assertEqual(app.slider(key="replay_scrubber").value, end)

        app.button(key="replay_play").click().run()
        self.assertLess(app.session_state["replay_distance"], end)
        self.assertFalse(app.exception, str(app.exception))


if __name__ == "__main__":
    unittest.main()
