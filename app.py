# app.py
from time import monotonic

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
from visualizer import telemetry_dashboard_html

BRAKE_TELEMETRY_NOTE = "OpenF1 records whether the brake is pressed. Brake pressure is unavailable."
SEEK_SECONDS = 5


def show_lap_scrubber(key, distances, elapsed, max_distance, render, *render_args):
    state = st.session_state
    distance_key = f"{key}_distance"
    clock_key = f"{key}_started_at"
    slider_key = f"{key}_scrubber"
    end_time = float(np.interp(max_distance, distances, elapsed))
    if state.get("active_scrubber") != key:
        previous_key = state.get("active_scrubber")
        state.pop(f"{previous_key}_started_at", None)
        state.pop(f"{previous_key}_distance", None)
        state.pop(clock_key, None)
        state.active_scrubber = key
        state[distance_key] = 0.0

    def playback_time(now):
        started_at = state.get(clock_key)
        if started_at is None:
            return float(np.interp(state[distance_key], distances, elapsed))
        return now - started_at

    def seek_time(target, now, playing):
        target = float(np.clip(target, 0, end_time))
        state[distance_key] = (
            max_distance if target >= end_time else float(np.interp(target, elapsed, distances))
        )
        if playing and target < end_time:
            state[clock_key] = now - target
        else:
            state.pop(clock_key, None)

    def play():
        now = monotonic()
        current = playback_time(now)
        seek_time(0.0 if current >= end_time else current, now, playing=True)

    def pause():
        now = monotonic()
        seek_time(playback_time(now), now, playing=False)

    def jump(offset):
        now = monotonic()
        seek_time(playback_time(now) + offset, now, playing=clock_key in state)

    playing = clock_key in state
    rewind, play_column, pause_column, forward = st.columns(4)
    rewind.button(f"Rewind {SEEK_SECONDS} s", key=f"{key}_rewind", on_click=jump, args=(-SEEK_SECONDS,))
    play_column.button("Play", key=f"{key}_play", on_click=play, disabled=playing)
    pause_column.button("Pause", key=f"{key}_pause", on_click=pause, disabled=not playing)
    forward.button(f"Fast Forward {SEEK_SECONDS} s", key=f"{key}_forward", on_click=jump, args=(SEEK_SECONDS,))

    @st.fragment(run_every=0.25 if playing else None)
    def render_frame():
        if clock_key in state:
            current = playback_time(monotonic())
            if current >= end_time:
                seek_time(end_time, monotonic(), playing=False)
                st.rerun()
            state[distance_key] = float(np.interp(current, elapsed, distances))
            st.progress(state[distance_key] / max_distance, text="Lap playback")
            st.caption("Pause to scrub to a different point.")
        else:
            state[slider_key] = state[distance_key]

            def seek():
                if clock_key not in state:
                    state[distance_key] = state[slider_key]

            st.slider(
                "Scrub through lap distance (meters)",
                min_value=0.0,
                max_value=max_distance,
                step=1.0,
                key=slider_key,
                on_change=seek,
            )
        render(state[distance_key], *render_args)

    render_frame()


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
        st.session_state.pop("active_scrubber", None)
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
    show_lap_scrubber(
        comparison_key,
        reference["Distance"].to_numpy(),
        elapsed,
        max_distance,
        render_qualifying_frame,
        selected_laps,
        available_channels,
        selected_channels,
        channel_labels,
        comparison_key,
    )


def render_qualifying_frame(
    current_distance, selected_laps, available_channels, selected_channels, channel_labels, key
):
    colors = qualitative.Plotly
    driver_samples = []
    selected_summaries = []
    for index, selected_lap in enumerate(selected_laps):
        telemetry = selected_lap["telemetry"]
        current_index = (telemetry["Distance"] - current_distance).abs().idxmin()
        current_row = telemetry.loc[current_index]
        driver_samples.append((selected_lap["driver"], colors[index % len(colors)], current_row))
        summary = {
            "Driver": selected_lap["driver"],
            "Lap": selected_lap["lap_number"],
            "Lap time (s)": round(selected_lap["lap_time"].total_seconds(), 3),
        }
        for channel in available_channels:
            if channel in telemetry:
                summary[channel] = current_row[channel]
        selected_summaries.append(summary)

    st.html(telemetry_dashboard_html(driver_samples))
    st.caption(BRAKE_TELEMETRY_NOTE)
    st.dataframe(pd.DataFrame(selected_summaries), use_container_width=True)

    fig_map = go.Figure()
    for selected_lap, (driver, color, current_row) in zip(selected_laps, driver_samples):
        telemetry = selected_lap["telemetry"]
        if "X" not in telemetry or "Y" not in telemetry:
            continue
        fig_map.add_trace(go.Scatter(
            x=telemetry["X"],
            y=telemetry["Y"],
            mode="lines",
            name=driver,
            line=dict(color=color),
        ))
        fig_map.add_trace(go.Scatter(
            x=[current_row["X"]],
            y=[current_row["Y"]],
            mode="markers",
            name=f"{driver} position",
            marker=dict(size=11, color=color),
            showlegend=False,
        ))

    if fig_map.data:
        fig_map.update_layout(
            title="Track position",
            xaxis=dict(showgrid=False, zeroline=False, showticklabels=False),
            yaxis=dict(showgrid=False, zeroline=False, showticklabels=False, scaleanchor="x"),
            template="plotly_dark",
            height=500,
            margin=dict(l=10, r=10, t=40, b=10),
        )
        st.plotly_chart(fig_map, use_container_width=True)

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
        fig.add_vline(
            x=current_distance,
            line_width=1,
            line_dash="dash",
            line_color="white",
        )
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
                key=f"{key}_chart_{channel}",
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
        st.session_state.pop("active_scrubber", None)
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
            st.session_state.pop("active_scrubber", None)
            st.session_state.pop("replay_started_at", None)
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

    show_lap_scrubber("replay", distances, elapsed, max_dist, render_replay, df, d1, d2)


def render_replay(current_distance, df, d1, d2):
    current_row = df.iloc[(df["Distance"] - current_distance).abs().argmin()]

    driver_samples = [
        (
            driver,
            color,
            {
                channel: current_row.get(f"{driver}_{channel}")
                for channel in ("Throttle", "Brake", "nGear", "RPM", "Speed")
            },
        )
        for driver, color in ((d1, "#64e8fe"), (d2, "#ffb26e"))
    ]
    st.html(telemetry_dashboard_html(driver_samples))
    st.caption(f"Lap distance {current_row['Distance']:,.0f} m · {BRAKE_TELEMETRY_NOTE}")

    # --- Layout for Visualizations ---
    col_map, col_chart = st.columns(2)

    with col_map:
        st.markdown("### 🗺️ Live Track Position Replay")
        # Build interactive map with circuit outline + current car dots
        fig_map = go.Figure()

        # Faint background circuit outlines
        fig_map.add_trace(go.Scatter(x=df[f'{d1}_X'], y=df[f'{d1}_Y'], mode='lines', name=f'{d1} Line', line=dict(color='gray', width=2), hoverinfo='skip'))
        
        # Current active marker positions for both drivers
        fig_map.add_trace(go.Scatter(
            x=[current_row[f'{d1}_X']], y=[current_row[f'{d1}_Y']],
            mode='markers', name=f'{d1} Position',
            marker=dict(size=14, color='cyan')
        ))
        fig_map.add_trace(go.Scatter(
            x=[current_row[f'{d2}_X']], y=[current_row[f'{d2}_Y']],
            mode='markers', name=f'{d2} Position',
            marker=dict(size=14, color='orange')
        ))

        fig_map.update_layout(
            xaxis=dict(showgrid=False, zeroline=False, showticklabels=False),
            yaxis=dict(showgrid=False, zeroline=False, showticklabels=False),
            template="plotly_dark",
            height=450,
            margin=dict(l=10, r=10, t=10, b=10)
        )
        st.plotly_chart(fig_map, use_container_width=True)

    with col_chart:
        st.markdown("### 📈 Synchronized Speed Trace")
        # Build Speed Trace with a vertical indicator line showing current scrubber location
        fig_speed = go.Figure()

        fig_speed.add_trace(go.Scatter(x=df['Distance'], y=df[f'{d1}_Speed'], mode='lines', name=f'{d1}', line=dict(color='cyan')))
        fig_speed.add_trace(go.Scatter(x=df['Distance'], y=df[f'{d2}_Speed'], mode='lines', name=f'{d2}', line=dict(color='orange', dash='dash')))

        # Vertical line for current scrubber position
        fig_speed.add_vline(x=current_row['Distance'], line_width=2, line_dash="dash", line_color="white")

        fig_speed.update_layout(
            xaxis_title="Distance (m)",
            yaxis_title="Speed (km/h)",
            template="plotly_dark",
            height=450,
            margin=dict(l=10, r=10, t=10, b=10),
            legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1)
        )
        st.plotly_chart(fig_speed, use_container_width=True)


if "replay_df" in st.session_state:
    show_replay(
        st.session_state["replay_df"],
        st.session_state["d1"],
        st.session_state["d2"],
    )
