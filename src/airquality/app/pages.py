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

from typing import Any

import altair as alt
import pandas as pd
import streamlit as st

from airquality.app import architecture, content, data, forecast, tables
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
        f"1. **The data is stale.** The last observation is {content.LAST_OBSERVATION_UTC} "
        f"({content.LAST_OBSERVATION_IST}). This is a demonstration on archived data.\n"
        "2. **The app's period is not the evaluation's.** The forecast starts in 2025; the "
        "evaluated window ends 2024-08-31. A forecast here is not a test-set forecast and has "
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


def forecast_page() -> None:
    st.title("Forecast")
    _banner()
    config = _config()
    payload = _model()
    inputs, design, clock = _demo()
    options = list(inputs.origins())
    default = st.session_state.get("origin_select", inputs.origin)
    if default not in options:
        default = inputs.origin

    origin = st.selectbox(
        "Issue time (origin)",
        options,
        index=options.index(default),
        format_func=lambda value: _origin_label(value, config),
        key="origin_select",
        help=(
            "Walk backwards through the last seven days. The model declines any origin whose "
            "previous 168 hours are not fully observed; it never imputes a lag."
        ),
    )
    result = forecast.forecast(
        config, inputs, origin, payload=payload, design_table=design
    )

    info = st.columns(4)
    info[0].metric("Origin (UTC)", f"{result.origin:%Y-%m-%d %H:%M}")
    info[1].metric(
        "Origin (IST)", f"{result.origin.tz_convert(config.local_timezone):%Y-%m-%d %H:%M}"
    )
    info[2].metric("Observed at the origin", f"{result.origin_value:.1f} µg/m³")
    info[3].metric("Last observation", f"{result.last_observation:%Y-%m-%d %H:%M} UTC")

    st.caption(
        "The model's freshest input is `lag_1`, the value one hour before the origin — not the "
        "origin hour itself. That is the model's own convention, kept rather than corrected."
    )

    if not result.ok:
        st.error(
            f"**The model declines this origin.** {len(result.missing)} feature "
            f"column{'s' if len(result.missing) != 1 else ''} "
            f"{'are' if len(result.missing) != 1 else 'is'} missing, so there is no forecast. "
            "Nothing is imputed and no window is shortened.\n\n"
            f"Reason: {result.reason}"
        )
        st.write(
            "Missing columns, in the artefact's order: "
            + ", ".join(f"`{name}`" for name in result.missing)
        )
        freshest = forecast.freshest_complete_origin(
            config, inputs, payload=payload, design_table=design, at_or_before=origin
        )
        if freshest is not None:
            st.write(
                f"The most recent origin the model can serve at or before this one is "
                f"**{freshest:%Y-%m-%d %H:%M} UTC**."
            )
            st.button(
                "Use that origin",
                on_click=_set_origin,
                args=(freshest,),
            )
    else:
        frame = result.table()
        frame["target_ist"] = _local(frame["target_utc"], config).to_numpy()
        chart = (
            alt.Chart(frame)
            .mark_line(point=True, color="#2f6fa8")
            .encode(
                x=alt.X("target_ist:T", title="target hour (IST)"),
                y=alt.Y("prediction_ug_m3:Q", title="PM2.5 (µg/m³)", scale=alt.Scale(zero=False)),
                tooltip=[
                    alt.Tooltip("target_ist:T", title="target (IST)"),
                    alt.Tooltip("prediction_ug_m3:Q", title="µg/m³", format=".2f"),
                ],
            )
            .properties(
                height=320,
                title=f"24-hour demonstration forecast from {origin:%Y-%m-%d %H:%M} UTC",
            )
        )
        st.altair_chart(chart)
        st.caption(content.STALE_BANNER.replace("**", ""))

        display = _round(frame.loc[:, ["horizon", "target_ist", "prediction_ug_m3"]])
        _show(display, "The same forecast as a table")
        # A linear ridge is unconstrained, so it can cross zero. Saying so is the honest
        # option: clipping at zero would display a number the model did not produce, and
        # the app's whole contract is that it never does that.
        negative = [
            int(horizon)
            for horizon, value in zip(
                frame["horizon"], frame["prediction_ug_m3"], strict=True
            )
            if value < 0
        ]
        if negative:
            st.caption(
                "The model is an unconstrained linear fit, and at "
                + ", ".join(f"h = {horizon}" for horizon in negative)
                + " it produces a negative value. A negative concentration is physically "
                "impossible; it is shown as the model produced it, because clipping it at "
                "zero would be displaying a number the model did not produce."
            )
        st.caption(
            "Reproducible from the committed artefact and the committed inputs alone: each "
            "horizon is standardise-multiply-add over its own entry's coefficients. No "
            "scikit-learn runs here, and nothing is fitted."
        )

    st.markdown("## The decline rule, on this record")
    served = int((clock["status"] == "served").sum())
    declined = int((clock["status"] == "declined").sum())
    st.write(
        f"Over the last {data.SELECTOR_DAYS} days, **{served} of {served + declined}** origins "
        f"are served and **{declined}** are declined — every one of them because `lag_168` falls "
        "in a gap in the record. The boundary moves with the gaps, which is why this table is "
        "computed rather than asserted."
    )
    example = forecast.decline_example(config, inputs, payload=payload, design_table=design)
    if example is not None:
        hours = int((inputs.origin - example.origin) / pd.Timedelta(hours=1))
        st.info(
            f"The nearest declined origin is **{example.origin:%Y-%m-%d %H:%M} UTC**, {hours} "
            f"hours before the demo origin, where `{example.missing[0]}` is missing. Select it "
            "above to see the refusal."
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
        columns[3].metric("bias", f"{row['bias']:+.2f}")
        columns[4].metric("skill vs lag-1", f"{row['skill_vs_lag1']:.3f}")
        st.caption(f"h = {horizon}: {row['rows']:,} rows, R² {row['r2']:.3f}.")

    st.markdown("## Every horizon")
    table = tables.per_horizon_table(evaluation)
    table = table.rename(
        columns={
            "mae": "MAE",
            "persistence_mae": "persistence MAE",
            "mae_gain": "MAE gain",
            "rmse": "RMSE",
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
        f"- **App period:** a demonstration forecast from the last observation, "
        f"{content.LAST_OBSERVATION_UTC} ({content.LAST_OBSERVATION_IST})."
    )
    st.write(
        "The model was fitted on data before the evaluation window and evaluated once on it. "
        "The app period is after both. No number on the Forecast page is a test-set metric."
    )

    st.markdown("## Staleness")
    st.write(
        f"The record's last observation is {content.LAST_OBSERVATION_UTC}. The app is a "
        "demonstration on archived data, not a live service: it makes no network request and "
        "needs no API key."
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
                ".venv/Scripts/python.exe -m pip install -r requirements.txt",
                "",
                "# the app: no network, no key, reads data/app/ only",
                ".venv/Scripts/python.exe -m airquality app",
                "",
                "# the full pipeline, in order (needs the XKDR key for collection)",
                "python -m airquality collect-air && python -m airquality collect-weather",
                "python -m airquality clean && python -m airquality audit",
                "python -m airquality splits && python -m airquality features",
                "python -m airquality benchmark && python -m airquality p6",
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
