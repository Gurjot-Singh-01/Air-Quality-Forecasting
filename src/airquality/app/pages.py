"""The seven pages.

These are Streamlit *render* functions and nothing else: layout, widgets, and calls into
:mod:`airquality.app.data`, :mod:`.forecast`, :mod:`.tables` and :mod:`.architecture`.
Every number on screen is either a published number from
``reports/final/final_evaluation.json``, a number computed by the frozen artefact from the
committed demo input, or a checksum. None of it is recomputed from the frozen window.

The four limitations P8 §1.2 requires are placed deliberately, not gathered on one page:

1. stale data -- the sidebar caption on every page, a banner on Overview and Forecast;
2. the app's period is not the evaluation's -- Data and limits in full, one line on every
   page that shows a forecast;
3. no warranty -- Data and limits, verbatim;
4. the model declines rows -- Forecast (a worked example) and Data and limits (the rule).
"""

from __future__ import annotations

import math
from typing import Any

import altair as alt
import pandas as pd
import streamlit as st

from airquality.app import architecture, bands, content, data, forecast, tables
from airquality.app import map as station_map
from airquality.config import Config, load_config


# --------------------------------------------------------------------------
# shared pieces
# --------------------------------------------------------------------------
@st.cache_resource(show_spinner=False)
def _config() -> Config:
    return load_config()


@st.cache_resource(show_spinner=False)
def _model() -> dict[str, Any]:
    return data.load_model(_config())


@st.cache_data(show_spinner=False)
def _evaluation() -> dict[str, Any]:
    return data.load_evaluation(_config())


@st.cache_resource(show_spinner=False)
def _demo() -> tuple[Any, Any, Any]:
    """The demo inputs, the built design table and the served/declined clock. Built once."""
    config = _config()
    payload = _model()
    inputs = data.load_demo_inputs(config)
    design = forecast.design(config, inputs, payload=payload)
    clock = forecast.clock(config, inputs, payload=payload, design_table=design)
    return inputs, design, clock





def _banner() -> None:
    st.warning(content.STALE_BANNER, icon="⚠️")


def _show(frame: pd.DataFrame, caption: str) -> None:
    """One table, with its row count stated in the caption (P8 §7.7)."""
    if frame.empty:
        st.info("This table is empty in the committed file.")
        return
    st.dataframe(frame, hide_index=True)
    row_word = "row" if len(frame) == 1 else "rows"
    st.caption(f"{caption} — {len(frame):,} {row_word}.")


def _local(stamps: pd.Series | pd.DatetimeIndex, config: Config) -> pd.Series:
    return pd.to_datetime(pd.Series(stamps), utc=True).dt.tz_convert(config.local_timezone)


def _round(frame: pd.DataFrame, digits: int = 2) -> pd.DataFrame:
    out = frame.copy()
    for column in out.columns:
        if pd.api.types.is_float_dtype(out[column]):
            out[column] = out[column].round(digits)
    return out


# --------------------------------------------------------------------------
# 1. Overview
# --------------------------------------------------------------------------
def overview() -> None:
    st.title("Hourly PM2.5 at Shadipur, Delhi")
    _banner()
    evaluation = _evaluation()
    summary = data.model_summary(_model())

    left, right = st.columns(2)
    left.markdown("**What this is**")
    left.write(content.WHAT_IT_IS)
    right.markdown("**What this is not**")
    right.write(content.WHAT_IT_IS_NOT)

    st.markdown("## The headline")
    h12 = tables.headline(evaluation, 12)
    h24 = tables.headline(evaluation, 24)
    metric_columns = st.columns(4)
    metric_columns[0].metric(
        "MAE at h = 12", f"{h12['mae']:.1f} µg/m³", f"−{h12['mae_gain']:.1f} vs persistence"
    )
    metric_columns[1].metric("Persistence MAE at h = 12", f"{h12['persistence_mae']:.1f} µg/m³")
    metric_columns[2].metric(
        "MAE at h = 24", f"{h24['mae']:.1f} µg/m³", f"−{h24['mae_gain']:.1f} vs persistence"
    )
    metric_columns[3].metric("Persistence MAE at h = 24", f"{h24['persistence_mae']:.1f} µg/m³")
    st.markdown(content.HEADLINE_TEXT)
    st.caption(
        f"h = 12 on {h12['rows']:,} rows and h = 24 on {h24['rows']:,} rows, the rows every "
        f"arm in the published table scored. The model beats persistence on MAE at "
        f"{tables.wins_at_every_horizon(evaluation)} of 24 horizons."
    )

    st.markdown("## Does weather add anything?")
    st.markdown(content.WEATHER_ANSWER)
    st.caption(
        "Every interval above is a paired block bootstrap on the shared row set, 24-hour "
        "blocks, 1,000 resamples. Positive means W1 (with weather) has the lower MAE. The "
        "validation-fold intervals are in the Weather value page."
    )

    st.markdown("## The four limitations this app carries")
    st.markdown(
        f"1. **The data is stale.** The demonstration origin is "
        f"{content.LAST_OBSERVATION_UTC} ({content.LAST_OBSERVATION_IST}), the archive's "
        "edge. This is a demonstration on archived data.\n"
        "2. **The app's period is not the evaluation's.** The forecast starts at the "
        "archive's edge, in 2026; the evaluated window ends 2024-08-31. A forecast here is "
        "not a test-set forecast and has "
        "no measured error. See *Data and limits*.\n"
        "3. **The data carries no warranty.** XKDR publishes it as received; the sentence is "
        "on *Data and limits*, verbatim.\n"
        "4. **The model declines rows it cannot serve.** If any feature column is missing "
        "there is no prediction: the previous 168 hours must be observed. The Forecast page "
        "shows the rule firing."
    )

    with st.expander("The model that is served"):
        st.json(
            {
                "model": summary["model"],
                "family": summary["family"],
                "tier": summary["tier"],
                "strategy": summary["strategy"],
                "feature_policy": summary["feature_policy"],
                "parameters": summary["parameters"],
                "horizons": f"{min(summary['horizons'])}-{max(summary['horizons'])}",
                "columns_per_horizon": summary["columns"],
                "training_rows_total": summary["train_rows"],
                "trained_through_utc": summary["trained_through_utc"],
                "content_sha256": summary["content_sha256"],
                "file_sha256": summary["file_sha256"],
            }
        )
    st.caption(content.STALE_CAPTION)


# --------------------------------------------------------------------------
# 2. Forecast
# --------------------------------------------------------------------------
def _set_origin(value: pd.Timestamp) -> None:
    st.session_state["origin_select"] = value


def _origin_label(value: pd.Timestamp, config: Config) -> str:
    local = pd.Timestamp(value).tz_convert(config.local_timezone)
    age = int((data.DEMO_ORIGIN_UTC - pd.Timestamp(value)) / pd.Timedelta(hours=1))
    return (
        f"{local:%Y-%m-%d %H:%M} IST "
        f"(origin {pd.Timestamp(value):%H:%M} UTC, {age} h before the demo origin)"
    )


def _ink(colour: str) -> str:
    """Black or white text on a band colour, by its perceived luminance."""
    red, green, blue = (int(colour[index : index + 2], 16) for index in (1, 3, 5))
    luminance = (0.299 * red + 0.587 * green + 0.114 * blue) / 255.0
    return "#111111" if luminance > 0.55 else "#ffffff"


def forecast_frame(
    result: forecast.Forecast, widths: dict[str, float], config: Config
) -> pd.DataFrame:
    """The 24 forecast rows with their display value, half-width and interval.

    ``display`` is the prediction clipped at zero, so the chart cannot draw a
    concentration no model could produce. The raw value stays in ``prediction_ug_m3``
    so the caption can name what was clipped and by how much.
    """
    frame = result.table()
    frame["target_ist"] = _local(frame["target_utc"], config)
    frame["display"] = frame["prediction_ug_m3"].clip(lower=0.0)
    frame["half_width"] = [
        widths["short"] if int(horizon) <= 12 else widths["long"]
        for horizon in frame["horizon"]
    ]
    frame["lower"] = (frame["display"] - frame["half_width"]).clip(lower=0.0)
    frame["upper"] = frame["display"] + frame["half_width"]
    return frame


def lowest_hours(frame: pd.DataFrame, count: int = 3) -> pd.DataFrame:
    """The ``count`` hours with the lowest displayed prediction, in time order.

    Hours whose **raw** prediction is negative are left out. A negative
    concentration is impossible, so a clipped zero there is a model failure, not
    clean air, and must never be offered as the lowest exposure: the chart still
    shows those hours, clipped to zero, with the caption naming them.
    """
    if frame.empty:
        return frame
    possible = frame.loc[frame["prediction_ug_m3"] >= 0.0]
    if possible.empty:
        return possible
    return possible.nsmallest(count, "display").sort_values("horizon").reset_index(drop=True)


def impossible_note(frame: pd.DataFrame) -> str:
    """One sentence naming the hours the lowest-exposure card leaves out."""
    negative = frame.loc[frame["prediction_ug_m3"] < 0.0]
    if negative.empty:
        return ""
    horizons = _joined([f"h = {int(h)}" for h in negative["horizon"]])
    values = ", ".join(f"{value:.2f}" for value in negative["prediction_ug_m3"])
    verb = "is" if len(negative) == 1 else "are"
    return (
        f"{horizons} {verb} left out of this card: the model's raw output there was "
        f"negative ({values} µg/m³), which no concentration can be, so it is a model "
        "failure rather than clean air."
    )


def _joined(items: list[str]) -> str:
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def clip_caption(frame: pd.DataFrame, widths: dict[str, float]) -> str:
    """The caption under the chart: what was clipped, and what the shaded band is."""
    band_text = (
        f"The shaded band is the published 90 % block-conformal half-width for the horizon "
        f"group: ±{widths['short']:.2f} µg/m³ at h = 1-12 and ±{widths['long']:.2f} µg/m³ "
        f"at h = 13-24."
    )
    negative = frame.loc[frame["prediction_ug_m3"] < 0.0]
    if negative.empty:
        return f"The model produced no negative value on this forecast. {band_text}"
    horizons = _joined([f"h = {int(h)}" for h in negative["horizon"]])
    values = ", ".join(f"{value:.2f}" for value in negative["prediction_ug_m3"])
    return (
        f"The raw model output was negative at {horizons} ({values} µg/m³) and was clipped "
        f"to zero for display. {band_text}"
    )


@st.cache_data(show_spinner=False)
def _stations() -> pd.DataFrame:
    """The committed station map, joined to the CPCB bands. Read once."""
    return station_map.load()


def _ringed_reading() -> pd.Series | None:
    """The ringed station's row in the committed map, or None when it is absent."""
    frame = _stations()
    ringed = frame.loc[frame["station_id"] == station_map.HIGHLIGHT_STATION]
    return None if ringed.empty else ringed.iloc[0]


def scored_hour_note(
    result: forecast.Forecast,
    observed: forecast.Observation,
    reading_time: pd.Timestamp,
    reading_value: float,
) -> str:
    """What the forecast predicted for the hour the archive can now score -- and how far off.

    The archive keeps moving. It now holds readings for some of the hours this forecast
    predicted, so the forecast's own error is knowable for those hours. When the ringed
    station's reading lands exactly on one of them, the page says what the model said, how
    far off it was, how the trivial baseline compared, and how many of the predicted hours
    cannot be checked at all. Every number here comes from the forecast, the observation
    and the committed map file; nothing is typed in by hand.

    Returns an empty string when the reading falls on no predicted hour.
    """
    offset = float((pd.Timestamp(reading_time) - result.origin) / pd.Timedelta(hours=1))
    if not offset.is_integer():
        return ""
    horizon = int(offset)
    if not 1 <= horizon <= len(result.predictions):
        return ""
    prediction = float(result.predictions[horizon - 1])
    miss = prediction - reading_value
    persistence_miss = observed.value_ug_m3 - reading_value
    direction = "under-forecast" if miss < 0 else "over-forecast"
    closer = "closer" if abs(persistence_miss) < abs(miss) else "further off"
    unchecked = len(result.predictions) - 1
    return (
        f"The archive's reading at {pd.Timestamp(reading_time):%Y-%m-%d %H:%M} UTC is the "
        f"h = {horizon} hour of the forecast above: the archive holds "
        f"{reading_value:.1f} µg/m³ for it and the forecast predicted {prediction:.1f} µg/m³, "
        f"so the model {direction} it by {abs(miss):.1f} µg/m³, where the value one hour "
        f"before the origin ({observed.value_ug_m3:.1f} µg/m³) was {closer}, at "
        f"{abs(persistence_miss):.1f}. The forecast was issued {horizon} hours before the "
        f"archive's last reading for this station, and the archive ends there, so the other "
        f"{unchecked} hours it predicted cannot be checked at all."
    )


def station_map_section(
    config: Config, observed: forecast.Observation, result: forecast.Forecast
) -> None:
    """The Delhi station map: what the archive holds around the city, and when.

    Every count and date is read from ``data/app/delhi_stations.parquet``: the number of
    stations, the reading month and timestamps, and the band split. Nothing is typed, and
    the vintage sentence exists because the map is the archive's newest *month* while the
    forecast starts at the archive's newest *complete hour* -- the two dates can differ,
    and the page says so rather than leaving them to argue with each other.
    """
    frame = _stations()
    counts = station_map.band_counts(frame)
    newest = station_map.as_of(frame)
    oldest = pd.Timestamp(frame["observed_utc"].min())
    origin = data.DEMO_ORIGIN_UTC

    st.markdown(
        f"## The stations behind the city\n"
        f"Each station's newest PM2.5 reading in the {newest:%Y-%m} archive, **as of "
        f"{newest:%Y-%m-%d}** — {len(frame)} stations inside the Delhi box, coloured by "
        "their CPCB band."
    )
    st.altair_chart(station_map.chart(frame))
    st.caption(
        "**Archived readings, not current conditions.** These are the last PM2.5 readings "
        f"the archive holds for each station ({oldest:%Y-%m-%d} to {newest:%Y-%m-%d}). A "
        f"forecast is shown only for `{station_map.HIGHLIGHT_STATION}` — the ringed station "
        "— and nothing here is a city average. No basemap, no tile service, no network "
        "request: the map is drawn from the committed file."
    )
    st.caption(
        "Band counts: "
        + ", ".join(
            f"{row['band']} {int(row['stations'])}" for _, row in counts.iterrows()
        )
        + f". The map reads the archive's newest month with rows; the forecast above "
        f"starts at its newest complete hour, {origin:%Y-%m-%d %H:%M} UTC."
    )

    # Two numbers for the ringed station sit on this page; say how they differ rather than
    # leaving a reader to find the contradiction. Both are read from their own file.
    ringed = frame.loc[frame["station_id"] == station_map.HIGHLIGHT_STATION]
    if not ringed.empty:
        row = ringed.iloc[0]
        reading_time = pd.Timestamp(row["observed_utc"])
        if reading_time != observed.timestamp_utc:
            st.caption(
                f"The ringed station reads {float(row['value_ug_m3']):.1f} µg/m³ here "
                f"({reading_time:%Y-%m-%d %H:%M} UTC), later than the "
                f"{observed.value_ug_m3:.1f} µg/m³ at "
                f"{observed.timestamp_utc:%Y-%m-%d %H:%M} UTC the forecast above starts "
                "from: the map is each station's newest reading in the archive's newest "
                "month, the forecast starts at the newest hour whose previous week is "
                "complete."
            )


def reliability_line(evaluation: dict[str, Any]) -> str:
    """The one-line reliability statement, from the published per-horizon numbers.

    The window is named in the sentence itself: these numbers are the frozen
    evaluation's, and the Forecast page shows a forecast from a different period, so a
    reader must not read "41.27 µg/m³ off" as a statement about the forecast above it.
    """
    twelve = tables.headline(evaluation, 12)
    twentyfour = tables.headline(evaluation, 24)
    window = str(evaluation.get("frozen_window", {}).get("local_dates", "")).strip()
    return content.reliability_sentence(
        twelve["mae"],
        twelve["persistence_mae"],
        twentyfour["bias"],
        window,
    )


def forecast_page() -> None:
    st.title("Forecast")
    _banner()
    config = _config()
    payload = _model()
    inputs, design, clock = _demo()
    evaluation = _evaluation()
    options = list(inputs.origins())
    origin = st.session_state.get("origin_select", inputs.origin)
    if origin not in options:
        origin = inputs.origin
    result = forecast.forecast(
        config, inputs, origin, payload=payload, design_table=design
    )

    # 1. The hero card: the last observed reading, its CPCB band, its age from the record.
    observed = forecast.observed_last(inputs)
    label, colour, _lower, _upper = bands.band(observed.value_ug_m3)
    local_stamp = observed.timestamp_utc.tz_convert(config.local_timezone)
    days = observed.age_days()
    months = observed.age_months()
    st.markdown(
        f"""
<div style="border:1px solid rgba(128,128,128,.35);border-radius:16px;padding:22px 26px;
            background:rgba(128,128,128,.06)">
  <div style="font-size:.78rem;letter-spacing:.09em;text-transform:uppercase;opacity:.7">
    Last observed · archived</div>
  <div style="display:flex;align-items:baseline;gap:14px;flex-wrap:wrap;margin-top:4px">
    <span style="font-size:3.6rem;font-weight:700;line-height:1;color:{colour}">
      {observed.value_ug_m3:.1f}</span>
    <span style="font-size:1.05rem">µg/m³</span>
    <span style="background:{colour};color:{_ink(colour)};padding:3px 12px;border-radius:999px;
                 font-weight:600;font-size:.95rem">{label}</span>
  </div>
  <div style="margin-top:10px;font-size:1rem">{content.BAND_DESCRIPTIONS[label]}</div>
  <div style="margin-top:6px;font-size:.88rem;opacity:.75">
    Observed {observed.timestamp_utc:%Y-%m-%d %H:%M} UTC ({local_stamp:%Y-%m-%d %H:%M} IST),
    about {days:,.0f} days ({months:.0f} {"month" if round(months) == 1 else "months"}) old.
    This is an archived observation, not current conditions.
  </div>
</div>""",
        unsafe_allow_html=True,
    )

    if not result.ok:
        st.error(
            f"**The model declines this origin.** {len(result.missing)} feature "
            f"column{'s' if len(result.missing) != 1 else ''} "
            f"{'are' if len(result.missing) != 1 else 'is'} missing, so there is no forecast. "
            "Nothing is imputed and no window is shortened.\n\n"
            f"Reason: {result.reason}"
        )
        freshest = forecast.freshest_complete_origin(
            config, inputs, payload=payload, design_table=design, at_or_before=origin
        )
        if freshest is not None:
            st.write(
                f"The most recent origin the model can serve at or before this one is "
                f"**{freshest:%Y-%m-%d %H:%M} UTC**."
            )
            st.button("Use that origin", on_click=_set_origin, args=(freshest,))
    else:
        widths = forecast.half_widths(evaluation)
        frame = forecast_frame(result, widths, config)
        top = float(max(frame["upper"].max(), 30.0))
        top = float(math.ceil(top / 10.0) * 10.0)
        scale = alt.Scale(domain=[0.0, top], clamp=True)
        origin_ist = result.origin.tz_convert(config.local_timezone)

        # 2. The forecast chart: CPCB bands behind, 90 % half-width, the line clipped at 0.
        st.markdown("## The next 24 hours")
        strip = pd.DataFrame(
            [
                {
                    "lower": item.lower,
                    "upper": min(item.upper, top),
                    "colour": item.colour,
                    "band": item.label,
                }
                for item in bands.band_strip()
                if item.lower < top
            ]
        )
        background = (
            alt.Chart(strip)
            .mark_rect(opacity=0.18)
            .encode(
                y=alt.Y("lower:Q", scale=scale),
                y2="upper:Q",
                color=alt.Color("colour:N", scale=None, legend=None),
                tooltip=[alt.Tooltip("band:N", title="CPCB band")],
            )
        )
        interval = (
            alt.Chart(frame)
            .mark_area(opacity=0.22, color="#2f6fa8")
            .encode(
                x=alt.X("target_ist:T", title="target hour (IST)"),
                y=alt.Y("lower:Q", scale=scale),
                y2="upper:Q",
            )
        )
        line = (
            alt.Chart(frame)
            .mark_line(point=True, color="#2f6fa8")
            .encode(
                x=alt.X("target_ist:T", title="target hour (IST)"),
                y=alt.Y("display:Q", title="PM2.5 (µg/m³)", scale=scale),
                tooltip=[
                    alt.Tooltip("target_ist:T", title="target (IST)"),
                    alt.Tooltip("horizon:Q", title="h"),
                    alt.Tooltip("display:Q", title="µg/m³", format=".2f"),
                    alt.Tooltip("half_width:Q", title="± µg/m³", format=".2f"),
                ],
            )
        )
        marker = (
            alt.Chart(pd.DataFrame({"origin_ist": [origin_ist]}))
            .mark_rule(strokeDash=[4, 4], color="#555555")
            .encode(x=alt.X("origin_ist:T"))
        )
        chart = (background + interval + line + marker).properties(
            height=380,
            title=f"24-hour demonstration forecast from {result.origin:%Y-%m-%d %H:%M} UTC",
        )
        st.altair_chart(chart)
        st.caption(clip_caption(frame, widths))
        st.caption(
            "The dashed line on the left is the origin; nothing to its left is a prediction. "
            "Archived demonstration — not a live forecast."
        )
        # The one hour the archive can score sits directly under the chart, before the fold.
        ringed = _ringed_reading()
        if ringed is not None:
            scored = scored_hour_note(
                result,
                observed,
                pd.Timestamp(ringed["observed_utc"]),
                float(ringed["value_ug_m3"]),
            )
            if scored:
                st.caption(f"**Scored hour.** {scored}")
        chips = " ".join(
            f"<span style='display:inline-block;margin:2px 6px 2px 0;padding:2px 8px;"
            f"border-radius:6px;background:{item.colour};color:{_ink(item.colour)};"
            f"font-size:.78rem;font-weight:600'>{item.label}"
            + (f" {item.lower:.0f}-{item.upper:.0f}" if math.isfinite(item.upper) else " 250+")
            + "</span>"
            for item in bands.band_strip()
        )
        st.markdown(
            f"<div style='margin-top:-6px'>{chips}</div>",
            unsafe_allow_html=True,
        )

        # 3. The lowest-exposure card: what the model expects, and how weak the signal is.
        low = lowest_hours(frame, 3)
        if not low.empty:
            first = low.iloc[0]
            last = low.iloc[-1]
            window = (
                f"{first['target_ist']:%H:%M}-"
                f"{last['target_ist'] + pd.Timedelta(hours=1):%H:%M} IST"
            )
            values = ", ".join(f"{value:.2f}" for value in low["display"])
            horizons = _joined([f"h = {int(h)}" for h in low["horizon"]])
            half = float(low["half_width"].max())
            with st.container(border=True):
                st.markdown(
                    f"**Lowest predicted concentration.** The model expects the lowest "
                    f"concentration at {horizons} ({window}): {values} µg/m³. Its 90 % interval "
                    f"on the frozen window is ±{half:.0f} µg/m³ at this horizon, so this is a "
                    "weak signal."
                )
                st.caption(
                    "What the model expects, not advice. The interval is a property of the "
                    "frozen evaluation window, not of this forecast."
                )
                note = impossible_note(frame)
                if note:
                    st.caption(note)

        # 4. The reliability sentence, from the published numbers, then the Evaluation link.
        st.markdown(f"**How far to trust it.** {reliability_line(evaluation)}")
        st.markdown(
            "Every horizon, the interval coverage and the seasonal breakdown are on the "
            "[Evaluation page](/evaluation)."
        )

    # 5. The station map, below the four required blocks so it cannot crowd the first read.
    station_map_section(config, observed, result)

    with st.expander("Issue time and the decline rule"):
        st.caption(
            "Walk backwards through the last seven days. The model declines any origin whose "
            "previous 168 hours are not fully observed; it never imputes a lag. The model's "
            "freshest input is `lag_1`, the value one hour before the origin — its own "
            "convention, kept rather than corrected."
        )
        st.selectbox(
            "Issue time (origin)",
            options,
            index=options.index(origin),
            format_func=lambda value: _origin_label(value, config),
            key="origin_select",
        )
        served = int((clock["status"] == "served").sum())
        declined = int((clock["status"] == "declined").sum())
        st.write(
            f"Over the last {data.SELECTOR_DAYS} days, **{served} of {served + declined}** "
            f"origins are served and **{declined}** are declined — every one of them because a "
            "lag the model needs falls in a gap in the record. The boundary moves with the "
            "gaps, which is why this table is computed rather than asserted."
        )
        if not result.ok:
            st.write(
                "Missing columns, in the artefact's order: "
                + ", ".join(f"`{name}`" for name in result.missing)
            )
        example = forecast.decline_example(
            config, inputs, payload=payload, design_table=design
        )
        if example is not None:
            hours = int((inputs.origin - example.origin) / pd.Timedelta(hours=1))
            st.info(
                f"The nearest declined origin is **{example.origin:%Y-%m-%d %H:%M} UTC**, "
                f"{hours} hours before the demo origin, where `{example.missing[0]}` is "
                "missing. Select it above to see the refusal."
            )
        recent = clock.tail(24).copy()
        recent["origin_utc"] = (
            _local(recent["origin_utc"], config).dt.strftime("%Y-%m-%d %H:%M") + " IST"
        )
        _show(
            _round(
                recent.loc[
                    :, ["origin_utc", "status", "first_missing", "missing_columns", "age_hours"]
                ]
            ),
            "The last 24 selectable origins and what the model did with each",
        )
        st.caption(
            "Every forecast on this page is outside the evaluation window and has no measured "
            "error."
        )


# --------------------------------------------------------------------------
# 3. Evaluation
# --------------------------------------------------------------------------
def evaluation_page() -> None:
    st.title("Evaluation")
    st.caption(
        "The single final evaluation of the frozen model on the frozen window. These are "
        "published numbers read from `reports/final/final_evaluation.json`; the app computes "
        "no metric from the window."
    )
    evaluation = _evaluation()
    coverage = tables.coverage_row(evaluation)
    st.markdown(
        f"Window **{evaluation['frozen_window']['local_dates']}**: "
        f"{coverage.get('observed_hours', 0):,} of {coverage.get('grid_hours', 0):,} hours "
        f"observed ({coverage.get('observed_pct', 0):.3f} %), "
        f"{coverage.get('days_18h', 0)} usable days at 18 hours or more."
    )

    st.markdown("## The two headline horizons")
    for horizon in (12, 24):
        row = tables.headline(evaluation, horizon)
        columns = st.columns(5)
        columns[0].metric(f"h = {horizon} MAE", f"{row['mae']:.2f}")
        columns[1].metric("persistence MAE", f"{row['persistence_mae']:.2f}")
        columns[2].metric("RMSE", f"{row['rmse']:.2f}")
        columns[3].metric("bias (obs − pred)", f"{row['bias']:+.2f}")
        columns[4].metric("skill vs lag-1", f"{row['skill_vs_lag1']:.3f}")
        st.caption(f"h = {horizon}: {row['rows']:,} rows, R² {row['r2']:.3f}.")
    st.caption(
        "Bias is the mean of observed minus predicted concentrations in µg/m³: a positive "
        "value means the forecast is low on average over all hours. It is not a peak measure."
    )

    st.markdown("## Every horizon")
    table = tables.per_horizon_table(evaluation)
    table = table.rename(
        columns={
            "mae": "MAE",
            "persistence_mae": "persistence MAE",
            "mae_gain": "MAE gain",
            "rmse": "RMSE",
            "bias": "bias (obs − pred)",
            "skill_vs_lag1": "skill vs lag-1",
            "beats_persistence": "beats persistence",
        }
    )
    _show(_round(table, 3), "All 24 horizons, candidate against the persistence reference")
    st.caption(tables.SKILL_REFERENCE)

    st.markdown("## Events and exceedance days")
    horizon_choice = st.radio("Horizon", (12, 24), horizontal=True, index=1)
    event = tables.event_table(evaluation, horizon_choice)
    _show(
        _round(event, 3),
        f"24-hour-mean exceedance above 60 µg/m³ at h = {horizon_choice}: confusion counts, "
        "precision, recall and F1",
    )
    days = tables.day_table(evaluation, horizon_choice)
    _show(_round(days, 3), f"Exceedance days at h = {horizon_choice} (a local day's own mean)")

    st.markdown("## Seasonal MAE")
    seasonal = tables.seasonal_candidate_table(evaluation)
    seasonal = seasonal.rename(columns={"bias": "bias (obs − pred)"})
    _show(_round(seasonal, 2), "The candidate by season of the target hour")
    st.caption(
        "Winter is the demanding season and the one the validation estimate was read against: "
        "the single-fold validation MAE was 50.34 µg/m³; here it is 48.65 on a complete winter."
    )

    st.markdown("## Conformal coverage against nominal")
    scorecard = tables.coverage_scorecard(evaluation)
    st.write(
        f"The block method reaches nominal coverage in **{scorecard['block_met']} of "
        f"{scorecard['cells']}** level × group cells; the i.i.d. split-conformal method "
        f"reaches it in **{scorecard['iid_met']} of {scorecard['cells']}**. The i.i.d. method "
        "**misses nominal in every cell** — on an hourly series with r(1) = 0.93 its intervals "
        "are too narrow, and it is a failed method here, not a cheaper option."
    )
    coverage_table = tables.coverage_table(evaluation)
    _show(
        _round(coverage_table, 3),
        "Block conformal beside i.i.d. split conformal, per level and horizon group",
    )
    shortfalls = tables.seasonal_shortfalls(evaluation)
    if shortfalls:
        st.warning(
            "**The block method also misses nominal in some seasons.** "
            + "; ".join(shortfalls)
            + ". Reported as a shortfall, not smoothed over."
        )
    seasonal_coverage = tables.coverage_seasonal_table(evaluation)
    _show(
        _round(seasonal_coverage, 3),
        "Seasonal coverage of the block method against nominal (the i.i.d. arm was not run "
        "seasonally)",
    )

    st.markdown("## The sensitivity arm")
    sensitivity = tables.sensitivity_table(evaluation)
    _show(
        _round(sensitivity, 3),
        "hist_gradient_boosting against the candidate on identical rows — a sensitivity check, "
        "never a candidate",
    )
    st.caption(
        "The two sit inside the project's 1.0 µg/m³ tie band. The boosting arm is not the "
        "better model and is not presented as one."
    )
    st.caption("The full machine-readable evaluation is `reports/final/final_evaluation.json`.")


# --------------------------------------------------------------------------
# 4. Weather value
# --------------------------------------------------------------------------
def weather_page() -> None:
    st.title("Weather value")
    st.markdown(
        "The research question: **how much of tomorrow's PM2.5 can pollution history alone "
        "forecast, and what does a weather forecast add on top of it?**"
    )
    evaluation = _evaluation()

    st.markdown("## The answer")
    st.success(content.WEATHER_ANSWER, icon="✅")
    st.write(content.WEATHER_ANSWER_SHORT)

    st.markdown("### The tier replication on the frozen window")
    st.write(
        "Pre-registered and unconditional: the same question the validation folds answered, "
        "asked again on the frozen window. Positive means W1 (with weather) has the lower MAE."
    )
    tier = tables.tier_table(evaluation)
    _show(_round(tier, 3), "MAE(W0) − MAE(W1) on identical rows, with the block-bootstrap interval")
    st.write(
        "**Every interval contains zero.** On the frozen window the weather block cannot be "
        "shown to add anything beyond pollution history at any cut, including a complete winter."
    )

    st.markdown("### The W2 diagnostic, inside its archived lead")
    w2 = tables.w2_table(evaluation)
    _show(
        _round(w2, 3),
        "MAE(W1) − MAE(W2-diagnostic) at h = 1-11, the archived forecast's measured or "
        "inferred lead",
    )
    st.caption(
        "JMA's 11-hour lead is PARTIALLY VERIFIED — an inference from the 12-hourly stitching "
        "cycle, not a measurement. The label is never upgraded."
    )

    st.markdown("### What the validation folds said, for contrast")
    validation = pd.DataFrame(
        [
            {
                "comparison": item["comparison"],
                "cut": item["row"],
                "MAE gap": item["mae_gap"],
                "low": item["low"],
                "high": item["high"],
                "includes zero": item["includes_zero"],
                "rows": item["rows"],
            }
            for item in content.P6_TIER_INTERVALS
        ]
    )
    _show(_round(validation, 3), f"Validation-fold tier intervals, from {content.P6_SOURCE}")
    st.write(
        "So the two answers are not the same answer, and the difference is the honest part: on "
        "validation folds the observed-weather block added about two-thirds of a microgram at "
        "h = 12, and an archived forecast added half a microgram at h = 7. On a complete "
        "frozen year neither survives its own interval. **Pollution history is the binding "
        "constraint; weather is not what this model is short of.**"
    )
    st.caption(
        "The app does not soften this into \"weather helps\". A reader who wants the "
        "month-by-month detail should read reports/benchmarks/p6_ablation.md and "
        "reports/final/final_evaluation.md."
    )


# --------------------------------------------------------------------------
# 5. Architecture
# --------------------------------------------------------------------------
def architecture_page() -> None:
    st.title("Architecture")
    st.caption(
        "The pipeline as built, with the leakage boundary marked. Hand-authored for P8: the "
        "Archify CLI specified by the phase brief is not installed on the build machine, so the "
        "layout is data in `src/airquality/app/architecture.py` and is rendered to "
        "`docs/architecture/pipeline.json`, `.html` and `.png` from it."
    )
    st.markdown(architecture.svg(), unsafe_allow_html=True)
    st.markdown("## The leakage boundary")
    st.write(
        "One function decides what exists at the moment a forecast is issued. Everything it can "
        "see is listed above; nothing else is allowed into a feature column."
    )
    for rule in architecture.LEAKAGE_RULES:
        st.markdown(f"- {rule}")
    st.markdown("## The data flow")
    for paragraph in architecture.PROSE:
        st.write(paragraph)
    st.caption(
        "Files: docs/architecture/pipeline.json (the graph), pipeline.html (this page as a "
        "standalone document) and pipeline.png (the raster)."
    )


# --------------------------------------------------------------------------
# 6. Data and limits
# --------------------------------------------------------------------------
def limits_page() -> None:
    st.title("Data and limits")
    evaluation = _evaluation()
    stale = tables.stale_history(evaluation)

    st.markdown("## Sources and licences")
    st.markdown(
        f"- **Air:** {content.ATTRIBUTION_XKDR} [{content.XKDR_URL}]({content.XKDR_URL})\n"
        f"- **Weather:** {content.ATTRIBUTION_OPEN_METEO} "
        f"[{content.OPEN_METEO_URL}]({content.OPEN_METEO_URL})\n"
        "- **Code:** MIT. **Committed data under `data/app/`:** CC BY 4.0."
    )
    st.caption(
        "Nothing derived from the Vonter archive is committed: its ODbL share-alike licence "
        "would infect the repository. The cross-check that used it is a report, not a data file."
    )

    st.markdown("## No warranty")
    st.markdown(f"> {content.NO_WARRANTY}")

    st.markdown("## Two periods, which are not the same period")
    st.warning(content.TWO_PERIODS, icon="⚠️")
    st.markdown(f"- **Evaluation window:** {content.EVALUATION_PERIOD}")
    st.markdown(
        f"- **App period:** a demonstration forecast from the archive's edge, "
        f"{content.LAST_OBSERVATION_UTC} ({content.LAST_OBSERVATION_IST}): the newest hour "
        "whose previous 168 hours are complete."
    )
    st.write(
        "The model was fitted on data before the evaluation window and evaluated once on it. "
        "The app period is after both. No number on the Forecast page is a test-set metric."
    )

    st.markdown("## Staleness")
    st.write(
        f"The archive's edge for this station is {content.LAST_OBSERVATION_UTC}: the "
        "newest hour whose previous 168 hours are complete. The record holds a few more "
        "hours after it, but with gaps, so the model cannot start there. The app is a "
        "demonstration on archived data, not a live service: it makes no network request "
        "and needs no API key."
    )

    st.markdown("## One station, one city")
    st.write(
        "Every number here is PM2.5 at site_113, Shadipur, Delhi — one CPCB station. It is not "
        "a city average, not a population exposure estimate and not representative of Delhi as "
        "a whole. Two other Delhi stations and two Uttar Pradesh stations exist in the record "
        "for cross-checks; they are not in this app."
    )

    st.markdown("## The model declines rows it cannot serve")
    st.write(content.DECLINE_RULE)
    st.write(
        f"At h = 24 the frozen window had {stale.get('window_rows_with_observed_target', 0):,} "
        f"rows with an observed target; {stale.get('scored', 0):,} were scored and "
        f"{stale.get('declined', 0):,} declined "
        f"({100 * float(stale.get('declined_share', 0)):.2f} %). Every scored row had "
        "`hours_since_observation` = 0: the model is never served a stale history."
    )

    st.markdown("## No health, regulatory or advisory advice")
    st.error(content.NO_HEALTH_ADVICE, icon="🛑")

    st.markdown("## Decisions this phase made")
    for title, body in content.DECISIONS:
        with st.expander(title):
            st.write(body)


# --------------------------------------------------------------------------
# 7. Reproduce
# --------------------------------------------------------------------------
def reproduce_page() -> None:
    st.title("Reproduce")
    config = _config()
    payload = _model()
    summary = data.model_summary(payload)
    evaluation = _evaluation()

    st.markdown("## Run it")
    st.code(
        "\n".join(
            [
                "python -m venv .venv",
                "# Windows: .venv\\Scripts\\activate",
                "# macOS/Linux: source .venv/bin/activate",
                "python -m pip install -r requirements.txt",
                "python -m pip install -e . --no-deps",
                "",
                "# the app: no network, no key, reads data/app/ only",
                "python -m airquality app",
                "",
                "# the full pipeline, in order (needs the XKDR key for collection)",
                "python -m airquality collect-air && python -m airquality collect-weather",
                "python -m airquality clean && python -m airquality audit",
                "python -m airquality splits && python -m airquality build-features",
                "python -m airquality train && python -m airquality p6",
                "python -m airquality final      # the one read of the frozen window",
                "python -m airquality app-data   # rebuild data/app/ from the layers",
            ]
        ),
        language="bash",
    )

    st.markdown("## The artefact's two checksums")
    st.write(
        "Both are re-verified every time the app loads the model. The **content** checksum is "
        "the canonical JSON of the payload without the checksum field — the value stored inside "
        "the file and verified by `load_artifact()`. The **file** checksum is the SHA-256 of the "
        "bytes on disk. They differ necessarily, because the file contains its own checksum."
    )
    checks = st.columns(2)
    checks[0].code(f"content  {summary['content_sha256']}", language=None)
    checks[0].caption("content checksum — stored inside the file, verified by load_artifact()")
    checks[1].code(f"file     {summary['file_sha256']}", language=None)
    checks[1].caption("file checksum — the bytes committed")
    st.write(
        f"Published in the evaluation: content `{evaluation['artifact']['sha256']}`, "
        f"{evaluation['artifact']['bytes']:,} bytes, {evaluation['artifact']['entries']} entries, "
        f"{evaluation['artifact']['training_rows']:,} training rows summed over the 24 fits."
    )
    verified = (
        summary["content_sha256"]
        == evaluation["artifact"]["sha256"]
        == data.ARTIFACT_CONTENT_SHA256
        and summary["train_rows"] == int(evaluation["artifact"]["training_rows"])
    )
    if verified:
        st.success("The loaded artefact matches the published evaluation.", icon="✅")
    else:
        st.error("The loaded artefact does **not** match the published evaluation.", icon="🛑")

    st.markdown("### Verify and predict by hand")
    st.code(
        "\n".join(
            [
                "from airquality import final",
                "",
                "model = final.load_artifact()          # verifies the content sha256",
                "entry = model['entries'][11]           # h = 12, one dict",
                "yhat = final.artifact_predict(entry, design)   # standardise, multiply, add",
                "# design columns must be entry['columns'], in that order",
            ]
        ),
        language="python",
    )

    st.markdown("## What is committed under `data/app/`")
    provenance = data.provenance_rows(config)
    if not provenance.empty:
        _show(provenance, "Every committed file, with its hash re-verified against disk")
    total = data.data_app_size(config)
    st.write(
        f"Total: **{total:,} bytes** ({total / 1024:.0f} KB) against the 5 MB budget "
        f"({data.DATA_BUDGET_BYTES:,} bytes). Every file is CC BY 4.0 and derives only from "
        "XKDR and Open-Meteo."
    )

    st.markdown("## What is *not* committed")
    st.write(
        "`data/raw/`, `data/interim/`, `data/processed/`, `_probe/`, `.freebuff/`, the virtual "
        "environment, and the local working notes (`PROJECT_STATUS.md`, `CHANGELOG.md`, "
        "`docs/progress/`, `docs/gates/`, `docs/learning/`). The reports under `reports/` and "
        "the architecture output under `docs/architecture/` are committed, because they are "
        "evidence rather than scratch."
    )

    st.markdown("## Tests and checks")
    st.code(
        "\n".join(
            [
                "python -m pytest -q          # offline: no network, no data/ layers",
                "python -m ruff check .",
                "python -m airquality validate",
            ]
        ),
        language="bash",
    )


# --------------------------------------------------------------------------
# registry
# --------------------------------------------------------------------------
PAGE_FUNCTIONS = {
    "Overview": overview,
    "Forecast": forecast_page,
    "Evaluation": evaluation_page,
    "Weather value": weather_page,
    "Architecture": architecture_page,
    "Data and limits": limits_page,
    "Reproduce": reproduce_page,
}
