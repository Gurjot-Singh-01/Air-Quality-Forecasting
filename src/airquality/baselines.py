"""Three honest baselines -- and a labelled smoke test that is not a fourth.

1. **Persistence**, ``y[t+h] = y[t]``. The benchmark every learned model must beat.
   The EDA measured r = 0.93 at lag 1 h, so at short horizons this is strong, and a
   model that cannot beat it has learned nothing about this station.
2. **Seasonal persistence**, ``y[t+h] = y[t+h-168]``: the same hour last week. At
   h <= 24 this is always a *past* value (144-167 hours back), so it respects the
   origin rule while offering a shape persistence cannot.
3. **Training climatology**: the median, over the fold's training set only, of the
   values in that (local hour of day x local month) cell. No signal at all beyond
   the calendar -- the floor a real model has to clear.

Plus ``ridge_w0``: a ridge regression on the W0 block, present only to prove the
feature matrix and the training loop run end to end on real data. **It is a smoke
test, not a benchmark result.** P5 owns the model comparison, the feature-set
search and tuning; nothing here is tuned, and the number must never appear in a
model table.

Every function returns the same long frame -- one row per (origin, horizon) with
``origin_utc``, ``target_utc``, ``horizon``, ``model``, ``y_origin``, ``y`` and
``yhat`` -- because a metric function that has to know which model it is scoring is
a metric function that will eventually score them differently.
"""

from __future__ import annotations

import logging

import numpy as np
import pandas as pd

from airquality import features
from airquality.config import Config, load_config

PHASE = "P4"

logger = logging.getLogger(__name__)

MODEL_NAMES = ("persistence", "seasonal_persistence", "climatology")
SMOKE_MODEL = "ridge_w0"

PREDICTION_COLUMNS = (
    "origin_utc",
    "target_utc",
    "horizon",
    "model",
    "y_origin",
    "y",
    "yhat",
)


class BaselineError(ValueError):
    """A baseline was asked for something it cannot produce."""


def empty_predictions() -> pd.DataFrame:
    """An empty prediction frame with the right dtypes, for honest zero-row results."""
    return pd.DataFrame(
        {
            "origin_utc": pd.Series(dtype="datetime64[us, UTC]"),
            "target_utc": pd.Series(dtype="datetime64[us, UTC]"),
            "horizon": pd.Series(dtype="int16"),
            "model": pd.Series(dtype="str"),
            "y_origin": pd.Series(dtype="float64"),
            "y": pd.Series(dtype="float64"),
            "yhat": pd.Series(dtype="float64"),
        }
    )


# --------------------------------------------------------------------------
# climatology
# --------------------------------------------------------------------------
def climatology_table(train_frame: pd.DataFrame, config: Config) -> pd.Series:
    """Median of the training-period target by (local month, local hour of day).

    Built from ``target_series`` so a censored or stuck hour is not a climatology
    observation either -- the same rule as everywhere else, applied once.
    """
    values = features.target_series(train_frame, config)
    local = pd.DatetimeIndex(train_frame[features.AIR_COLUMN]).tz_convert(config.local_timezone)
    table = pd.DataFrame(
        {"month": local.month, "hour": local.hour, "value": values.to_numpy()}
    ).dropna()
    if table.empty:
        raise BaselineError("climatology needs at least one observed training hour")
    return table.groupby(["month", "hour"])["value"].median()


def climatology_values(
    stamps: pd.DatetimeIndex, table: pd.Series, config: Config
) -> np.ndarray:
    """Look up the climatology for each target hour, by its local month and hour."""
    local = pd.DatetimeIndex(stamps).tz_convert(config.local_timezone)
    keys = pd.MultiIndex.from_arrays([local.month.to_numpy(), local.hour.to_numpy()])
    return table.reindex(keys).to_numpy(dtype="float64")


# --------------------------------------------------------------------------
# the baselines
# --------------------------------------------------------------------------
def predictions(
    frame: pd.DataFrame,
    *,
    horizon: int,
    model: str = "persistence",
    config: Config | None = None,
    train_frame: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """One long prediction frame for a baseline at one horizon.

    Every origin of ``frame`` appears; the target is NaN where the hour was not
    observed (never filled). The caller decides the split window -- this function
    knows only about the series, which keeps the purge rule in one place.
    """
    config = config or load_config()
    if model not in MODEL_NAMES:
        raise BaselineError(f"unknown baseline {model!r}; have {MODEL_NAMES}")

    stamps = pd.DatetimeIndex(frame[features.AIR_COLUMN]).tz_convert("UTC")
    origin_values = features.origin_series(frame, config)
    target_values = features.target_series(frame, config)
    target_stamps = stamps + pd.Timedelta(hours=horizon)

    if model == "persistence":
        yhat = origin_values.to_numpy(dtype="float64")
    elif model == "seasonal_persistence":
        # y[t+h-168]: a backward shift by (168 - h) rows, i.e. 144..167 hours
        # before the origin. Never a future value, at any horizon in 1..24.
        yhat = origin_values.shift(168 - horizon).to_numpy(dtype="float64")
    else:
        if train_frame is None:
            raise BaselineError(
                "climatology is a training-set statistic: pass the fold's train_frame, "
                "never the frame being predicted"
            )
        table = climatology_table(train_frame, config)
        yhat = climatology_values(target_stamps, table, config)

    return pd.DataFrame(
        {
            "origin_utc": stamps,
            "target_utc": target_stamps,
            "horizon": np.int16(horizon),
            "model": model,
            "y_origin": origin_values.to_numpy(dtype="float64"),
            "y": target_values.shift(-horizon).to_numpy(dtype="float64"),
            "yhat": np.asarray(yhat, dtype="float64"),
        },
        columns=list(PREDICTION_COLUMNS),
    )


def all_baselines(
    frame: pd.DataFrame,
    horizons: tuple[int, ...] | list[int],
    *,
    config: Config | None = None,
    train_frame: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """Every baseline at every requested horizon, stacked into one frame."""
    config = config or load_config()
    blocks = [
        predictions(
            frame, horizon=horizon, model=model, config=config, train_frame=train_frame
        )
        for model in MODEL_NAMES
        for horizon in horizons
    ]
    return pd.concat(blocks, ignore_index=True) if blocks else empty_predictions()


# --------------------------------------------------------------------------
# W2-deployable: the lead rule as a function, not a comment
# --------------------------------------------------------------------------
def deployable_w2(
    w1: pd.DataFrame, w2: pd.DataFrame, *, lead_hours: int
) -> pd.DataFrame:
    """Combine a W1 and an inside-the-lead W2 model into the deployable framing.

    Inside the lead the W2 prediction is used; beyond it the **W1 prediction is
    reused unchanged** -- not retrained, not imputed from the last W2 value, not
    blended. That is the tier plan's §4 rule, and stating it as a function is what
    lets a test assert it instead of trusting it.
    """
    keys = ["origin_utc", "horizon"]
    merged = w1.merge(w2, on=keys, how="left", suffixes=("_w1", "_w2"))
    inside = merged["horizon"] <= lead_hours
    merged["target_utc"] = merged["target_utc_w1"]
    merged["model"] = "W2-deployable"
    merged["yhat"] = np.where(inside, merged["yhat_w2"], merged["yhat_w1"])
    for column in ("y", "y_origin"):
        merged[column] = merged[f"{column}_w1"]
    return merged.loc[:, list(PREDICTION_COLUMNS)]


# --------------------------------------------------------------------------
# the smoke test (not a benchmark)
# --------------------------------------------------------------------------
def ridge_w0(
    frame: pd.DataFrame,
    *,
    horizon: int,
    config: Config | None = None,
    train_window: tuple[pd.Timestamp, pd.Timestamp],
    val_window: tuple[pd.Timestamp, pd.Timestamp],
    alpha: float = 1.0,
) -> pd.DataFrame:
    """Ridge on the W0 block, fitted on ``train_window`` and scored on ``val_window``.

    Deliberately dull: no tuning, no feature selection, no horizon strategy. It
    exists so that "the feature matrix is finite, the target is aligned, and a fit
    runs" is a checked fact rather than a hope. Rows with any missing W0 column are
    dropped (listwise) because ridge cannot consume NaN -- the missingness features
    are in the block, the missing values are not imputed.
    """
    # Lazy import: scikit-learn costs ~1 s to import and is already a project
    # dependency (models.py, P5), so no new dependency is introduced here.
    from sklearn.linear_model import Ridge
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    config = config or load_config()
    plan = features.feature_plan(config, tier="W0", horizon=horizon)
    train = features.matrix(
        frame, horizon=horizon, tier="W0", config=config, window=train_window
    )
    valid = features.matrix(
        frame, horizon=horizon, tier="W0", config=config, window=val_window
    )
    columns = [name for name in plan.feature_columns if name in train.columns]
    train = train.dropna(subset=[*columns, features.TARGET_COLUMN])
    valid = valid.dropna(subset=[*columns, features.TARGET_COLUMN])
    if train.empty or valid.empty:
        return empty_predictions()

    model = make_pipeline(StandardScaler(), Ridge(alpha=alpha))
    model.fit(train[columns].to_numpy(dtype="float64"), train[features.TARGET_COLUMN])
    yhat = model.predict(valid[columns].to_numpy(dtype="float64"))
    return pd.DataFrame(
        {
            "origin_utc": pd.DatetimeIndex(valid[features.AIR_COLUMN]),
            "target_utc": pd.DatetimeIndex(valid[features.TARGET_TIME_COLUMN]),
            "horizon": np.int16(horizon),
            "model": SMOKE_MODEL,
            "y_origin": valid["lag_1"].to_numpy(dtype="float64"),
            "y": valid[features.TARGET_COLUMN].to_numpy(dtype="float64"),
            "yhat": np.asarray(yhat, dtype="float64"),
        },
        columns=list(PREDICTION_COLUMNS),
    )
