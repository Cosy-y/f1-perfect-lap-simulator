# data_loader.py
import os
import pandas as pd
import numpy as np
import fastf1
from functools import lru_cache

# Create cache directory if it doesn't exist
os.makedirs('f1_cache', exist_ok=True)

# Enable cache to speed up repeated runs
fastf1.Cache.enable_cache('f1_cache')

@lru_cache(maxsize=8)
def load_qualifying_session(year, gp):
    session = fastf1.get_session(year, gp, "Q")
    session.load(telemetry=True, laps=True, weather=False, messages=False)

    try:
        qualifying_phases = session.laps.split_qualifying_sessions()
    except fastf1.exceptions.DataNotLoadedError as error:
        raise RuntimeError(
            "FastF1 could not load qualifying lap and session-status data. "
            "Check the F1_USERNAME and F1_PASSWORD Streamlit secrets and "
            "F1 timing service access."
        ) from error

    has_qualifying_laps = any(
        phase_laps is not None and not phase_laps.empty
        for phase_laps in qualifying_phases
    )
    if not has_qualifying_laps:
        raise RuntimeError(
            f"FastF1 returned no qualifying laps for {year} {gp}."
        )

    return session


def get_qualifying_phase_laps(session, phase):
    phase_index = {"Q1": 0, "Q2": 1, "Q3": 2}.get(phase)
    if phase_index is None:
        raise ValueError(f"Unsupported qualifying phase: {phase}")

    return session.laps.split_qualifying_sessions()[phase_index]


def get_qualifying_lap_choices(phase_laps, driver_code):
    if phase_laps is None:
        return []

    driver_laps = phase_laps.pick_driver(driver_code)
    driver_laps = driver_laps[driver_laps["LapTime"].notna()]
    choices = []
    for lap_index, lap in driver_laps.iterlaps():
        lap_number = lap["LapNumber"]
        if pd.isna(lap_number):
            continue

        lap_time = lap["LapTime"].total_seconds()
        deleted = lap.get("Deleted", False)
        deleted_label = " (deleted)" if pd.notna(deleted) and deleted else ""
        choices.append(
            (
                int(lap_index),
                f"Lap {int(lap_number)} - {lap_time:.3f}s{deleted_label}",
            )
        )
    return choices


def get_qualifying_lap_telemetry(phase_laps, lap_index):
    lap = phase_laps.loc[lap_index]
    telemetry = lap.get_telemetry()
    if telemetry.empty or "Distance" not in telemetry:
        raise ValueError(f"No telemetry is available for lap {lap_index}.")
    telemetry = telemetry.sort_values("Distance").reset_index(drop=True)
    return lap, telemetry


@lru_cache(maxsize=8)
def load_replay_telemetry(year, gp, session_type, driver_1_code, driver_2_code):
    print(f"Loading replay data for {year} {gp} ({session_type})...")
    session = fastf1.get_session(year, gp, session_type)
    session.load(telemetry=True, laps=True, weather=False, messages=False)

    d1_lap = session.laps.pick_driver(driver_1_code).pick_fastest()
    d2_lap = session.laps.pick_driver(driver_2_code).pick_fastest()

    d1_tel = d1_lap.get_telemetry()
    d2_tel = d2_lap.get_telemetry()

    max_distance = min(d1_tel['Distance'].max(), d2_tel['Distance'].max())
    distance_grid = np.arange(0, max_distance, 10)  # 10-meter intervals for smooth scrubbing

    # Interpolate Speed and Spatial X, Y coordinates
    d1_speed = np.interp(distance_grid, d1_tel['Distance'], d1_tel['Speed'])
    d1_x = np.interp(distance_grid, d1_tel['Distance'], d1_tel['X'])
    d1_y = np.interp(distance_grid, d1_tel['Distance'], d1_tel['Y'])

    d2_speed = np.interp(distance_grid, d2_tel['Distance'], d2_tel['Speed'])
    d2_x = np.interp(distance_grid, d2_tel['Distance'], d2_x_arr := d2_tel['X']) # standard interpolation mapping
    d2_y = np.interp(distance_grid, d2_tel['Distance'], d2_tel['Y'])

    replay_df = pd.DataFrame({
        'Distance': distance_grid,
        f'{driver_1_code}_Speed': d1_speed,
        f'{driver_1_code}_X': d1_x,
        f'{driver_1_code}_Y': d1_y,
        f'{driver_2_code}_Speed': d2_speed,
        f'{driver_2_code}_X': d2_x,
        f'{driver_2_code}_Y': d2_y,
    })

    return replay_df, d1_lap, d2_lap, session
