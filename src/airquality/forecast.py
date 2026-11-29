"""The vertical slice: one command from the cleaned layer to a 24-hour forecast.

After P4 the pipeline produces a forecast from the bundled artefacts, so every later
phase improves a working system instead of assembling one.

What this is, and what it is not
--------------------------------
It is a **demonstration on bundled artefacts**: a 24-hour forecast for the primary
station, issued at a stated origin, produced by a named baseline. It is **not a live
service**. The archive's edge is 2026-11-08, the forecast origin is the newest hour whose
previous week the record completes, and XKDR's data is published as received, without
warranty -- so no claim is made that these values describe the air now, or tomorrow.

The forecast is deliberately a baseline: persistence, seasonal persistence or the
training climatology. A tuned model belongs to P5, and shipping a plausible-looking
number here would hide how much of the final result came from the baseline rather
than from the work.

Note the dates: the demo origin is at the end of the record (2026), while the
evaluated test window ends 2024-08-31. They are different periods and are never
conflated -- this path touches no test-window statistic, and the frozen window is
not evaluated here at all.
"""

from __future__ import annotations

import logging
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from airquality import baselines, clean, features, guard  # noqa: E402
from airquality.config import Config, load_config  # noqa: E402

PHASE = "P4"

logger = logging.getLogger(__name__)

DEFAULT_MODEL = "persistence"
FIGURE_NAME = "07_forecast_site_113.png"
CONTEXT_HOURS = 72

STALE_NOTE = (
    "Demonstration on bundled artefacts, not a live service. The record ends "
    "2026-11-08 and XKDR data is published as received, without warranty."
)


class ForecastError(ValueError):
    """The requested origin cannot be forecast from the cleaned layer."""


def last_observed_origin(frame: pd.DataFrame) -> pd.Timestamp:
    """The latest hour of the record with an observed value."""
    observed = frame.loc[~frame["is_missing"]]
    if observed.empty:
        raise ForecastError("the cleaned layer has no observed hours to forecast from")
    return pd.Timestamp(observed[features.AIR_COLUMN].max())


def forecast(
    origin: pd.Timestamp | str | None = None,
    horizon_hours: int | None = None,
    *,
    model: str = DEFAULT_MODEL,
    config: Config | None = None,
) -> pd.DataFrame:
    """A 24-hour forecast issued at ``origin``, built only from data at or before it.

    One row per horizon with ``origin_utc``, ``target_utc``, ``horizon``,
    ``prediction``, ``observed`` (NaN beyond the record) and ``model``.
    """
    config = config or load_config()
    if model not in baselines.MODEL_NAMES:
        raise ForecastError(f"unknown forecast model {model!r}; have {baselines.MODEL_NAMES}")

    station = config.station_primary.station_id
    frame = clean.read_interim_series(config, station, config.target_parameter)
    stamps = pd.DatetimeIndex(frame[features.AIR_COLUMN]).tz_convert("UTC")
    resolution = horizon_hours or config.horizon_max

    if origin is None:
        issued = last_observed_origin(frame).tz_convert("UTC")
    else:
        issued = pd.Timestamp(origin)
        if issued.tzinfo is None:
            issued = issued.tz_localize(config.local_timezone)
        issued = issued.tz_convert("UTC")
    if issued not in stamps:
        raise ForecastError(
            f"origin {issued.isoformat()} is not an hour on the cleaned grid; "
            "pick an hour between the first and last observed reading"
        )

    position = int(stamps.get_loc(issued))
    origins = features.origin_series(frame, config)
    targets = features.target_series(frame, config)
    horizons = list(range(1, resolution + 1))
    target_stamps = pd.DatetimeIndex([issued + pd.Timedelta(hours=h) for h in horizons])

    if model == "persistence":
        prediction = np.full(len(horizons), float(origins.iloc[position]))
    elif model == "seasonal_persistence":
        # y[t+h-168]: a past value, 144-167 hours back at h <= 24.
        prediction = np.array(
            [
                float(origins.iloc[position + h - 168]) if position + h - 168 >= 0 else np.nan
                for h in horizons
            ]
        )
    else:
        # The climatology is a training-period statistic, so it is computed through
        # the guard: no test-window hour can enter it.
        table = baselines.climatology_table(
            guard.training_frame(frame, config=config), config
        )
        prediction = baselines.climatology_values(target_stamps, table, config)

    observed = np.array(
        [
            float(targets.iloc[position + h]) if position + h < len(targets) else np.nan
            for h in horizons
        ]
    )
    return pd.DataFrame(
        {
            "origin_utc": issued,
            "target_utc": target_stamps,
            "horizon": np.int16(horizons),
            "prediction": prediction,
            "observed": observed,
            "model": model,
        }
    )


def figure_forecast(
    forecast_frame: pd.DataFrame, frame: pd.DataFrame, config: Config, path: Path
) -> Path:
    """The last observed hours, the forecast, and the targets where they exist."""
    issued = pd.Timestamp(forecast_frame["origin_utc"].iloc[0]).tz_convert(config.local_timezone)
    stamps = pd.DatetimeIndex(frame[features.AIR_COLUMN]).tz_convert(config.local_timezone)
    observed = frame["value"].to_numpy(dtype="float64")
    context = (stamps >= issued - pd.Timedelta(hours=CONTEXT_HOURS)) & (stamps <= issued)
    targets = pd.DatetimeIndex(forecast_frame["target_utc"]).tz_convert(config.local_timezone)

    figure, axes = plt.subplots(figsize=(9, 4.4))
    axes.plot(stamps[context], observed[context], color="#1f4e79", marker=".", linewidth=1.2,
              label="observed (cleaned)")
    axes.plot(targets, forecast_frame["prediction"].to_numpy(), color="#b03a2e", marker="o",
              linewidth=1.4, label=f"forecast: {forecast_frame['model'].iloc[0]}")
    if forecast_frame["observed"].notna().any():
        axes.plot(targets, forecast_frame["observed"].to_numpy(), color="#7d3c98",
                  linestyle="--", marker=".", linewidth=1.0, label="observed targets")
    axes.axvline(issued, color="#888888", linestyle=":", linewidth=1.0)
    axes.set_ylabel("PM2.5 (ug/m3)")
    axes.set_title(
        f"{config.station_primary.station_id}: 24-hour demonstration forecast "
        f"from {issued:%Y-%m-%d %H:%M} IST"
    )
    axes.legend(frameon=False, fontsize=8)
    figure.autofmt_xdate()
    path.parent.mkdir(parents=True, exist_ok=True)
    figure.tight_layout()
    figure.savefig(path, dpi=120)
    plt.close(figure)
    return path


def run(
    config: Config | None = None,
    *,
    origin: pd.Timestamp | str | None = None,
    model: str = DEFAULT_MODEL,
    horizon_hours: int | None = None,
    output: Path | None = None,
) -> tuple[pd.DataFrame, Path]:
    """Produce the forecast and its figure. Returns ``(forecast, figure_path)``."""
    config = config or load_config()
    frame = clean.read_interim_series(
        config, config.station_primary.station_id, config.target_parameter
    )
    result = forecast(origin, horizon_hours, model=model, config=config)
    path = figure_forecast(
        result, frame, config, output or (config.paths.figures / FIGURE_NAME)
    )
    return result, path
