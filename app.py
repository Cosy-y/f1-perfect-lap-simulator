# app.py
import numpy as np
import streamlit as st
import plotly.graph_objects as go
from plotly.colors import qualitative
import pandas as pd
from data_loader import (
    get_qualifying_lap_choices,
    get_qualifying_lap_telemetry,
    load_qualifying_session,
    load_replay_telemetry,
)
from visualizer import lap_player_html

BRAKE_TELEMETRY_NOTE = "OpenF1 records whether the brake is pressed. Brake pressure is unavailable."


def show_lap_player(drivers, elapsed, max_distance, readout_channels=()):
    html = lap_player_html(drivers, elapsed, max_distance, readout_channels)
    if hasattr(st, "iframe"):
        st.iframe(html, alt="Interactive lap telemetry and track position")
    else:
        from streamlit.components.v1 import html as component_html

        component_html(html, height=720, scrolling=True)
    st.caption(BRAKE_TELEMETRY_NOTE)


def render_qualifying_comparison(session, year, gp):
    drivers = session["drivers"]
    if "name_acronym" not in drivers:
        st.error("Driver abbreviations are unavailable for this qualifying session.")
        return

    driver_codes = drivers["name_acronym"].dropna().astype(str).tolist()
    choices_by_driver = {
        driver: get_qualifying_lap_choices(session, driver)
        for driver in driver_codes
    }
    available_drivers = [
        driver for driver in driver_codes if choices_by_driver[driver]
    ]
    if not available_drivers:
        st.warning("No completed qualifying laps are available for this session.")
        return

    preferred_drivers = [
        driver for driver in ("VER", "LEC") if driver in available_drivers
    ]
    defaults = preferred_drivers or available_drivers[:2]
    selected_drivers = st.multiselect(
        "Drivers to compare",
        options=available_drivers,
        default=defaults,
        key=f"qual_drivers_{year}_{gp}",
    )
    if not selected_drivers:
        st.info("Select at least one driver to view telemetry.")
        return

    selected_laps = []
    lap_columns = st.columns(min(len(selected_drivers), 3))
    telemetry_cache = st.session_state.setdefault("qualifying_telemetry_cache", {})
    for index, driver in enumerate(selected_drivers):
        lap_choices = choices_by_driver[driver]
        labels = dict(lap_choices)
        with lap_columns[index % len(lap_columns)]:
            lap_index = st.selectbox(
                f"{driver} lap",
                options=list(labels),
                format_func=lambda value, labels=labels: labels[value],
                key=f"qual_lap_{year}_{gp}_{driver}",
            )
        telemetry_key = (year, gp, driver, int(lap_index))
        if telemetry_key not in telemetry_cache:
            telemetry_cache[telemetry_key] = get_qualifying_lap_telemetry(
                session,
                driver,
                lap_index,
            )
        lap, telemetry = telemetry_cache[telemetry_key]
        selected_laps.append({
            "driver": driver,
            "lap_number": int(lap["lap_number"]),
            "lap_time": pd.Timedelta(seconds=float(lap["lap_duration"])),
            "telemetry": telemetry,
        })

    channel_exclusions = {
        "Time", "SessionTime", "Date", "Source", "Driver", "DriverNumber", "Distance",
    }
    available_channels = []
    for selected_lap in selected_laps:
        telemetry = selected_lap["telemetry"]
        for channel in telemetry.columns:
            if channel in channel_exclusions or channel in available_channels:
                continue
            series = telemetry[channel]
            is_plot_channel = (
                channel == "Status"
                or pd.api.types.is_numeric_dtype(series)
                or pd.api.types.is_bool_dtype(series)
            )
            if is_plot_channel and series.notna().any():
                available_channels.append(channel)

    preferred_channels = [
        "Speed", "Throttle", "Brake", "nGear", "RPM", "DRS", "X", "Y", "Z",
    ]
    channel_labels = {
        "Speed": "Speed (km/h)",
        "Throttle": "Throttle / accelerator (%)",
        "Brake": "Brake",
        "nGear": "Gear",
        "RPM": "Engine RPM",
        "DRS": "DRS",
        "RelativeDistance": "Relative distance",
        "DistanceToDriverAhead": "Distance to car ahead",
    }
    available_channels.sort(
        key=lambda channel: (
            preferred_channels.index(channel)
            if channel in preferred_channels
            else len(preferred_channels)
        )
    )
    selected_channels = st.multiselect(
        "Telemetry channels to compare",
        options=available_channels,
        default=available_channels,
        key=f"qual_channels_{year}_{gp}_{hash(tuple(available_channels))}",
    )

    max_distance = min(
        float(selected_lap["telemetry"]["Distance"].max())
        for selected_lap in selected_laps
    )
    if max_distance <= 0:
        st.error("The selected laps do not contain usable distance telemetry.")
        return

    selection_key = "_".join(
        f"{selected_lap['driver']}_{selected_lap['lap_number']}"
        for selected_lap in selected_laps
    )
    reference = selected_laps[0]["telemetry"]
    elapsed = (reference["Time"] - reference["Time"].iloc[0]).dt.total_seconds().to_numpy()
    comparison_key = f"qual_{year}_{gp}_{selection_key}"
    st.subheader("Qualifying telemetry comparison (all recorded laps)")
    colors = qualitative.Plotly
    drivers = [
        (lap["driver"], colors[index % len(colors)], lap["telemetry"])
        for index, lap in enumerate(selected_laps)
    ]
    show_lap_player(drivers, elapsed, max_distance, available_channels)
    st.dataframe(
        pd.DataFrame([
            {
                "Driver": lap["driver"],
                "Lap": lap["lap_number"],
                "Lap time (s)": round(lap["lap_time"].total_seconds(), 3),
            }
            for lap in selected_laps
        ]),
        use_container_width=True,
    )

    chart_columns = st.columns(2)
    for channel_index, channel in enumerate(selected_channels):
        fig = go.Figure()
        for driver_index, selected_lap in enumerate(selected_laps):
            telemetry = selected_lap["telemetry"]
            if channel not in telemetry or not telemetry[channel].notna().any():
                continue
            fig.add_trace(go.Scatter(
                x=telemetry["Distance"],
                y=telemetry[channel],
                mode="lines",
                name=selected_lap["driver"],
                line=dict(color=colors[driver_index % len(colors)]),
            ))
        channel_label = channel_labels.get(channel, channel)
        fig.update_layout(
            title=channel_label,
            xaxis_title="Distance (m)",
            yaxis_title=channel_label,
            template="plotly_dark",
            height=340,
            margin=dict(l=10, r=10, t=40, b=10),
        )
        with chart_columns[channel_index % len(chart_columns)]:
            st.plotly_chart(
                fig,
                use_container_width=True,
                key=f"{comparison_key}_chart_{channel}",
            )

st.set_page_config(page_title="F1 Interactive Session Replay", page_icon="🏎️", layout="wide")

st.title("🏎️ F1 Interactive Lap Replay & Telemetry Inspector")
st.write(
    "Compare qualifying telemetry or replay fastest laps. Historical OpenF1 data "
    "is free from 2023 onward; qualifying laps are not split into Q1, Q2, and Q3."
)

# --- Sidebar Inputs ---
st.sidebar.header("Session Selector")
year_options = list(range(pd.Timestamp.now().year, 2022, -1))
year = st.sidebar.selectbox(
    "Select Year",
    year_options,
    index=len(year_options) - 1,
    key="replay_year",
)
gp = st.sidebar.text_input("Grand Prix", "Bahrain Grand Prix", key="replay_gp")
session_type = st.sidebar.selectbox("Session Type", ["Q", "R", "FP1", "FP2", "FP3"], key="replay_session")

if session_type == "Q":
    load_qualifying_clicked = st.sidebar.button(
        "Load Qualifying Session",
        key="init_qualifying",
    )
else:
    st.sidebar.subheader("Driver Comparison")
    col1, col2 = st.sidebar.columns(2)
    driver_1 = col1.text_input("Driver 1", "VER", key="replay_d1")
    driver_2 = col2.text_input("Driver 2", "LEC", key="replay_d2")
    load_clicked = st.sidebar.button("Initialize Replay Session", key="init_replay")

if session_type == "Q":
    requested_session = (year, gp.strip())
    if load_qualifying_clicked or "qualifying_session" not in st.session_state:
        with st.spinner("Loading qualifying laps and telemetry..."):
            try:
                previous_session_key = st.session_state.get("qualifying_session_key")
                st.session_state["qualifying_session"] = load_qualifying_session(
                    year,
                    gp.strip(),
                )
                if previous_session_key != requested_session:
                    st.session_state["qualifying_telemetry_cache"] = {}
                st.session_state["qualifying_session_key"] = requested_session
            except Exception as error:
                st.error(f"Qualifying session load failed: {error}")
                st.session_state["qualifying_session_key"] = None

    if st.session_state.get("qualifying_session_key") == requested_session:
        render_qualifying_comparison(
            st.session_state["qualifying_session"],
            year,
            gp.strip(),
        )
    else:
        st.info("Load the selected Grand Prix to choose drivers and qualifying laps.")
    st.stop()

if load_clicked or "replay_df" not in st.session_state:
    with st.spinner("Loading OpenF1 telemetry and track geometry..."):
        try:
            df = load_replay_telemetry(
                year,
                gp.strip(),
                session_type,
                driver_1.strip().upper(),
                driver_2.strip().upper(),
            )
            st.session_state["replay_df"] = df
            st.session_state["d1"] = driver_1.strip().upper()
            st.session_state["d2"] = driver_2.strip().upper()
            st.success("Replay session initialized successfully!")
        except Exception as e:
            st.error(f"Initialization error: {e}")

def show_replay(df, d1, d2):
    distances = df["Distance"].to_numpy()
    max_dist = float(distances[-1])
    if max_dist <= 0:
        st.warning("This replay has too little distance data for playback.")
        return

    # Estimate elapsed time along the distance grid using Driver 1's speed.
    speed = df[f"{d1}_Speed"].to_numpy() / 3.6
    segment_speed = np.maximum((speed[:-1] + speed[1:]) / 2, 1.0)
    elapsed = np.r_[0.0, np.cumsum(np.diff(distances) / segment_speed)]

    st.divider()
    st.subheader("📍 Lap Replay Scrubber")

    drivers = [
        (driver, color, df.rename(columns=lambda name: name.removeprefix(f"{driver}_")))
        for driver, color in ((d1, "#64e8fe"), (d2, "#ffb26e"))
    ]
    show_lap_player(drivers, elapsed, max_dist)


if "replay_df" in st.session_state:
    show_replay(
        st.session_state["replay_df"],
        st.session_state["d1"],
        st.session_state["d2"],
    )
