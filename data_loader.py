import json
import re
import threading
import time
import unicodedata
from functools import lru_cache
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import numpy as np
import pandas as pd


OPENF1_API_BASE = "https://api.openf1.org/v1"
_REQUEST_INTERVAL_SECONDS = 0.4
_REQUEST_LOCK = threading.Lock()
_LAST_REQUEST_TIME = 0.0
_SESSION_NAMES = {
    "Q": "Qualifying",
    "R": "Race",
    "FP1": "Practice 1",
    "FP2": "Practice 2",
    "FP3": "Practice 3",
}


@lru_cache(maxsize=256)
def _get_openf1_records(endpoint, parameters):
    global _LAST_REQUEST_TIME

    url = f"{OPENF1_API_BASE}/{endpoint}?{urlencode(parameters)}"
    request = Request(url, headers={"User-Agent": "F1PerfectLapSimulator/1.0"})
    try:
        with _REQUEST_LOCK:
            elapsed = time.monotonic() - _LAST_REQUEST_TIME
            if elapsed < _REQUEST_INTERVAL_SECONDS:
                time.sleep(_REQUEST_INTERVAL_SECONDS - elapsed)
            _LAST_REQUEST_TIME = time.monotonic()
            with urlopen(request, timeout=30) as response:
                response_body = response.read()
    except HTTPError as error:
        if error.code == 429:
            raise RuntimeError(
                "OpenF1's free API rate limit was reached. Wait briefly and try again."
            ) from error
        raise RuntimeError(
            f"OpenF1 request for {endpoint} failed with HTTP {error.code}."
        ) from error
    except URLError as error:
        raise RuntimeError(
            f"Could not reach OpenF1 while requesting {endpoint}: {error.reason}"
        ) from error

    try:
        records = json.loads(response_body)
    except json.JSONDecodeError as error:
        raise RuntimeError(f"OpenF1 returned invalid JSON for {endpoint}.") from error

    if not isinstance(records, list):
        raise RuntimeError(f"OpenF1 returned an unexpected response for {endpoint}.")
    return tuple(records)


def _fetch_dataframe(endpoint, **parameters):
    query = tuple(sorted((key, str(value)) for key, value in parameters.items()))
    return pd.DataFrame(_get_openf1_records(endpoint, query))


def _normalize_meeting_name(value):
    normalized = unicodedata.normalize("NFKD", str(value))
    normalized = normalized.encode("ascii", "ignore").decode("ascii").casefold()
    normalized = re.sub(r"\bgrand\s*prix\b|\bgp\b", " ", normalized)
    return re.sub(r"[^a-z0-9]", "", normalized)


@lru_cache(maxsize=32)
def _get_meeting(year, grand_prix):
    requested_name = _normalize_meeting_name(grand_prix)
    if not requested_name:
        raise ValueError("Enter a Grand Prix name.")

    meetings = _get_openf1_records("meetings", (("year", str(year)),))
    title_matches = []
    location_matches = []
    partial_matches = []
    title_fields = ("meeting_name", "meeting_official_name")
    location_fields = ("country_name", "circuit_short_name", "location")
    for meeting in meetings:
        normalized_titles = [
            _normalize_meeting_name(meeting.get(field, ""))
            for field in title_fields
        ]
        normalized_locations = [
            _normalize_meeting_name(meeting.get(field, ""))
            for field in location_fields
        ]
        if requested_name in normalized_titles:
            title_matches.append(meeting)
        elif requested_name in normalized_locations:
            location_matches.append(meeting)
        elif any(
            len(requested_name) >= 4
            and (requested_name in name or name in requested_name)
            for name in normalized_titles + normalized_locations
            if name
        ):
            partial_matches.append(meeting)

    matches = title_matches or location_matches or partial_matches
    if not matches:
        raise ValueError(
            f"No OpenF1 meeting matched '{grand_prix}' in {year}. "
            "Historical data is available from the 2023 season onward."
        )
    if len(matches) > 1:
        raise ValueError(
            f"'{grand_prix}' matched multiple meetings in {year}; "
            "enter the country or circuit name to narrow it down."
        )
    return matches[0]


@lru_cache(maxsize=64)
def _get_session(year, grand_prix, session_type):
    if int(year) < 2023:
        raise ValueError("OpenF1 historical data is available from the 2023 season onward.")
    if session_type not in _SESSION_NAMES:
        raise ValueError(f"Unsupported session type: {session_type}")

    meeting = _get_meeting(int(year), grand_prix)
    sessions = _get_openf1_records(
        "sessions",
        (
            ("meeting_key", str(meeting["meeting_key"])),
            ("session_name", _SESSION_NAMES[session_type]),
        ),
    )
    if not sessions:
        raise ValueError(
            f"No {_SESSION_NAMES[session_type]} session was found for "
            f"{grand_prix} in {year}."
        )
    return sessions[0]


@lru_cache(maxsize=8)
def load_qualifying_session(year, gp):
    session = _get_session(int(year), gp, "Q")
    session_key = int(session["session_key"])
    drivers = _fetch_dataframe("drivers", session_key=session_key)
    laps = _fetch_dataframe("laps", session_key=session_key)

    if drivers.empty:
        raise RuntimeError("OpenF1 returned no drivers for this qualifying session.")
    if laps.empty:
        raise RuntimeError("OpenF1 returned no qualifying laps for this session.")
    return {
        "session": session,
        "drivers": drivers,
        "laps": laps,
    }


def _get_driver(session, driver_code):
    drivers = session["drivers"]
    if "name_acronym" not in drivers:
        raise RuntimeError("OpenF1 did not provide driver abbreviations.")

    matches = drivers[
        drivers["name_acronym"].astype(str).str.upper() == driver_code.upper()
    ]
    if matches.empty:
        raise ValueError(f"Driver {driver_code} is not available in this session.")
    return matches.iloc[0]


def _get_driver_laps(session, driver_code):
    driver = _get_driver(session, driver_code)
    laps = session["laps"]
    driver_laps = laps[laps["driver_number"] == driver["driver_number"]].copy()
    if driver_laps.empty:
        return driver, driver_laps

    driver_laps["lap_duration"] = pd.to_numeric(
        driver_laps["lap_duration"], errors="coerce"
    )
    valid_laps = (
        driver_laps["lap_duration"].notna()
        & (driver_laps["lap_duration"] > 0)
        & driver_laps["date_start"].notna()
    )
    if "is_pit_out_lap" in driver_laps:
        valid_laps &= ~driver_laps["is_pit_out_lap"].fillna(False).astype(bool)
    return driver, driver_laps[valid_laps].sort_values("lap_number")


def get_qualifying_lap_choices(session, driver_code):
    _, driver_laps = _get_driver_laps(session, driver_code)
    choices = []
    for _, lap in driver_laps.iterrows():
        lap_number = int(lap["lap_number"])
        choices.append(
            (lap_number, f"Lap {lap_number} - {lap['lap_duration']:.3f}s")
        )
    return choices


@lru_cache(maxsize=128)
def _load_lap_telemetry(session_key, driver_number, date_start, lap_duration):
    start = pd.Timestamp(date_start)
    end = start + pd.to_timedelta(lap_duration, unit="s")
    start_text = start.isoformat()
    end_text = end.isoformat()
    filters = (
        ("session_key", str(session_key)),
        ("driver_number", str(driver_number)),
        ("date>", start_text),
        ("date<", end_text),
    )
    car_data = pd.DataFrame(_get_openf1_records("car_data", filters))
    location = pd.DataFrame(_get_openf1_records("location", filters))

    if car_data.empty:
        raise ValueError(
            f"No car telemetry was returned for driver {driver_number} on this lap."
        )
    if location.empty or not {"x", "y"}.issubset(location.columns):
        raise ValueError(
            f"No track-position telemetry was returned for driver {driver_number}."
        )

    car_data["date"] = pd.to_datetime(car_data["date"], utc=True, format="mixed")
    location["date"] = pd.to_datetime(location["date"], utc=True, format="mixed")
    location_columns = ["date", "x", "y"]
    if "z" in location:
        location_columns.append("z")
    merged = pd.merge_asof(
        car_data.sort_values("date"),
        location[location_columns].sort_values("date"),
        on="date",
        direction="nearest",
        tolerance=pd.Timedelta(seconds=1),
    ).dropna(subset=["x", "y"])
    if merged.empty:
        raise ValueError(
            f"Car and track-position data could not be aligned for driver {driver_number}."
        )

    merged = merged.rename(
        columns={
            "date": "Time",
            "speed": "Speed",
            "throttle": "Throttle",
            "brake": "Brake",
            "n_gear": "nGear",
            "rpm": "RPM",
            "drs": "DRS",
            "x": "X",
            "y": "Y",
            "z": "Z",
        }
    )
    x = pd.to_numeric(merged["X"], errors="coerce")
    y = pd.to_numeric(merged["Y"], errors="coerce")
    speed = pd.to_numeric(merged["Speed"], errors="coerce")
    merged["X"] = x
    merged["Y"] = y
    merged["Speed"] = speed
    merged = merged.dropna(subset=["X", "Y", "Speed"]).reset_index(drop=True)

    coordinate_steps = np.sqrt(
        merged["X"].diff().fillna(0) ** 2 + merged["Y"].diff().fillna(0) ** 2
    )
    elapsed_seconds = merged["Time"].diff().dt.total_seconds().fillna(0).clip(lower=0)
    speed_meters_per_second = merged["Speed"] / 3.6
    expected_steps = (
        (speed_meters_per_second + speed_meters_per_second.shift().fillna(
            speed_meters_per_second.iloc[0]
        )) / 2
    ) * elapsed_seconds
    coordinate_scale = (
        coordinate_steps[expected_steps > 0] / expected_steps[expected_steps > 0]
    ).replace([np.inf, -np.inf], np.nan).median()
    if pd.notna(coordinate_scale) and coordinate_scale > 0:
        position_outliers = (
            coordinate_steps / expected_steps.replace(0, np.nan)
        ) > max(coordinate_scale * 5, coordinate_scale + 5)
        merged.loc[position_outliers, ["X", "Y"]] = np.nan
        merged[["X", "Y"]] = merged[["X", "Y"]].interpolate(
            limit_direction="both"
        )

    previous_speed = speed_meters_per_second.shift().fillna(
        speed_meters_per_second.iloc[0]
    )
    merged["Distance"] = (
        (speed_meters_per_second + previous_speed)
        / 2
        * elapsed_seconds
    ).cumsum()
    merged = merged.drop_duplicates(subset="Distance").reset_index(drop=True)
    if len(merged) < 2 or float(merged["Distance"].max()) <= 0:
        raise ValueError(
            f"Track-position telemetry is insufficient for driver {driver_number}."
        )
    return merged


def get_qualifying_lap_telemetry(session, driver_code, lap_number):
    driver, driver_laps = _get_driver_laps(session, driver_code)
    selected = driver_laps[driver_laps["lap_number"] == int(lap_number)]
    if selected.empty:
        raise ValueError(f"Lap {lap_number} is not available for {driver_code}.")

    lap = selected.iloc[0]
    telemetry = _load_lap_telemetry(
        int(session["session"]["session_key"]),
        int(driver["driver_number"]),
        str(lap["date_start"]),
        float(lap["lap_duration"]),
    )
    return lap, telemetry.copy()


def _get_fastest_lap(session, laps, driver_code):
    driver, driver_laps = _get_driver_laps(
        {"drivers": session["drivers"], "laps": laps}, driver_code
    )
    if driver_laps.empty:
        raise ValueError(f"No completed laps are available for {driver_code}.")
    lap = driver_laps.loc[driver_laps["lap_duration"].idxmin()]
    return driver, lap


def _interpolate_lap(telemetry, distance_grid, driver_code):
    distances = telemetry["Distance"].to_numpy()
    replay = {
        f"{driver_code}_Speed": np.interp(
            distance_grid, distances, telemetry["Speed"]
        ),
        f"{driver_code}_X": np.interp(
            distance_grid, distances, telemetry["X"]
        ),
        f"{driver_code}_Y": np.interp(
            distance_grid, distances, telemetry["Y"]
        ),
    }
    # Use the nearest recorded inputs so the grid never invents pedal or gear values.
    right = np.searchsorted(distances, distance_grid).clip(1, len(distances) - 1)
    left = right - 1
    nearest = np.where(
        distance_grid - distances[left] <= distances[right] - distance_grid,
        left,
        right,
    )
    for channel in ("Throttle", "Brake", "nGear", "RPM"):
        if channel in telemetry:
            values = pd.to_numeric(telemetry[channel], errors="coerce").to_numpy()
            replay[f"{driver_code}_{channel}"] = values[nearest]
    return replay


@lru_cache(maxsize=8)
def load_replay_telemetry(year, gp, session_type, driver_1_code, driver_2_code):
    session = _get_session(int(year), gp, session_type)
    session_key = int(session["session_key"])
    drivers = _fetch_dataframe("drivers", session_key=session_key)
    laps = _fetch_dataframe("laps", session_key=session_key)
    if drivers.empty or laps.empty:
        raise RuntimeError("OpenF1 returned no drivers or laps for this session.")

    session_data = {"session": session, "drivers": drivers}
    driver_1, lap_1 = _get_fastest_lap(session_data, laps, driver_1_code)
    driver_2, lap_2 = _get_fastest_lap(session_data, laps, driver_2_code)
    telemetry_1 = _load_lap_telemetry(
        session_key,
        int(driver_1["driver_number"]),
        str(lap_1["date_start"]),
        float(lap_1["lap_duration"]),
    )
    telemetry_2 = _load_lap_telemetry(
        session_key,
        int(driver_2["driver_number"]),
        str(lap_2["date_start"]),
        float(lap_2["lap_duration"]),
    )

    max_distance = min(
        float(telemetry_1["Distance"].max()),
        float(telemetry_2["Distance"].max()),
    )
    if max_distance <= 0:
        raise ValueError("The selected drivers do not have usable lap distances.")
    distance_grid = np.arange(0, max_distance, 10)
    replay_data = {"Distance": distance_grid}
    replay_data.update(_interpolate_lap(telemetry_1, distance_grid, driver_1_code))
    replay_data.update(_interpolate_lap(telemetry_2, distance_grid, driver_2_code))
    return pd.DataFrame(replay_data)
