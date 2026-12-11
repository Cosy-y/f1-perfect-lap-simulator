# app.py
import os
import streamlit as st
import plotly.graph_objects as go
from plotly.colors import qualitative
import pandas as pd
from data_loader import (
    get_qualifying_lap_choices,
    get_qualifying_lap_telemetry,
    get_qualifying_phase_laps,
    load_qualifying_session,
    load_replay_telemetry,
)


def configure_fastf1_credentials():
    try:
        secrets = st.secrets
        username = secrets.get("F1_USERNAME")
        password = secrets.get("F1_PASSWORD")
    except FileNotFoundError:
        return

    if username and password:
        os.environ["F1_USERNAME"] = str(username)
        os.environ["F1_PASSWORD"] = str(password)


def render_qualifying_comparison(session, year, gp, phase):
    try:
        phase_laps = get_qualifying_phase_laps(session, phase)
    except ValueError as error:
        st.error(str(error))
        return

    if phase_laps is None:
        st.warning(f"{phase} was not held for this qualifying session.")
        return

    if "Abbreviation" not in session.results:
        st.error("Driver abbreviations are unavailable for this qualifying session.")
        return

    driver_codes = session.results["Abbreviation"].dropna().astype(str).tolist()
    choices_by_driver = {
        driver: get_qualifying_lap_choices(phase_laps, driver)
        for driver in driver_codes
    }
    available_drivers = [
        driver for driver in driver_codes if choices_by_driver[driver]
    ]
    if not available_drivers:
        st.warning(f"No completed laps are available in {phase}.")
        return

    preferred_drivers = [
        driver for driver in ("VER", "LEC") if driver in available_drivers
    ]
    defaults = preferred_drivers or available_drivers[:2]
    selected_drivers = st.multiselect(
        "Drivers to compare",
        options=available_drivers,
        default=defaults,
        key=f"qual_drivers_{year}_{gp}_{phase}",
    )
    if not selected_drivers:
        st.info("Select at least one driver to view telemetry.")
        return

    selected_laps = []
    lap_columns = st.columns(3)
    telemetry_cache = st.session_state.setdefault("qualifying_telemetry_cache", {})
    for index, driver in enumerate(selected_drivers):
        lap_choices = choices_by_driver[driver]
        labels = dict(lap_choices)
        with lap_columns[index % len(lap_columns)]:
            lap_index = st.selectbox(
                f"{driver} lap",
                options=list(labels),
                format_func=lambda value, labels=labels: labels[value],
                key=f"qual_lap_{year}_{gp}_{phase}_{driver}",
            )
        telemetry_key = (year, gp, phase, int(lap_index))
        lap = phase_laps.loc[lap_index]
        if telemetry_key not in telemetry_cache:
            _, telemetry = get_qualifying_lap_telemetry(phase_laps, lap_index)
            telemetry_cache[telemetry_key] = telemetry
        telemetry = telemetry_cache[telemetry_key]
        selected_laps.append({
            "driver": driver,
            "lap_number": int(lap["LapNumber"]),
            "lap_time": lap["LapTime"],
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
        "Speed", "Throttle", "Brake", "nGear", "RPM", "DRS",
        "X", "Y", "Z", "RelativeDistance", "DistanceToDriverAhead", "Status",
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
        key=f"qual_channels_{year}_{gp}_{phase}_{hash(tuple(available_channels))}",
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
    current_distance = st.slider(
        "Scrub through the selected laps (meters)",
        min_value=0.0,
        max_value=max_distance,
        value=0.0,
        step=10.0,
        key=f"qual_distance_{year}_{gp}_{phase}_{selection_key}",
    )

    selected_summaries = []
    for selected_lap in selected_laps:
        telemetry = selected_lap["telemetry"]
        current_index = (telemetry["Distance"] - current_distance).abs().idxmin()
        current_row = telemetry.loc[current_index]
        summary = {
            "Driver": selected_lap["driver"],
            "Lap": selected_lap["lap_number"],
            "Lap time (s)": round(selected_lap["lap_time"].total_seconds(), 3),
        }
        for channel in available_channels:
            if channel in telemetry:
                summary[channel] = current_row[channel]
        selected_summaries.append(summary)

    st.subheader(f"{phase} telemetry comparison")
    st.dataframe(pd.DataFrame(selected_summaries), use_container_width=True)

    colors = qualitative.Plotly
    fig_map = go.Figure()
    for index, selected_lap in enumerate(selected_laps):
        telemetry = selected_lap["telemetry"]
        color = colors[index % len(colors)]
        if "X" not in telemetry or "Y" not in telemetry:
            continue
        fig_map.add_trace(go.Scatter(
            x=telemetry["X"],
            y=telemetry["Y"],
            mode="lines",
            name=selected_lap["driver"],
            line=dict(color=color),
        ))
        current_index = (telemetry["Distance"] - current_distance).abs().idxmin()
        current_row = telemetry.loc[current_index]
        fig_map.add_trace(go.Scatter(
            x=[current_row["X"]],
            y=[current_row["Y"]],
            mode="markers",
            name=f"{selected_lap['driver']} position",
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
                key=f"qual_chart_{year}_{gp}_{phase}_{selection_key}_{channel}",
            )

st.set_page_config(page_title="F1 Interactive Session Replay", page_icon="🏎️", layout="wide")

st.title("🏎️ F1 Interactive Lap Replay & Telemetry Inspector")
st.write("Compare lap telemetry across qualifying drivers, or replay a fastest lap from another session.")

# --- Sidebar Inputs ---
st.sidebar.header("Session Selector")
year = st.sidebar.selectbox("Select Year", [2024, 2023, 2022], index=0, key="replay_year")
gp = st.sidebar.text_input("Grand Prix", "Bahrain Grand Prix", key="replay_gp")
session_type = st.sidebar.selectbox("Session Type", ["Q", "R", "FP1", "FP2", "FP3"], key="replay_session")
qualifying_phase = None

if session_type == "Q":
    qualifying_phase = st.sidebar.selectbox(
        "Qualifying Phase",
        ["Q1", "Q2", "Q3"],
        index=2,
        key="replay_qualifying_phase",
    )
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
        configure_fastf1_credentials()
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
            qualifying_phase,
        )
    else:
        st.info("Load the selected Grand Prix to choose drivers and qualifying laps.")
    st.stop()

if load_clicked or "replay_df" not in st.session_state:
    with st.spinner("Fetching high-frequency telemetry and track geometry..."):
        try:
            df, lap1, lap2, session = load_replay_telemetry(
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

# If data is loaded, render the interactive replay controls
if "replay_df" in st.session_state:
    df = st.session_state["replay_df"]
    d1 = st.session_state["d1"]
    d2 = st.session_state["d2"]

    max_dist = float(df['Distance'].max())
    
    st.divider()
    st.subheader("📍 Lap Replay Scrubber")
    
    # Interactive Slider acting as the timeline scrubber
    current_distance = st.slider(
        "Drag to scrub through lap distance (meters):", 
        min_value=0.0, 
        max_value=max_dist, 
        value=0.0, 
        step=10.0,
        key="replay_distance"
    )

    # Find the row closest to the slider position
    current_row = df.iloc[(df['Distance'] - current_distance).abs().argsort()[:1]].iloc[0]

    # Display Live Metrics at current distance point
    m1, m2, m3 = st.columns(3)
    m1.metric("Distance into Lap", f"{current_row['Distance']:.1f} m")
    m2.metric(f"{d1} Speed", f"{current_row[f'{d1}_Speed']:.1f} km/h")
    m3.metric(f"{d2} Speed", f"{current_row[f'{d2}_Speed']:.1f} km/h")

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
