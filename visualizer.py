
from html import escape

import pandas as pd
import plotly.graph_objects as go

_REPLAY_DASHBOARD_STYLE = """
<style>
.replay-dashboards {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(min(100%, 250px), 1fr));
    gap: 12px;
}
.replay-dash {
    background: radial-gradient(ellipse at 50% 25%, #202d3c, #111822 72%);
    border: 1px solid #465469;
    border-radius: 16px;
    color: #f5f8fc;
    padding: 14px 18px 18px;
    font-variant-numeric: tabular-nums;
}
.replay-dash__driver {
    color: var(--driver-color);
    font-weight: 750;
    letter-spacing: .12em;
}
.replay-dash__dial {
    display: grid;
    place-items: center;
    width: 184px;
    height: 184px;
    margin: 0 auto 10px;
    border: 1px solid #536178;
    border-radius: 50%;
    background: conic-gradient(from 225deg, #52e8a4 0 var(--throttle-angle),
        #3b4a5c var(--throttle-angle) 270deg, transparent 270deg);
}
.replay-dash__face {
    display: flex;
    flex-direction: column;
    justify-content: center;
    align-items: center;
    width: 162px;
    height: 162px;
    border-radius: 50%;
    background: #111822;
}
.replay-dash__gear { font-size: 36px; font-weight: 760; line-height: 1.1; }
.replay-dash__speed { font-size: 25px; font-weight: 700; line-height: 1.1; }
.replay-dash__label { font-size: 12px; color: #bfcbd9; }
.replay-dash__rpm { font-size: 14px; margin: 5px 0 8px; }
.replay-dash__pedals {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 10px;
}
.replay-dash__pedal {
    display: flex;
    flex-wrap: wrap;
    align-items: baseline;
    justify-content: space-between;
    gap: 3px 6px;
    padding: 7px 9px;
    border: 1px solid #465469;
    border-radius: 8px;
    background: #192433;
    font-size: 13px;
}
.replay-dash__throttle { color: #52e8a4; }
.replay-dash__brake--pressed { background: #642a36; border-color: #ff7a88; }
</style>
"""


def replay_dashboard_html(row, driver_1, driver_2):
    cards = []
    for driver, color in ((driver_1, "#64e8fe"), (driver_2, "#ffb26e")):
        throttle = row.get(f"{driver}_Throttle")
        brake = row.get(f"{driver}_Brake")
        gear = row.get(f"{driver}_nGear")
        rpm = row.get(f"{driver}_RPM")
        speed = row[f"{driver}_Speed"]

        throttle_level = float(throttle) if pd.notna(throttle) else 0.0
        throttle_level = min(100.0, max(0.0, throttle_level))
        throttle_text = f"{throttle_level:.0f}%" if pd.notna(throttle) else "Unavailable"
        brake_pressed = pd.notna(brake) and brake > 0
        brake_text = ("On" if brake_pressed else "Off") if pd.notna(brake) else "Unavailable"
        brake_class = " replay-dash__brake--pressed" if brake_pressed else ""
        gear_text = ("N" if gear == 0 else f"{gear:.0f}") if pd.notna(gear) else "—"
        rpm_text = f"{rpm:,.0f}" if pd.notna(rpm) else "—"

        cards.append(f"""
<section class="replay-dash" aria-label="{escape(driver)} telemetry"
    style="--driver-color: {color}; --throttle-angle: {throttle_level * 2.7:.1f}deg">
    <div class="replay-dash__driver">{escape(driver)}</div>
    <div class="replay-dash__dial">
        <div class="replay-dash__face">
            <span class="replay-dash__label">Gear</span>
            <strong class="replay-dash__gear">{gear_text}</strong>
            <span class="replay-dash__rpm">{rpm_text} RPM</span>
            <strong class="replay-dash__speed">{speed:.0f}</strong>
            <span class="replay-dash__label">km/h</span>
        </div>
    </div>
    <div class="replay-dash__pedals">
        <div class="replay-dash__pedal"><span>Throttle</span>
            <strong class="replay-dash__throttle">{throttle_text}</strong></div>
        <div class="replay-dash__pedal{brake_class}"><span>Brake</span>
            <strong>{brake_text}</strong></div>
    </div>
</section>
""")
    return _REPLAY_DASHBOARD_STYLE + '<div class="replay-dashboards">' + "".join(cards) + "</div>"


def plot_speed_comparison(df, driver_1, driver_2, gp, year):
    fig = go.Figure()

    fig.add_trace(go.Scatter(
        x=df['Distance'], 
        y=df[f'{driver_1}_Speed'], 
        mode='lines', 
        name=f'{driver_1} Speed',
        line=dict(width=2)
    ))
    
    fig.add_trace(go.Scatter(
        x=df['Distance'], 
        y=df[f'{driver_2}_Speed'], 
        mode='lines', 
        name=f'{driver_2} Speed',
        line=dict(width=2, dash='dash')
    ))

    fig.update_layout(
        title=f"Speed Trace Comparison: {driver_1} vs {driver_2} ({year} {gp})",
        xaxis_title="Distance into Lap (meters)",
        yaxis_title="Speed (km/h)",
        template="plotly_dark",
        height=500,
        hovermode="x unified"
    )

    return fig
