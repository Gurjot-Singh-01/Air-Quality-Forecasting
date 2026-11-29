"""The inference contract: one origin in, 24 numbers out -- or a visible refusal.

Four traps this module exists to avoid, each of which produces a plausible wrong
number (P8 §4):

1. **The artefact is the model.** :mod:`airquality.app.data` loads it and verifies both
   checksums; this module predicts with :func:`airquality.final.artifact_predict`, which
   is standardise-multiply-add over the entry's own numbers. No scikit-learn, no refit.
2. **The feature row is built by the project's own code.** :func:`design` calls
   :func:`airquality.features.build_features` at tier W1 with long lags kept, then
   reorders to the artefact entry's ``columns``, which is the authoritative order. The
   weather block is injected from the committed demo input and still goes through
   :func:`airquality.clean.map_air_to_weather_hour` inside the builder -- never a raw
   label join.
3. **The freshest lag is one hour before the origin.** Nothing here "fixes" that: the
   builder's convention is the model's convention, and the interface says so.
4. **The decline rule is the product.** If any feature column is NaN there is no
   prediction. :func:`forecast` reports which columns are missing, how far back the last
   complete origin is, and never imputes, never shortens the window, never shows a
   number the model did not produce.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from airquality import features, final
from airquality.app import data
from airquality.config import Config, load_config


class ForecastError(RuntimeError):
    """The demo input cannot be turned into a design row at all."""


@dataclass(frozen=True)
class Observation:
    """The newest observed PM2.5 hour in the committed input, and its value.

    The age is a property of the record and the clock, not a number to type: every
    caller that shows it passes the same ``now`` or lets the class read the clock.
    """

    timestamp_utc: pd.Timestamp
    value_ug_m3: float

    def age(self, *, now: pd.Timestamp | None = None) -> pd.Timedelta:
        moment = pd.Timestamp.now(tz="UTC") if now is None else pd.Timestamp(now)
        return moment - self.timestamp_utc

    def age_days(self, *, now: pd.Timestamp | None = None) -> float:
        return self.age(now=now) / pd.Timedelta(days=1)

    def age_months(self, *, now: pd.Timestamp | None = None) -> float:
        """Whole months from days, on a 30.44-day average month."""
        return self.age_days(now=now) / 30.44


def observed_last(inputs: data.DemoInputs) -> Observation:
    """The last observed, finite reading in the committed input."""
    air = inputs.air
    observed = air.loc[(~air["is_missing"]) & np.isfinite(air["value"])]
    if observed.empty:
        raise ForecastError("the demo input carries no observed reading")
    row = observed.iloc[-1]
    return Observation(
        timestamp_utc=pd.Timestamp(row["timestamp_utc"]), value_ug_m3=float(row["value"])
    )


def half_widths(
    evaluation: dict[str, Any], level: float = 0.9
) -> dict[str, float]:
    """The published block-conformal half-width, in µg/m³, per horizon group.

    Read from ``interval_coverage`` where ``method == "block conformal"`` at ``level``;
    the published ``width`` is the full interval, so half of it is the band the chart
    draws around the line. Group names are the evaluation's, e.g. ``short (1-12 h)``.
    """
    widths: dict[str, float] = {}
    for row in evaluation.get("interval_coverage", []):
        if row.get("method") != "block conformal":
            continue
        if abs(float(row.get("level", -1.0)) - float(level)) > 1e-9:
            continue
        key = str(row["group"]).split(" ")[0]
        widths[key] = float(row["width"]) / 2.0
    missing = {"short", "long"} - set(widths)
    if missing:
        raise ForecastError(
            "the published evaluation has no block-conformal width at "
            f"level {level} for {sorted(missing)}"
        )
    return widths


@dataclass(frozen=True)
class Design:
    """The built feature table for the demo input, and the origin's row."""

    frame: pd.DataFrame
    stamps: pd.DatetimeIndex
    horizon: int

    def row(self, origin: pd.Timestamp) -> pd.Series:
        matches = np.flatnonzero(self.stamps == pd.Timestamp(origin))
        if len(matches) != 1:
            raise ForecastError(f"origin {origin} is not a row of the demo input")
        return self.frame.iloc[int(matches[0])]


@dataclass(frozen=True)
class Forecast:
    """One origin's forecast, or the reason there is none."""

    origin: pd.Timestamp
    status: str
    horizon: list[int]
    predictions: np.ndarray
    missing: tuple[str, ...]
    origin_value: float
    hours_since_observation: float
    last_observation: pd.Timestamp
    complete_origin: pd.Timestamp | None
    reason: str

    @property
    def ok(self) -> bool:
        return self.status == "ok"

    def table(self) -> pd.DataFrame:
        """The forecast as a table: one row per horizon, with the issue time."""
        if not self.ok:
            return pd.DataFrame(columns=["horizon", "target_utc", "prediction_ug_m3"])
        return pd.DataFrame(
            {
                "horizon": self.horizon,
                "target_utc": [self.origin + pd.Timedelta(hours=h) for h in self.horizon],
                "prediction_ug_m3": np.round(self.predictions, 2),
            }
        )


def design(
    config: Config, inputs: data.DemoInputs, *, payload: dict[str, Any] | None = None
) -> Design:
    """Build the W1 feature rows for the whole demo input, by the project's builder.

    The horizon only affects the *target* at tier W1 -- the weather is at or before the
    origin and the calendar block comes from the origin hour -- so one build serves all
    24 entries. :func:`_assert_columns` proves that rather than assuming it.
    """
    payload = payload or data.load_model(config)
    horizon = int(max(config.horizon_max, config.horizon_min))
    width = features.build_features(
        inputs.air,
        horizon=horizon,
        tier=config.models.benchmark_tier,
        config=config,
        drop_long_lags=config.features.drop_long_lags,
        weather=inputs.weather,
    )
    _assert_columns(width, payload)
    stamps = pd.DatetimeIndex(width[features.AIR_COLUMN]).tz_convert("UTC")
    return Design(frame=width, stamps=stamps, horizon=horizon)


def _assert_columns(width: pd.DataFrame, payload: dict[str, Any]) -> None:
    """Every artefact entry's columns must exist in the built row, in the artefact's order.

    A missing column is a bug in *this* wiring, not a decline: the decline rule is about
    NaN in a column the model was trained with. Confusing the two would let a wiring
    fault masquerade as stale data.
    """
    for entry in payload["entries"]:
        absent = [name for name in entry["columns"] if name not in width.columns]
        if absent:
            raise ForecastError(
                f"h={entry['horizon']}: the artefact needs {absent}, which the W1 builder "
                "did not produce. The app and the frozen model disagree about the feature "
                "set; refusing to build a partial row."
            )


def missing_columns(row: pd.Series, payload: dict[str, Any]) -> tuple[str, ...]:
    """Feature columns of this row that are not finite, in the artefact's own order."""
    absent: list[str] = []
    for entry in payload["entries"]:
        for name in entry["columns"]:
            value = row[name]
            if name not in absent and not np.isfinite(float(value)):
                absent.append(name)
    return tuple(absent)


def _reason(missing: tuple[str, ...], hours_since: float) -> str:
    """One sentence naming the missing input class, not just the column list."""
    if not missing:
        return ""
    lags = [name for name in missing if name.startswith("lag_")]
    windows = [name for name in missing if name.startswith(("roll_", "obs_share_"))]
    weather = [name for name in missing if name.startswith("w1_")]
    parts: list[str] = []
    if lags:
        parts.append(
            "the previous week is not fully observed: "
            + ", ".join(lags[:4])
            + (" ..." if len(lags) > 4 else "")
        )
    if windows:
        parts.append("a trailing window has no reading: " + ", ".join(windows[:3]))
    if weather:
        parts.append("reanalysis weather is missing at the origin hour: " + ", ".join(weather[:3]))
    if not parts:  # pragma: no cover - a non-lag column would have to be added
        parts.append("a feature is missing: " + ", ".join(missing[:3]))
    if np.isfinite(hours_since) and hours_since > 0:
        parts.append(f"the last observation was {int(hours_since)} h before the origin")
    return "; ".join(parts)


def predict_row(
    config: Config,
    design_row: pd.Series,
    payload: dict[str, Any],
) -> np.ndarray:
    """The 24 predictions, each from its own entry's columns and numbers."""
    values: list[float] = []
    for entry in payload["entries"]:
        columns = list(entry["columns"])
        matrix = design_row.loc[columns].to_numpy(dtype="float64").reshape(1, -1)
        values.append(float(final.artifact_predict(entry, matrix)[0]))
    order = np.argsort([int(entry["horizon"]) for entry in payload["entries"]])
    return np.asarray(values, dtype="float64")[order]


def forecast(
    config: Config,
    inputs: data.DemoInputs,
    origin: pd.Timestamp,
    *,
    payload: dict[str, Any] | None = None,
    design_table: Design | None = None,
) -> Forecast:
    """Forecast from ``origin``, or explain why the model declines."""
    payload = payload or data.load_model(config)
    design_table = design_table or design(config, inputs, payload=payload)
    origin = pd.Timestamp(origin)
    row = design_table.row(origin)
    missing = missing_columns(row, payload)
    order = sorted(int(entry["horizon"]) for entry in payload["entries"])
    hours_since = float(row["hours_since_observation"])
    last_observation = _last_observation(inputs, origin)
    origin_value = float(row["value"]) if "value" in row else float("nan")
    if not np.isfinite(origin_value):
        # The origin hour can itself be a gap: the model needs the previous 168 hours, not
        # the origin reading. Report the newest observed value at or before it, so the
        # number the page shows is a reading the record actually holds.
        origin_value = float(
            inputs.air.loc[inputs.air["timestamp_utc"] == last_observation, "value"].iloc[0]
        )
    complete = None if missing else origin
    return Forecast(
        origin=origin,
        status="ok" if not missing else "declined",
        horizon=order,
        predictions=predict_row(config, row, payload) if not missing else np.asarray([]),
        missing=missing,
        origin_value=origin_value,
        hours_since_observation=hours_since,
        last_observation=last_observation,
        complete_origin=complete,
        reason=_reason(missing, hours_since),
    )


def _last_observation(inputs: data.DemoInputs, origin: pd.Timestamp) -> pd.Timestamp:
    """The newest observed air hour at or before ``origin``."""
    air = inputs.air
    observed = air.loc[(air["timestamp_utc"] <= origin) & (~air["is_missing"])]
    if observed.empty:
        raise ForecastError(f"no observation at or before {origin}")
    return pd.Timestamp(observed["timestamp_utc"].iloc[-1])


def freshest_complete_origin(
    config: Config,
    inputs: data.DemoInputs,
    *,
    payload: dict[str, Any] | None = None,
    design_table: Design | None = None,
    at_or_before: pd.Timestamp | None = None,
) -> pd.Timestamp | None:
    """The most recent origin at or before ``at_or_before`` whose row is complete."""
    payload = payload or data.load_model(config)
    design_table = design_table or design(config, inputs, payload=payload)
    limit = pd.Timestamp(at_or_before) if at_or_before is not None else inputs.origin
    candidates = [stamp for stamp in inputs.origins() if stamp <= limit]
    for stamp in reversed(candidates):
        row = design_table.row(stamp)
        if not missing_columns(row, payload):
            return stamp
    return None


def clock(
    config: Config,
    inputs: data.DemoInputs,
    *,
    payload: dict[str, Any] | None = None,
    design_table: Design | None = None,
) -> pd.DataFrame:
    """The selectable origins with their status -- the walk-back the reader can see.

    Returns one row per offered origin: the timestamp, whether the model serves it, and
    the first missing column. This is the table behind the Forecast page's decline
    demonstration: the reader can see the boundary rather than take it on trust.
    """
    payload = payload or data.load_model(config)
    design_table = design_table or design(config, inputs, payload=payload)
    rows: list[dict[str, Any]] = []
    for stamp in inputs.origins():
        row = design_table.row(stamp)
        missing = missing_columns(row, payload)
        rows.append(
            {
                "origin_utc": stamp,
                "status": "served" if not missing else "declined",
                "first_missing": missing[0] if missing else "",
                "missing_columns": len(missing),
                "age_hours": float((inputs.origin - stamp) / pd.Timedelta(hours=1)),
            }
        )
    return pd.DataFrame(rows)


def decline_example(
    config: Config,
    inputs: data.DemoInputs,
    *,
    payload: dict[str, Any] | None = None,
    design_table: Design | None = None,
) -> Forecast | None:
    """The nearest origin before the demo one that the model declines.

    §4.4's claim is concrete -- eleven hours earlier the history is already incomplete --
    and this function finds it rather than hard-coding it, so the page states what the
    record says even if the record is recollected.
    """
    payload = payload or data.load_model(config)
    design_table = design_table or design(config, inputs, payload=payload)
    for stamp in reversed([s for s in inputs.origins() if s < inputs.origin]):
        result = forecast(
            config, inputs, stamp, payload=payload, design_table=design_table
        )
        if not result.ok:
            return result
    return None


def demonstration(config: Config | None = None) -> dict[str, Any]:
    """Everything the Forecast page needs, in one object, so it is testable offline."""
    config = config or load_config()
    inputs = data.load_demo_inputs(config)
    payload = data.load_model(config)
    design_table = design(config, inputs, payload=payload)
    result = forecast(
        config, inputs, inputs.origin, payload=payload, design_table=design_table
    )
    return {
        "inputs": inputs,
        "model": payload,
        "design": design_table,
        "forecast": result,
        "clock": clock(config, inputs, payload=payload, design_table=design_table),
        "declined": decline_example(
            config, inputs, payload=payload, design_table=design_table
        ),
        "freshest_complete": freshest_complete_origin(
            config, inputs, payload=payload, design_table=design_table
        ),
    }
