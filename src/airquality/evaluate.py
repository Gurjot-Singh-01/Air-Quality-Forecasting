"""Evaluation: per-horizon metrics, and the event metric that actually matters.

Two things are easy to get wrong here, and both are guarded rather than remembered.

**The horizon profile, not an average.** Skill at h = 1 and h = 24 differ, and the
EDA showed a winter peak (monthly median 130 ug/m3 in January against 41 in July)
and a strong diurnal cycle. A pooled mean over 24 horizons and 12 months describes
no hour anyone will ever forecast, so every table below is per horizon and the
seasonal breakdown is reported beside it.

**The exceedance definition.** India's NAAQS PM2.5 standard (CPCB, 18 Nov 2009) is a
**24-hour mean above 60 ug/m3**. A single hourly value above 60 is *not* an
exceedance, so:

* ``exceedance_metrics`` uses the 24-hour rolling mean of the actual series as the
  label, and the *deployable* 24-hour mean prediction built from the forecast:
  for horizon ``h`` at origin ``t`` it averages the ``24 - h`` observed hours
  ``t + h - 23 .. t`` (all at or before the origin) with the forecasts for
  ``t + 1 .. t + h``. That is what an operator would actually compute, and it is
  the only way one hourly forecast becomes a 24-hour-mean statement.
* ``instantaneous_rates`` reports the hourly above-60 rate and is labelled
  "instantaneous" everywhere it appears.
* ``daily_exceedance`` compares the counts of exceedance *days*, because a day is
  the unit the standard is written in.

Nothing here touches the frozen test window. :func:`score` puts
:func:`airquality.guard.assert_no_test_window` on the evaluation path itself, so an
evaluator handed a test-window row raises instead of producing a number.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from airquality import baselines, clean, features, guard, splits  # noqa: E402
from airquality.config import Config, load_config  # noqa: E402

PHASE = "P4"

logger = logging.getLogger(__name__)

REPORT_DIR = "baselines"
REPORT_NAME = "evaluation_validation.md"
NUMBERS_NAME = "evaluation_validation.json"
FIGURE_NAME = "08_horizon_profile.png"

#: A day counts as evaluable for the daily metric only with this share of its
#: hours present. 18 of 24 = 75 %, stated here rather than buried in a call.
MIN_DAY_HOURS = 18


# --------------------------------------------------------------------------
# point metrics
# --------------------------------------------------------------------------
def _r2(actual: np.ndarray, predicted: np.ndarray) -> float:
    residual = float(np.sum((actual - predicted) ** 2))
    total = float(np.sum((actual - actual.mean()) ** 2))
    if total <= 0.0:
        return float("nan")
    return 1.0 - residual / total


def _skill(mse: float, persistence_mse: float) -> float:
    """``1 - MSE/MSE_persistence``, with the degenerate cases stated.

    If persistence has zero error there is nothing to improve on and skill is
    undefined (NaN), not 0/0 dressed up as a number. On real data persistence error
    is never zero, which is why the baseline tables show 0.00 for persistence.
    """
    if persistence_mse > 0.0:
        return 1.0 - mse / persistence_mse
    return float("nan")


def _points(group: pd.DataFrame) -> dict[str, float]:
    actual = group["y"].to_numpy(dtype="float64")
    predicted = group["yhat"].to_numpy(dtype="float64")
    origin = group["y_origin"].to_numpy(dtype="float64")
    error = actual - predicted
    mse = float(np.mean(error**2))
    persistence_mse = float(np.nanmean((actual - origin) ** 2))
    return {
        "rows": int(len(group)),
        "mae": float(np.mean(np.abs(error))),
        "rmse": float(np.sqrt(mse)),
        "bias": float(np.mean(error)),
        "r2": _r2(actual, predicted),
        # Skill is defined against persistence on exactly these rows:
        # 1 - MSE(model) / MSE(persistence); positive beats persistence.
        #
        # **Which persistence** matters, and it is not the same one in every table.
        # ``y_origin`` is the persistence value carried forward from the newest
        # observation *this arm* was allowed to see:
        #
        # * the learned arms get ``lag_1`` -- the value one hour before the origin,
        #   because that is the freshest feature in their design;
        # * the baseline arms get the origin hour's own value.
        #
        # So a learned arm's skill answers "given the information the model had, how
        # much better is it than carrying that value forward", while the MAE columns
        # are compared against the *stronger* baseline in the table (the origin
        # hour's value). The two do not reconcile by arithmetic, and the reports say
        # so where they quote a skill: docs/evaluation_report.md section 2.1.
        "skill_vs_persistence": _skill(mse, persistence_mse),
    }


def score(
    predictions: pd.DataFrame,
    *,
    config: Config | None = None,
    column: str = "origin_utc",
    final_test: bool = False,
) -> pd.DataFrame:
    """Per-horizon MAE, RMSE, bias, R^2 and skill against persistence, per model.

    ``R^2`` is the standard coefficient of determination over the evaluated rows
    (1 - SSE/SST), and ``skill_vs_persistence`` is 1 - MSE/MSE_persistence. Both are
    defined here because "skill" is used loosely in the literature and a number
    without its definition is not a result.

    ``final_test=True`` is the P7 path: the guard then asserts that every row lies
    **inside** the frozen window (and that its target does too) instead of refusing
    test-window rows. It is a named argument with no default-on behaviour, and the
    ordinary call raises exactly as before -- so no other phase can reach the frozen
    window by forgetting to set something.
    """
    config = config or load_config()
    if final_test:
        guard.assert_final_test_window(predictions, column=column, config=config)
        if "target_utc" in predictions.columns:
            guard.assert_final_test_window(predictions, column="target_utc", config=config)
    else:
        guard.assert_no_test_window(predictions, column=column, config=config)
    usable = predictions.loc[predictions["y"].notna() & predictions["yhat"].notna()]
    if usable.empty:
        return pd.DataFrame(
            columns=[
                "model",
                "horizon",
                "rows",
                "mae",
                "rmse",
                "bias",
                "r2",
                "skill_vs_persistence",
            ]
        )
    rows: list[dict[str, Any]] = []
    for (model, horizon), group in usable.groupby(["model", "horizon"], sort=True):
        record = {"model": str(model), "horizon": int(horizon), **_points(group)}
        rows.append(record)
    return pd.DataFrame(rows).sort_values(["model", "horizon"]).reset_index(drop=True)


def add_season(predictions: pd.DataFrame, config: Config) -> pd.DataFrame:
    """Attach the configured season name, taken from the **target** hour."""
    local = pd.DatetimeIndex(predictions["target_utc"]).tz_convert(config.local_timezone)
    month = pd.Series(local.month, index=predictions.index)
    label = pd.Series("other", index=predictions.index, dtype="object")
    for name, months in config.seasons.items():
        label[month.isin(months)] = name
    return predictions.assign(season=label)


def seasonal_metrics(predictions: pd.DataFrame, config: Config) -> pd.DataFrame:
    """MAE, RMSE and rows per season per horizon (the pooled mean hides the peak)."""
    data = predictions.loc[predictions["y"].notna() & predictions["yhat"].notna()].copy()
    if data.empty:
        return pd.DataFrame(columns=["model", "season", "horizon", "rows", "mae", "rmse"])
    data = add_season(data, config)
    grouped = data.groupby(["model", "season", "horizon"], sort=True)
    rows = []
    for (model, season, horizon), group in grouped:
        error = group["y"].to_numpy() - group["yhat"].to_numpy()
        rows.append(
            {
                "model": str(model),
                "season": str(season),
                "horizon": int(horizon),
                "rows": int(len(group)),
                "mae": float(np.mean(np.abs(error))),
                "rmse": float(np.sqrt(np.mean(error**2))),
            }
        )
    return pd.DataFrame(rows)


# --------------------------------------------------------------------------
# exceedance: the 24-hour mean, never a single hour
# --------------------------------------------------------------------------
def actual_rolling_mean(frame: pd.DataFrame, config: Config) -> pd.Series:
    """24-hour rolling mean of the actual target series, indexed by the UTC grid.

    ``min_periods`` equals the window: a mean over a partly missing day is not a
    24-hour mean and is left NaN rather than computed from whatever happened to be
    there.
    """
    window = config.thresholds.rolling_window_hours
    values = features.target_series(frame, config)
    rolling = values.rolling(window, min_periods=window).mean()
    return pd.Series(
        rolling.to_numpy(dtype="float64"), index=pd.DatetimeIndex(frame[features.AIR_COLUMN])
    )


def predicted_rolling_mean(
    predictions: pd.DataFrame, frame: pd.DataFrame, config: Config
) -> pd.Series:
    """The deployable 24-hour mean a forecast at each origin implies for its target.

    For a target at ``t + h`` the window is ``t + h - 23 .. t + h``: ``24 - h``
    observed hours (all at or before ``t``) plus the forecasts for ``t + 1 .. t + h``.
    Valid only when every observed hour in the pre-origin part is present and every
    forecast up to ``h`` is finite -- a partial window is not a 24-hour mean.
    """
    window = config.thresholds.rolling_window_hours
    if predictions.index.has_duplicates:
        # A prediction frame is a concat over folds, models and horizons, so its
        # index is not a key. Every alignment below is positional for that reason.
        predictions = predictions.reset_index(drop=True)
    values = features.target_series(frame, config)
    grid = pd.DatetimeIndex(frame[features.AIR_COLUMN])
    position = pd.Series(np.arange(len(grid)), index=grid)

    observed = values.notna().to_numpy()
    filled = values.fillna(0.0).to_numpy(dtype="float64")
    prefix_sum = np.concatenate([[0.0], np.cumsum(filled)])
    prefix_count = np.concatenate([[0.0], np.cumsum(observed)]).astype("float64")

    origin_pos = position.reindex(pd.DatetimeIndex(predictions["origin_utc"])).to_numpy()
    target_pos = position.reindex(pd.DatetimeIndex(predictions["target_utc"])).to_numpy()
    known = ~(np.isnan(origin_pos) | np.isnan(target_pos))
    origin_pos = np.nan_to_num(origin_pos).astype(int)
    target_pos = np.nan_to_num(target_pos).astype(int)

    start = target_pos - (window - 1)
    start_clipped = np.clip(start, 0, None)
    observed_sum = prefix_sum[origin_pos + 1] - prefix_sum[start_clipped]
    observed_count = prefix_count[origin_pos + 1] - prefix_count[start_clipped]
    expected_observed = window - predictions["horizon"].to_numpy()

    # Cumulative forecast sum over horizons 1..h for the same origin. Sorted by
    # (origin, horizon) and carried positionally, because a prediction frame's index
    # is not unique after a concat over folds, models and horizons.
    work = pd.DataFrame(
        {
            "origin": predictions["origin_utc"].to_numpy(),
            "model": predictions["model"].to_numpy(),
            "horizon": predictions["horizon"].to_numpy(),
            "yhat": predictions["yhat"].to_numpy(dtype="float64"),
            "position": np.arange(len(predictions)),
        }
    ).sort_values(["origin", "model", "horizon"], kind="mergesort")
    by_run = work.groupby(["origin", "model"], sort=False)
    work["forecast_sum"] = by_run["yhat"].cumsum(skipna=False)
    work["forecast_count"] = (
        work["yhat"].notna().astype("int64").groupby(
            [work["origin"], work["model"]], sort=False
        ).cumsum()
    )
    work = work.sort_values("position")
    forecast_sum = work["forecast_sum"].to_numpy(dtype="float64")
    forecast_count = work["forecast_count"].to_numpy(dtype="int64")

    horizon = predictions["horizon"].to_numpy()
    valid = (
        known
        & (start >= 0)
        & (observed_count == expected_observed)
        & (forecast_count == horizon)
        & np.isfinite(forecast_sum)
    )
    mean = (observed_sum + forecast_sum) / float(window)
    return pd.Series(np.where(valid, mean, np.nan), index=predictions.index)


def _confusion(actual: pd.Series, predicted: pd.Series) -> dict[str, float]:
    both = actual.notna() & predicted.notna()
    truth = actual[both].astype(bool).to_numpy()
    guess = predicted[both].astype(bool).to_numpy()
    tp = int(np.sum(truth & guess))
    fp = int(np.sum(~truth & guess))
    fn = int(np.sum(truth & ~guess))
    tn = int(np.sum(~truth & ~guess))
    precision = tp / (tp + fp) if tp + fp else float("nan")
    recall = tp / (tp + fn) if tp + fn else float("nan")
    f1 = (
        2 * precision * recall / (precision + recall)
        if np.isfinite(precision) and np.isfinite(recall) and precision + recall > 0
        else float("nan")
    )
    return {
        "rows": int(both.sum()),
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "tn": tn,
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "actual_rate": float(truth.mean()) if len(truth) else float("nan"),
        "predicted_rate": float(guess.mean()) if len(guess) else float("nan"),
    }


def exceedance_metrics(
    predictions: pd.DataFrame, frame: pd.DataFrame, config: Config
) -> pd.DataFrame:
    """Precision, recall, F1 and the confusion counts for the 24-hour-mean event."""
    threshold = config.thresholds.naaqs_pm25_24h
    actual_mean = actual_rolling_mean(frame, config)
    data = predictions.assign(
        actual_mean=actual_mean.reindex(pd.DatetimeIndex(predictions["target_utc"])).to_numpy(),
        predicted_mean=predicted_rolling_mean(predictions, frame, config).to_numpy(),
    )
    data["actual_event"] = np.where(
        data["actual_mean"].notna(), data["actual_mean"] > threshold, np.nan
    )
    data["predicted_event"] = np.where(
        data["predicted_mean"].notna(), data["predicted_mean"] > threshold, np.nan
    )
    rows = []
    for (model, horizon), group in data.groupby(["model", "horizon"], sort=True):
        rows.append(
            {
                "model": str(model),
                "horizon": int(horizon),
                **_confusion(group["actual_event"], group["predicted_event"]),
            }
        )
    return pd.DataFrame(rows)


def instantaneous_rates(predictions: pd.DataFrame, config: Config) -> pd.DataFrame:
    """The **hourly** above-60 rate. Labelled instantaneous: it is not an exceedance."""
    threshold = config.thresholds.naaqs_pm25_24h
    # Both the actual and the predicted side must be present. A NaN forecast
    # compares False against the threshold, which would score "no forecast" as
    # "below the threshold" and inflate the true-negative count. The daily and
    # 24-hour-mean metrics already require both sides; this one must too.
    data = predictions.loc[predictions["y"].notna() & predictions["yhat"].notna()].copy()
    data["actual_instantaneous"] = data["y"] > threshold
    data["predicted_instantaneous"] = data["yhat"] > threshold
    rows = []
    for (model, horizon), group in data.groupby(["model", "horizon"], sort=True):
        record = {
            "model": str(model),
            "horizon": int(horizon),
            "rows": int(len(group)),
            "actual_rate": float(group["actual_instantaneous"].mean()),
            "predicted_rate": float(group["predicted_instantaneous"].mean()),
        }
        record.update(
            {
                f"instantaneous_{key}": value
                for key, value in _confusion(
                    group["actual_instantaneous"].astype("float64"),
                    group["predicted_instantaneous"].astype("float64"),
                ).items()
            }
        )
        rows.append(record)
    return pd.DataFrame(rows)


def daily_exceedance(
    predictions: pd.DataFrame, config: Config, *, min_hours: int = MIN_DAY_HOURS
) -> pd.DataFrame:
    """Exceedance **days**: the daily mean above 60, counted as days, not hours."""
    threshold = config.thresholds.naaqs_pm25_24h
    data = predictions.loc[predictions["y"].notna() & predictions["yhat"].notna()].copy()
    if data.empty:
        return pd.DataFrame()
    data["day"] = pd.DatetimeIndex(data["target_utc"]).tz_convert(
        config.local_timezone
    ).normalize()
    grouped = (
        data.groupby(["model", "horizon", "day"], sort=True)
        .agg(actual_mean=("y", "mean"), predicted_mean=("yhat", "mean"), hours=("y", "size"))
        .reset_index()
    )
    grouped = grouped.loc[grouped["hours"] >= min_hours]
    rows = []
    for (model, horizon), block in grouped.groupby(["model", "horizon"], sort=True):
        record = {
            "model": str(model),
            "horizon": int(horizon),
            "days": int(len(block)),
            "days_actual": int((block["actual_mean"] > threshold).sum()),
            "days_predicted": int((block["predicted_mean"] > threshold).sum()),
        }
        record.update(
            _confusion(
                (block["actual_mean"] > threshold).astype("float64"),
                (block["predicted_mean"] > threshold).astype("float64"),
            )
        )
        rows.append(record)
    return pd.DataFrame(rows)


# --------------------------------------------------------------------------
# assembling the validation-fold predictions
# --------------------------------------------------------------------------
def fold_predictions(
    frame: pd.DataFrame,
    folds: tuple[splits.Fold, ...],
    *,
    config: Config,
    horizons: tuple[int, ...] | list[int],
    models: tuple[str, ...] = baselines.MODEL_NAMES,
    include_smoke: bool = False,
) -> pd.DataFrame:
    """Out-of-fold predictions on validation windows only.

    A fold's training frame supplies the climatology, so the climatology is the
    fold's own past and not a statistic of the data being predicted. Origins **and
    targets** are restricted to the fold's validation block: a forecast whose target
    leaves the block is not a validation-fold forecast, even though it would be
    harmless to score.
    """
    blocks: list[pd.DataFrame] = []
    for fold in folds:
        splits.assert_purged(fold, config)
        train_frame = guard.training_frame(frame, config=config)
        start, end = fold.validation_window()
        train_from, train_to = fold.training_window()
        train_frame = train_frame.loc[
            (train_frame[features.AIR_COLUMN] >= train_from)
            & (train_frame[features.AIR_COLUMN] < train_to)
        ]
        for model in models:
            for horizon in horizons:
                block = baselines.predictions(
                    frame,
                    horizon=horizon,
                    model=model,
                    config=config,
                    train_frame=train_frame if model == "climatology" else None,
                )
                keep = (
                    (block["origin_utc"] >= start)
                    & (block["origin_utc"] < end)
                    & (block["target_utc"] >= start)
                    & (block["target_utc"] < end)
                )
                blocks.append(block.loc[keep])
        if include_smoke:
            for horizon in config.horizon_benchmark:
                smoke = baselines.ridge_w0(
                    frame,
                    horizon=horizon,
                    config=config,
                    train_window=fold.training_window(),
                    val_window=fold.validation_window(),
                )
                # The same window rule applies to a model as to a baseline: a
                # forecast whose target leaves the validation block is not a
                # validation-fold forecast. Without this the guard fires -- and it
                # fired on the first run, which is the point of having it.
                keep = (smoke["origin_utc"] >= start) & (smoke["target_utc"] < end)
                blocks.append(smoke.loc[keep])
    combined = pd.concat(blocks, ignore_index=True) if blocks else baselines.empty_predictions()
    guard.assert_no_test_window(combined, column="origin_utc", config=config)
    guard.assert_no_test_window(combined, column="target_utc", config=config)
    return combined


def coverage_rows(
    frame: pd.DataFrame, folds: tuple[splits.Fold, ...], config: Config
) -> pd.DataFrame:
    """Observed share of the grid in each validation period, and its winter share."""
    local = pd.DatetimeIndex(frame[features.AIR_COLUMN]).tz_convert(config.local_timezone)
    winter = local.month.isin(config.seasons.get("winter", ()))
    rows = []
    for fold in folds:
        start, end = fold.validation_window()
        stamps = pd.DatetimeIndex(frame[features.AIR_COLUMN])
        inside = (stamps >= start) & (stamps < end)
        block = frame.loc[inside]
        rows.append(
            {
                "fold": fold.index,
                "val_start_utc": start.isoformat(),
                "val_end_utc": end.isoformat(),
                "grid_hours": int(inside.sum()),
                "observed_hours": int((~block["is_missing"]).sum()),
                "observed_pct": float((~block["is_missing"]).mean()) if len(block) else 0.0,
                "winter_hours": int(winter[inside].sum()),
            }
        )
    return pd.DataFrame(rows)


# --------------------------------------------------------------------------
# figures and tables
# --------------------------------------------------------------------------
def figure_horizon_profile(metrics: pd.DataFrame, path: Path, *, station: str) -> Path:
    figure, axes = plt.subplots(figsize=(8.5, 4.4))
    palette = {"persistence": "#1f4e79", "seasonal_persistence": "#b9770e",
               "climatology": "#7d3c98"}
    for model, block in metrics.groupby("model"):
        block = block.sort_values("horizon")
        axes.plot(
            block["horizon"],
            block["mae"],
            marker="o",
            linewidth=1.4,
            color=palette.get(model, "#555555"),
            label=model,
        )
    axes.set_xlabel("Forecast horizon (hours)")
    axes.set_ylabel("MAE (ug/m3)")
    axes.set_title(f"{station}: baseline MAE by horizon, walk-forward validation folds")
    axes.legend(frameon=False)
    path.parent.mkdir(parents=True, exist_ok=True)
    figure.tight_layout()
    figure.savefig(path, dpi=120)
    plt.close(figure)
    return path


#: Columns that are counts, not measurements: rendered as integers, never 10,195.00.
COUNT_COLUMNS = ("rows", "tp", "fp", "fn", "tn", "days", "days_actual", "days_predicted")


def _render(
    frame: pd.DataFrame, *, digits: int = 3, index_name: str = ""
) -> str:
    """Render a metric table, keeping counts integral."""
    formatted = frame.round(digits)
    for name in COUNT_COLUMNS:
        if name in formatted.columns:
            formatted[name] = formatted[name].astype("int64")
    # ``digits`` has to reach the cell formatter as well as the rounding: passing it to
    # only ``DataFrame.round`` printed every table at ``_table``'s own default of 2 dp,
    # so a caller asking for 3 silently got 2.
    return _table(formatted, digits=digits, index_name=index_name)


def _cell(value: object, digits: int) -> str:
    """Format one cell: counts as integers, measurements to ``digits``, NaN as NaN."""
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, (int, np.integer)):
        return f"{int(value):,}"
    if isinstance(value, (float, np.floating)):
        return "NaN" if not np.isfinite(value) else f"{value:,.{digits}f}"
    return str(value)


def _renumber(sections: list[str]) -> list[str]:
    """Number the report's ``## `` headings from one, in order of appearance.

    The smoke-test section is written only with ``include_smoke``, so hard-coded
    numbers left a gap: the committed report ran 1..7 and then 9. The writer decides
    what goes in the report; this pass decides what each part is called, so the
    numbering is contiguous whether or not a section is present.
    """
    numbered: list[str] = []
    total = 0
    for line in sections:
        if not line.startswith("## "):
            numbered.append(line)
            continue
        total += 1
        title = line[3:]
        _, separator, rest = title.partition(". ")
        numbered.append(f"## {total}. {rest}" if separator else f"## {total}. {title}")
    return numbered


def _table(frame: pd.DataFrame, digits: int = 2, index_name: str = "") -> str:
    headers = ([index_name] if index_name else []) + [str(column) for column in frame.columns]
    lines = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    # itertuples, not iterrows: a row Series is upcast to float64 when the frame mixes
    # counts and measurements, which would print 10,195.00 rows for a row count.
    for record in frame.itertuples(index=True, name=None):
        cells = [_cell(value, digits) for value in record[1:]]
        prefix = [str(record[0])] if index_name else []
        lines.append("| " + " | ".join(prefix + cells) + " |")
    return "\n".join(lines)


#: Public names for the P5 benchmark, which renders and scores its own tables. The
#: implementation stays here, so a report table and a benchmark table cannot drift
#: into two different definitions of a metric or of a row count.
render_table = _render
render_markdown = _table
confusion = _confusion


# --------------------------------------------------------------------------
# the command
# --------------------------------------------------------------------------
def run(config: Config | None = None, *, output_dir: Path | None = None,
        include_smoke: bool = True) -> Path:
    """Evaluate the baselines on the walk-forward validation folds and write the report."""
    config = config or load_config()
    station = config.station_primary.station_id
    frame = clean.read_interim_series(config, station, config.target_parameter)
    folds = splits.walk_forward_folds(config)
    # The numbers below must be reproducible from the committed registry, so the
    # folds rebuilt from the config are checked against the frozen file first. A
    # drifted registry stops the evaluation instead of quietly scoring a new split.
    if config.paths.split_registry.is_file():
        splits.assert_folds_match(splits.read_registry(config), folds)
    horizons = tuple(range(config.horizon_min, config.horizon_max + 1))

    predictions = fold_predictions(
        frame, folds, config=config, horizons=horizons, include_smoke=include_smoke
    )
    metrics = score(predictions, config=config)
    # The event metrics are computed for the three baselines only. The ridge smoke
    # test exists at the benchmark horizons alone, so it cannot form a 24-hour mean
    # at every h; leaving its empty confusion rows in the table would read as a
    # failure rather than as an absence.
    benchmark_only = predictions.loc[predictions["model"].isin(baselines.MODEL_NAMES)]
    exceedance = exceedance_metrics(benchmark_only, frame, config)
    instantaneous = instantaneous_rates(benchmark_only, config)
    daily = daily_exceedance(benchmark_only, config)
    seasonal = seasonal_metrics(benchmark_only, config)
    coverage = coverage_rows(frame, folds, config)

    report_dir = Path(output_dir) if output_dir else config.paths.reports / REPORT_DIR
    report_dir.mkdir(parents=True, exist_ok=True)
    figure = figure_horizon_profile(
        metrics.loc[metrics["model"].isin(baselines.MODEL_NAMES)],
        config.paths.figures / FIGURE_NAME,
        station=station,
    )

    benchmark = list(config.horizon_benchmark)
    baseline_metrics = metrics.loc[metrics["model"].isin(baselines.MODEL_NAMES)]
    benchmark_metrics = baseline_metrics.loc[baseline_metrics["horizon"].isin(benchmark)]
    threshold = config.thresholds.naaqs_pm25_24h
    window = config.thresholds.rolling_window_hours

    sections: list[str] = [
        "# Baseline evaluation on the walk-forward validation folds",
        "",
        "Generated by `python -m airquality evaluate` from the cleaned layer. **Validation "
        "folds only** -- the frozen test window (2023-09-01 -> 2024-08-31 local) is "
        "never scored here; `airquality.guard.assert_no_test_window` is called on the "
        "origins and on the targets before a single metric is computed.",
        "",
        "Three baselines, all honest: persistence (`y[t+h] = y[t]`), seasonal persistence "
        "(`y[t+h] = y[t+h-168]`) and the fold's own training climatology (median by local "
        "hour of day x month). No model is tuned and no feature is selected: the numbers "
        "below are the bar P5 has to clear, not a result.",
        "",
        "## 1. What was evaluated",
        "",
        "Five chronological folds, three validation months each, a "
        f"{config.splits.purge_gap_hours} h purge gap between each fold's training set and "
        "its validation block. A fold's origins **and** targets are restricted to its "
        "validation block. The folds are checked against the frozen registry "
        "(`data/splits/splits.json`, sha256 in that file) before anything is scored, so "
        "these numbers reproduce from the committed split rather than from a reading of "
        "the config that happens to agree today.",
        "",
        _table(coverage.assign(observed_pct=(coverage["observed_pct"] * 100).round(1))),
        "",
        "Evaluated rows per model: "
        + ", ".join(
            f"{model} {int(block['rows'].sum()):,}"
            for model, block in baseline_metrics.groupby("model")
        )
        + f" (24 horizons, {len(folds)} folds).",
        "",
        "## 2. Point metrics at the benchmark horizons "
        f"({', '.join(str(h) for h in benchmark)} h)",
        "",
        "Skill is defined against persistence on the same rows: "
        "`1 - MSE(model) / MSE(persistence)`. Positive beats persistence. R^2 is "
        "`1 - SSE/SST`. Bias is the mean error `y - yhat`, so a positive bias "
        "under-forecasts the peak.",
        "",
    ]
    for model, block in benchmark_metrics.groupby("model"):
        table = block.set_index("horizon")[
            ["rows", "mae", "rmse", "bias", "r2", "skill_vs_persistence"]
        ]
        sections.extend([f"**{model}**", "", _render(table, index_name="horizon (h)"), ""])

    sections.extend(
        [
            "## 3. The horizon profile",
            "",
            "![Baseline MAE by horizon](../figures/08_horizon_profile.png)",
            "",
            "MAE by horizon for every baseline (all 24 horizons):",
            "",
            _table(
                baseline_metrics.pivot_table(index="horizon", columns="model", values="mae")
                .round(1),
                digits=1,
                index_name="horizon (h)",
            ),
            "",
            "The shape is the finding: persistence is strong at h = 1 and decays, "
            "seasonal persistence is flat because it never sees the last day, and "
            "climatology is the floor. The interesting horizon is 12-24 h, where a "
            "learned model has to earn its place.",
            "",
            "## 4. The event metric: 24-hour mean above "
            f"{threshold:g} ug/m3",
            "",
            f"The label is the **{window}-hour rolling mean** of the actual series above "
            f"{threshold:g} ug/m3 (India NAAQS, CPCB 18 Nov 2009). The prediction of that "
            "mean at horizon `h` averages the observed hours `t+h-23 .. t` with the "
            "forecasts for `t+1 .. t+h` -- a window a deployed system could actually "
            "compute. A window with a missing observed hour or a missing forecast is "
            "NaN, not a partial mean.",
            "",
        ]
    )
    for model, block in exceedance.loc[exceedance["horizon"].isin(benchmark)].groupby("model"):
        table = block.set_index("horizon")[
            ["rows", "tp", "fp", "fn", "tn", "precision", "recall", "f1",
             "actual_rate", "predicted_rate"]
        ]
        sections.extend([f"**{model}**", "", _render(table, index_name="horizon (h)"), ""])

    sections.extend(
        [
            "## 5. The hourly rate, labelled instantaneous",
            "",
            "A single hourly value above 60 ug/m3 is **not** a NAAQS exceedance. This "
            "table is reported because it is easy to compute and easy to misread; the "
            "column names say `instantaneous` for that reason.",
            "",
            "Rows with no forecast are **excluded**, exactly as in the point metrics: a "
            "missing forecast is not a prediction below the threshold. The `rows` count "
            "here is therefore the same number the point-metric table reports for the "
            "same model and horizon.",
            "",
        ]
    )
    for model, block in instantaneous.loc[instantaneous["horizon"].isin(benchmark)].groupby(
        "model"
    ):
        table = block.set_index("horizon")[
            ["rows", "actual_rate", "predicted_rate", "instantaneous_precision",
             "instantaneous_recall", "instantaneous_f1"]
        ]
        sections.extend([f"**{model}**", "", _render(table, index_name="horizon (h)"), ""])

    sections.extend(
        [
            "## 6. Exceedance days",
            "",
            f"A day is an exceedance day when its own daily mean exceeds {threshold:g} "
            f"ug/m3, counted only from days with at least {MIN_DAY_HOURS} of 24 hours "
            "present. This is the unit the standard is written in.",
            "",
        ]
    )
    if not daily.empty:
        for model, block in daily.loc[daily["horizon"].isin(benchmark)].groupby("model"):
            table = block.set_index("horizon")[
                ["days", "days_actual", "days_predicted", "precision", "recall", "f1"]
            ]
            sections.extend(
                [f"**{model}**", "", _render(table, index_name="horizon (h)"), ""]
            )
    else:
        sections.extend(["No evaluable days in the validation folds.", ""])

    sections.extend(
        [
            "## 7. Per-season breakdown",
            "",
            "Pooled MAE over all 24 horizons by season of the **target** hour. A pooled "
            "annual mean hides the winter peak, which is where the error lives.",
            "",
        ]
    )
    for model, block in seasonal.groupby("model"):
        table = block.groupby("season").apply(
            lambda group: pd.Series(
                {
                    "rows": int(group["rows"].sum()),
                    "mae": float(
                        np.average(group["mae"], weights=group["rows"])
                    ),
                    "rmse": float(
                        np.sqrt(np.average(group["rmse"] ** 2, weights=group["rows"]))
                    ),
                }
            ),
            include_groups=False,
        )
        sections.extend([f"**{model}**", "", _render(table, digits=2, index_name="season"), ""])

    if include_smoke and baselines.SMOKE_MODEL in set(metrics["model"]):
        smoke = metrics.loc[metrics["model"] == baselines.SMOKE_MODEL]
        sections.extend(
            [
                "## 8. Ridge on W0 -- a smoke test, not a benchmark",
                "",
                "Untuned ridge on the W0 block, fitted on each fold's training window. Its "
                "only job is to prove the feature matrix is finite, the target is aligned "
                "and a fit runs end to end. **It is not a benchmark result**: P5 owns the "
                "model comparison and nothing here was tuned.",
                "",
                _render(
                    smoke.set_index("horizon")[
                        ["rows", "mae", "rmse", "r2", "skill_vs_persistence"]
                    ],
                    digits=2,
                    index_name="horizon (h)",
                ),
                "",
            ]
        )

    sections.extend(
        [
            "## 9. What this does not answer",
            "",
            "The central question -- how much of tomorrow's PM2.5 comes from pollution "
            "history alone, and what weather forecasts add beyond that -- is answered by "
            "the W0/W1/W2 ablation on the frozen test set in P6. Here there is no W1 "
            "feature block in any of the three baselines: they are the reference the "
            "tier comparison will be measured against. Any test-window number in this "
            "report would also be a P7 leak, and there is none.",
            "",
        ]
    )

    destination = report_dir / REPORT_NAME
    destination.write_text("\n".join(_renumber(sections)), encoding="utf-8", newline="\n")

    numbers = {
        "station": station,
        "evaluated": "walk-forward validation folds only; frozen test window untouched",
        "folds": [
            {
                "fold": fold.index,
                "train_start_utc": fold.train_start.isoformat(),
                "train_end_utc": fold.train_end.isoformat(),
                "val_start_utc": fold.val_start.isoformat(),
                "val_end_utc": fold.val_end.isoformat(),
                "purge_gap_hours": fold.purge_gap_hours,
            }
            for fold in folds
        ],
        "coverage": coverage.to_dict(orient="records"),
        "point_metrics": metrics.round(4).to_dict(orient="records"),
        "exceedance_24h_mean": exceedance.round(4).to_dict(orient="records"),
        "instantaneous_above_60": instantaneous.round(4).to_dict(orient="records"),
        "daily_exceedance": daily.round(4).to_dict(orient="records") if not daily.empty else [],
        "seasonal": seasonal.round(4).to_dict(orient="records"),
        "figure": figure.relative_to(config.paths.root).as_posix()
        if figure.is_relative_to(config.paths.root)
        else str(figure),
    }
    (report_dir / NUMBERS_NAME).write_text(
        json.dumps(numbers, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
    )
    return destination
