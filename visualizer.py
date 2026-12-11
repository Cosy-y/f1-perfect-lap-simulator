
from html import escape
import json
from pathlib import Path
from string import Template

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


def lap_player_html(drivers, elapsed, max_distance, readout_channels=()):
    channels = list(dict.fromkeys((
        "Distance", "X", "Y", "Speed", "Throttle", "RPM", "nGear", "Brake", *readout_channels
    )))
    payload = {
        "maxDistance": max_distance,
        "elapsed": list(elapsed),
        "readoutChannels": list(readout_channels),
        "drivers": [
            {
                "name": driver,
                "color": color,
                "samples": {
                    channel: json.loads(values.to_json(orient="values", double_precision=15))
                    for channel, values in telemetry.reindex(columns=channels).items()
                },
            }
            for driver, color, telemetry in drivers
        ],
    }
    # Keep telemetry inside a JSON script block even if a future channel contains text.
    data = json.dumps(payload, allow_nan=False).replace("<", "\\u003c")
    template = Path(__file__).with_name("lap_player.html").read_text(encoding="utf-8")
    return Template(template).substitute(
        style=_REPLAY_DASHBOARD_STYLE,
        dials=telemetry_dials_html(drivers),
        data=data,
    )


def telemetry_dials_html(drivers):
    cards = []
    for driver, color, _ in drivers:
        cards.append(f"""
<section class="replay-dash" aria-label="{escape(driver)} telemetry"
    style="--driver-color: {color}; --throttle-angle: 0deg">
    <div class="replay-dash__driver">{escape(driver)}</div>
    <div class="replay-dash__dial">
        <div class="replay-dash__face">
            <span class="replay-dash__label">Gear</span>
            <strong class="replay-dash__gear" data-gear>—</strong>
            <span class="replay-dash__rpm" data-rpm>— RPM</span>
            <strong class="replay-dash__speed" data-speed>—</strong>
            <span class="replay-dash__label">km/h</span>
        </div>
    </div>
    <div class="replay-dash__pedals">
        <div class="replay-dash__pedal"><span>Throttle</span>
            <strong class="replay-dash__throttle" data-throttle>—</strong></div>
        <div class="replay-dash__pedal"><span>Brake</span>
            <strong data-brake>—</strong></div>
    </div>
</section>
""")
    return '<div class="replay-dashboards">' + "".join(cards) + "</div>"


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
