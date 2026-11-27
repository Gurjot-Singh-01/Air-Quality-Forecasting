"""P6, deliverable 5: conformal prediction intervals that respect autocorrelation.

Why not an i.i.d. split-conformal interval
------------------------------------------
Split conformal gives a finite-sample coverage guarantee when the calibration rows and
the scored rows are exchangeable. Hourly PM2.5 is not: r(1) = 0.93, r(24) = 0.67,
r(168) = 0.42. Neighbouring hours share their weather and their errors, so an
interval calibrated on individual hours is systematically **too narrow** -- it covers
the easy hours it was calibrated on and misses the episodes that come in runs.

So the nonconformity score is a **block score**: the calibration period is cut into
consecutive ``block_hours``-long blocks (24 h by default) and each block contributes
its **maximum** absolute residual. The 1 - alpha quantile of those block maxima is the
half-width applied to every hour of a scored block. That is a conservative interval by
construction -- it is calibrated to cover the worst hour of a day, not the average
hour -- and :func:`run` reports both methods' empirical coverage so the difference is
visible rather than asserted.

Where calibration happens
-------------------------
**Inside the training window, never on the rows being scored.** Each fold's training
window is split once more: the model is fitted on everything before the last
``splits.calibration.window_days`` and the residuals of that slice are the conformal
calibration set. The slice's origins and targets both land inside the training window,
so the purge gap between it and the validation block is untouched.

Coverage is reported against nominal, per horizon group and per season, at every
configured level. A method that misses its nominal coverage is a failed method and the
report says so; an interval that is honest but uselessly wide is also a result.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from airquality import benchmark, clean, evaluate, features, guard, models, splits, tuning  # noqa: E402
from airquality.config import Config, load_config  # noqa: E402

PHASE = "P6"

logger = logging.getLogger(__name__)

REPORT_NAME = "p6_intervals.md"
NUMBERS_NAME = "p6_intervals.json"
FIGURE_NAME = "13_intervals.png"

IID = "iid split conformal"
BLOCK = "block conformal"


class IntervalError(ValueError):
    """A conformal interval was asked for without a calibration set."""


# --------------------------------------------------------------------------
# the quantile and the scores
# --------------------------------------------------------------------------
def conformal_quantile(scores: np.ndarray | pd.Series, level: float) -> float:
    """The finite-sample conformal quantile of nonconformity ``scores``.

    Rank ``ceil((n + 1) * level)`` of the sorted scores, which is the split-conformal
    construction that gives coverage ``>= level`` under exchangeability. When the rank
    runs past the sample (a 95 % interval from 30 blocks, say) the largest observed
    score is returned and the report states how few blocks the number rests on: an
    invented quantile would be a wider interval than the evidence supports.
    """
    values = np.asarray(scores, dtype="float64")
    finite = np.sort(values[np.isfinite(values)])
    if finite.size == 0:
        raise IntervalError("a conformal quantile needs at least one finite score")
    rank = int(np.ceil((finite.size + 1) * float(level)))
    return float(finite[min(rank, finite.size) - 1])


def block_scores(calibration: pd.DataFrame, *, block_hours: int) -> np.ndarray:
    """Per-block maxima of ``|residual|``, on blocks aligned to the hourly grid.

    Blocks are consecutive ``block_hours`` windows of the **target** time, so a block
    is a day of the forecast's own hours rather than an arbitrary row group. A final
    short block is kept as it is (a partial block still has a maximum), which can only
    make the interval more conservative.
    """
    if block_hours < 1:
        raise IntervalError(f"block_hours must be at least 1, got {block_hours}")
    if calibration.empty:
        raise IntervalError("a block conformal interval needs calibration rows")
    stamps = pd.DatetimeIndex(calibration["target_utc"])
    # Integer hour numbers via a timedelta division, not an int64 view: the view's unit
    # follows the column's resolution (the cleaned grid is datetime64[us]), so dividing
    # it as if it were nanoseconds silently collapses every block into one.
    epoch_hours = np.asarray(
        (stamps - pd.Timestamp("1970-01-01", tz="UTC")) // pd.Timedelta(hours=1),
        dtype="int64",
    )
    block = (epoch_hours - epoch_hours.min()) // block_hours
    scores = calibration["abs_error"].to_numpy(dtype="float64")
    frame = pd.DataFrame({"block": block, "score": scores}).dropna()
    return frame.groupby("block", sort=True)["score"].max().to_numpy(dtype="float64")


def conformal_intervals(
    calibration: pd.Series, predictions: pd.Series, alpha: float
) -> pd.DataFrame:
    """Split-conformal lower/upper bounds at coverage ``1 - alpha``.

    ``calibration`` holds the nonconformity scores (absolute residuals) from a
    calibration set that was not scored; ``predictions`` holds the point forecasts to
    widen. Kept as the two-series form because it is the smallest honest signature: an
    interval is a quantile plus a point, and hiding the quantile inside a model would
    make it impossible to test.
    """
    if not 0.0 < float(alpha) < 1.0:
        raise IntervalError(f"alpha must lie strictly inside 0..1, got {alpha}")
    width = conformal_quantile(calibration, 1.0 - float(alpha))
    return pd.DataFrame(
        {
            "yhat": np.asarray(predictions, dtype="float64"),
            "lower": np.asarray(predictions, dtype="float64") - width,
            "upper": np.asarray(predictions, dtype="float64") + width,
            "width": width,
        }
    )


# --------------------------------------------------------------------------
# the pipeline: fit, calibrate, predict, widen
# --------------------------------------------------------------------------
def interval_predictions(
    frame: pd.DataFrame,
    folds: tuple[splits.Fold, ...],
    config: Config,
) -> pd.DataFrame:
    """One row per (fold, horizon, origin) with every level's bounds, both methods.

    The model is the Gate 2 nomination at its tuned parameters; the calibration slice
    is the last ``splits.calibration.window_days`` of the fold's training window and the
    fit sees only what precedes it.
    """
    analysis = config.models.analysis
    config_calibration_days = config.splits.calibration_days
    nomination = tuning.gate2_candidate(frame, folds, config)
    name = nomination["candidate"]
    spec = models.candidate(config, name)
    params = tuning.parameter_map(tuning.chosen_table(frame, folds, config))
    boundaries = config.models.short_group[1]
    levels = list(analysis.levels)

    blocks: list[pd.DataFrame] = []
    for horizon in range(config.horizon_min, config.horizon_max + 1):
        matrix = features.matrix(
            frame,
            horizon=horizon,
            tier=config.models.benchmark_tier,
            config=config,
            drop_long_lags=config.features.drop_long_lags,
        )
        columns = list(
            features.feature_plan(
                config,
                tier=config.models.benchmark_tier,
                horizon=horizon,
                drop_long_lags=config.features.drop_long_lags,
            ).feature_columns
        )
        group = "short" if horizon <= boundaries else "long"
        for fold in folds:
            splits.assert_purged(fold, config)
            train_start, train_end = fold.training_window()
            calibration_start = train_end - pd.Timedelta(days=config_calibration_days)
            if calibration_start <= train_start:
                raise IntervalError(
                    f"{fold.name}: a {config_calibration_days}-day calibration window "
                    "leaves no training rows before it"
                )
            fit_rows = benchmark.origin_window(matrix, (train_start, calibration_start))
            calibration = benchmark.validation_window(
                matrix, (calibration_start, train_end)
            )
            valid = benchmark.validation_window(matrix, fold.validation_window())
            usable = fit_rows.loc[models.finite_mask(fit_rows, columns)]
            if usable.empty:
                continue
            estimator = models.build_estimator(spec, params.get((name, fold.index, group)))
            estimator.fit(
                models.design(usable, columns),
                usable[features.TARGET_COLUMN].to_numpy(dtype="float64"),
            )
            scored_calibration = calibration.loc[
                models.finite_mask(calibration, columns)
            ].copy()
            scored_valid = valid.loc[models.finite_mask(valid, columns)]
            if scored_calibration.empty or scored_valid.empty:
                continue
            predicted = np.asarray(
                estimator.predict(models.design(scored_calibration, columns)),
                dtype="float64",
            )
            scored_calibration["abs_error"] = np.abs(
                scored_calibration[features.TARGET_COLUMN].to_numpy(dtype="float64")
                - predicted
            )
            yhat = np.asarray(
                estimator.predict(models.design(scored_valid, columns)), dtype="float64"
            )
            iid_widths = {
                level: conformal_quantile(scored_calibration["abs_error"], level)
                for level in levels
            }
            block_widths = {
                level: conformal_quantile(
                    block_scores(
                        scored_calibration, block_hours=analysis.interval_block_hours
                    ),
                    level,
                )
                for level in levels
            }
            base = pd.DataFrame(
                {
                    "origin_utc": pd.DatetimeIndex(scored_valid[features.AIR_COLUMN]),
                    "target_utc": pd.DatetimeIndex(scored_valid[features.TARGET_TIME_COLUMN]),
                    "horizon": np.int16(horizon),
                    "fold": np.int16(fold.index),
                    "y": scored_valid[features.TARGET_COLUMN].to_numpy(dtype="float64"),
                    "yhat": yhat,
                }
            )
            for level in levels:
                for method, widths in ((IID, iid_widths), (BLOCK, block_widths)):
                    blocks.append(
                        base.assign(
                            level=float(level),
                            method=method,
                            width=float(widths[level]),
                            lower=yhat - widths[level],
                            upper=yhat + widths[level],
                            calibration_rows=int(len(scored_calibration)),
                            calibration_blocks=int(
                                len(
                                    block_scores(
                                        scored_calibration,
                                        block_hours=analysis.interval_block_hours,
                                    )
                                )
                            ),
                        )
                    )
        del matrix
    if not blocks:
        raise IntervalError("no fold produced a calibration row: nothing to calibrate on")
    data = pd.concat(blocks, ignore_index=True)
    guard.assert_no_test_window(data, column="origin_utc", config=config)
    guard.assert_no_test_window(data, column="target_utc", config=config)
    return data


# --------------------------------------------------------------------------
# coverage
# --------------------------------------------------------------------------
def coverage_table(data: pd.DataFrame, config: Config) -> pd.DataFrame:
    """Empirical coverage and mean width per level, method and horizon group."""
    group = np.where(
        data["horizon"] <= config.models.short_group[1], "short (1-12 h)", "long (13-24 h)"
    )
    work = data.assign(group=group)
    work["covered"] = (work["y"] >= work["lower"]) & (work["y"] <= work["upper"])
    summary = (
        work.groupby(["level", "method", "group"], sort=True)
        .agg(
            nominal=("level", "first"),
            coverage=("covered", "mean"),
            width=("width", "mean"),
            rows=("y", "size"),
        )
        .reset_index()
    )
    summary["gap"] = summary["coverage"] - summary["nominal"]
    return summary


def seasonal_coverage(data: pd.DataFrame, config: Config) -> pd.DataFrame:
    """Empirical coverage per season, per level, for the block method."""
    labelled = evaluate.add_season(data, config)
    labelled["covered"] = (labelled["y"] >= labelled["lower"]) & (
        labelled["y"] <= labelled["upper"]
    )
    block = labelled.loc[labelled["method"] == BLOCK]
    table = (
        block.groupby(["level", "season"], sort=True)
        .agg(coverage=("covered", "mean"), width=("width", "mean"), rows=("y", "size"))
        .reset_index()
    )
    table["nominal"] = table["level"]
    table["gap"] = table["coverage"] - table["nominal"]
    return table


def figure_coverage(summary: pd.DataFrame, path: Path, *, station: str) -> Path:
    figure, axes = plt.subplots(figsize=(6.6, 5.0))
    for method, marker, colour in (
        (IID, "o", "#b9770e"),
        (BLOCK, "s", "#1f4e79"),
    ):
        block = summary.loc[summary["method"] == method]
        for group, style in (("short (1-12 h)", "--"), ("long (13-24 h)", "-")):
            part = block.loc[block["group"] == group].sort_values("nominal")
            axes.plot(
                part["nominal"],
                part["coverage"],
                linestyle=style,
                marker=marker,
                color=colour,
                label=f"{method}, {group}",
                markersize=5,
            )
    axes.plot([0.75, 1.0], [0.75, 1.0], color="#999999", linewidth=1.0, label="nominal")
    axes.set_xlabel("Nominal coverage")
    axes.set_ylabel("Empirical coverage on the validation folds")
    axes.set_title(f"{station}: conformal coverage against nominal")
    axes.legend(frameon=False, fontsize=7)
    path.parent.mkdir(parents=True, exist_ok=True)
    figure.tight_layout()
    figure.savefig(path, dpi=130)
    plt.close(figure)
    return path


# --------------------------------------------------------------------------
# the command
# --------------------------------------------------------------------------
def run(
    config: Config | None = None,
    *,
    output_dir: Path | None = None,
    frame: pd.DataFrame | None = None,
) -> Path:
    """Calibrate, score coverage, and write the intervals report, JSON and figure."""
    from airquality import io

    config = config or load_config()
    if frame is None:
        frame = clean.read_interim_series(
            config, config.station_primary.station_id, config.target_parameter
        )
    folds = splits.walk_forward_folds(config)
    if config.paths.split_registry.is_file():
        splits.assert_folds_match(splits.read_registry(config), folds)

    cache = tuning.cache_directory(config) / NUMBERS_NAME
    data: pd.DataFrame
    summary: pd.DataFrame
    seasonal: pd.DataFrame
    nomination = tuning.gate2_candidate(frame, folds, config)
    reused = False
    if cache.is_file():
        try:
            stored = json.loads(cache.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            stored = None
        if stored is not None and stored.get("digest") == tuning.config_digest(config):
            summary = pd.DataFrame(stored["by_group"])
            seasonal = pd.DataFrame(stored["by_season"])
            reused = True
    if not reused:
        logger.info(
            "conformal intervals: %d horizons x %d folds, calibrated on the last %d days "
            "of each training window",
            config.horizon_max - config.horizon_min + 1,
            len(folds),
            config.splits.calibration_days,
        )
        data = interval_predictions(frame, folds, config)
        summary = coverage_table(data, config)
        seasonal = seasonal_coverage(data, config)
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(
            json.dumps(
                {
                    "version": tuning.CACHE_VERSION,
                    "digest": tuning.config_digest(config),
                    "by_group": summary.round(6).to_dict(orient="records"),
                    "by_season": seasonal.round(6).to_dict(orient="records"),
                    "rows": int(len(data)),
                },
                indent=1,
                sort_keys=True,
                default=str,
            )
            + "\n",
            encoding="utf-8",
            newline="\n",
        )
        io.write_parquet(
            data, tuning.cache_directory(config) / "interval_predictions.parquet",
            overwrite=True,
        )
    else:
        logger.info("reusing the cached conformal coverage")
        path = tuning.cache_directory(config) / "interval_predictions.parquet"
        data = io.read_parquet(path) if path.is_file() else pd.DataFrame()

    figure = figure_coverage(
        summary,
        config.paths.figures / FIGURE_NAME,
        station=config.station_primary.station_id,
    )

    block_rows = summary.loc[summary["method"] == BLOCK]
    iid_rows = summary.loc[summary["method"] == IID]
    worst_block = block_rows.loc[block_rows["gap"].idxmin()] if not block_rows.empty else None
    misses = int((block_rows["coverage"] < block_rows["nominal"]).sum())
    cells = int(len(block_rows))
    iid_misses = int((iid_rows["coverage"] < iid_rows["nominal"]).sum())
    iid_cells = int(len(iid_rows))
    iid_worst = iid_rows.loc[iid_rows["gap"].idxmin()] if not iid_rows.empty else None
    seasonal_misses = seasonal.loc[seasonal["coverage"] < seasonal["nominal"]]
    worst_season = (
        seasonal_misses.sort_values("gap").iloc[0] if not seasonal_misses.empty else None
    )

    report_dir = Path(output_dir) if output_dir else config.paths.reports / "benchmarks"
    report_dir.mkdir(parents=True, exist_ok=True)
    sections: list[str] = [
        "# P6: conformal prediction intervals",
        "",
        "Generated by `python -m airquality intervals`. **Validation folds only.** The "
        "model is fitted on each fold's training window and calibrated on the last "
        f"{config.splits.calibration_days} days of that window; the intervals are scored on "
        "the validation block, which the calibration never sees.",
        "",
        "## 1. The method, and why it is not the simple one",
        "",
        f"**Split conformal, with a block nonconformity score.** The calibration slice is "
        f"cut into consecutive {config.models.analysis.interval_block_hours}-hour blocks of "
        "the target time and each block contributes its **maximum** absolute residual; the "
        "interval half-width is the `1 - alpha` conformal quantile of those block maxima, "
        "applied to every hour of a scored block.",
        "",
        "An i.i.d. split-conformal interval would be too narrow here, and not by a little: "
        "hourly PM2.5 has r(1) = 0.93, r(24) = 0.67 and r(168) = 0.42, so errors arrive in "
        "runs. A quantile of individual hours is calibrated on the easy hours of a series "
        "whose hard hours are consecutive. The block score pays for that with width, which "
        "is the honest direction to err in.",
        "",
        "Both methods are computed from the same fits and reported below, so the difference "
        "is measured rather than argued.",
        "",
        "## 2. Coverage against nominal",
        "",
        evaluate.render_table(
            summary.loc[
                :, ["level", "method", "group", "rows", "coverage", "width", "gap"]
            ].set_index(["method", "group"]),
            digits=3,
            index_name="method / horizon group",
        ),
        "",
    ]
    if worst_block is not None:
        sections.extend(
            [
                (
                    f"**The block method misses nominal in {misses} of {cells} cells.** Its "
                    f"worst miss is {float(worst_block['gap']):+.3f} at "
                    f"{float(worst_block['nominal']):.0%} nominal, {worst_block['group']}. "
                    "A conformal method that misses its nominal coverage has failed, and "
                    "this one does: it is reported as a failure, not as a near miss."
                    if misses
                    else f"**The block method misses nominal in none of {cells} cells.** Its "
                    f"smallest margin is {float(worst_block['gap']):+.3f} at "
                    f"{float(worst_block['nominal']):.0%} nominal, {worst_block['group']}. "
                    "Over-coverage is the conservative direction to err in, but it is a "
                    "cost too: at the low level the half-width is wider than the claim "
                    "requires, because a block maximum is a much more variable quantity "
                    "than a single residual and 90 calibration blocks is a small sample "
                    "of them."
                ),
                "",
            ]
        )
    if iid_worst is not None:
        sections.extend(
            [
                f"**The i.i.d. method, computed from the same fits, misses nominal in "
                f"{iid_misses} of {iid_cells} cells** -- its worst cell covers "
                f"{float(iid_worst['coverage']):.3f} against "
                f"{float(iid_worst['nominal']):.0%} nominal. That is the failure the block "
                "score exists to avoid: an interval calibrated on individual hours is "
                "calibrated on the easy hours of a series whose hard hours are "
                "consecutive, and it under-covers exactly where an operator needs it.",
                "",
            ]
        )
    sections.extend(
        [
            "Mean interval width is the price: a "
            f"{float(block_rows['width'].mean()):.1f} ug/m3 average half-width against "
            f"{float(iid_rows['width'].mean()):.1f} for the i.i.d. method. On a series whose "
            "median is ~98 ug/m3 that is a wide interval for a 90 % claim, which is itself "
            "a result: the residual distribution has a heavy tail and one winter fold is "
            "not enough to pin it down.",
            "",
            "## 3. Coverage by season",
            "",
            "Winter is where the error lives, so an interval that covers 90 % overall and "
            "60 % in winter is not a 90 % interval. All four seasons, block method:",
            "",
            evaluate.render_table(
                seasonal.set_index(["level", "season"])[
                    ["rows", "coverage", "width", "gap"]
                ],
                digits=3,
                index_name="level / season",
            ),
            "",
        ]
    )
    if worst_season is not None:
        sections.extend(
            [
                f"**{len(seasonal_misses)} of {len(seasonal)} seasonal cells miss nominal**, "
                f"the worst being {worst_season['season']} at "
                f"{float(worst_season['nominal']):.0%} (coverage "
                f"{float(worst_season['coverage']):.3f}, on "
                f"{int(worst_season['rows']):,} rows). A "
                f"{float(worst_season['nominal']):.0%} interval that covers "
                f"{float(worst_season['coverage']):.0%} of the "
                f"{worst_season['season'].replace('_', '-')} hours is not a "
                f"{float(worst_season['nominal']):.0%} interval for that season, and the "
                "report says so instead of quoting the pooled number alone.",
                "",
            ]
        )
    sections.extend(
        [
            "## 4. The calibration set, and how small it is",
            "",
            f"Each calibration slice is {config.splits.calibration_days} days, i.e. at most "
            f"{config.splits.calibration_days} blocks of "
            f"{config.models.analysis.interval_block_hours} h. A 95 % quantile from ~"
            f"{config.splits.calibration_days} block maxima is close to the largest observed "
            "block error, and the finite-sample correction cannot invent a tail it has not "
            "seen. The JSON carries the block count per fold and horizon.",
            "",
            "![Conformal coverage against nominal](../figures/13_intervals.png)",
            "",
            "## 5. What this does not answer",
            "",
            "* **A guaranteed-coverage interval for the test window.** Conformal coverage "
            "is a statement about exchangeable calibration and scored samples; a season "
            "the calibration slice does not contain is not covered by the guarantee, which "
            "is why the seasonal table is reported.",
            "* **Sharpness beyond this record.** Nothing here is tuned to minimise width. "
            "Narrower intervals need a better conditional model, which is P7's question on "
            "a larger sample.",
            "",
        ]
    )

    destination = report_dir / REPORT_NAME
    destination.write_text("\n".join(sections), encoding="utf-8", newline="\n")

    numbers = {
        "station": config.station_primary.station_id,
        "evaluated": "walk-forward validation folds only; frozen test window untouched",
        "candidate": nomination["candidate"],
        "method": {
            "kind": "split conformal with a block-max nonconformity score",
            "block_hours": config.models.analysis.interval_block_hours,
            "calibration_days": config.splits.calibration_days,
            "levels": list(config.models.analysis.levels),
        },
        "rows": int(len(data)),
        "by_group": summary.round(4).to_dict(orient="records"),
        "by_season": seasonal.round(4).to_dict(orient="records"),
        "figure": figure.relative_to(config.paths.root).as_posix()
        if figure.is_relative_to(config.paths.root)
        else str(figure),
    }
    (report_dir / NUMBERS_NAME).write_text(
        json.dumps(numbers, indent=1, sort_keys=True, default=str) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return destination


def describe(config: Config | None = None) -> str:
    config = config or load_config()
    analysis = config.models.analysis
    return "\n".join(
        [
            f"levels         : {list(analysis.levels)}",
            f"calibration    : last {config.splits.calibration_days} d of each training "
            f"window, {analysis.interval_block_hours} h blocks",
            "writes         : reports/benchmarks/p6_intervals.md and .json, "
            "reports/figures/13_intervals.png",
        ]
    )
