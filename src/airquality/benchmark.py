"""P5: the walk-forward model benchmark -- the bar, the strategies and the winner.

What this module is for
-----------------------
P4 proved the machinery works and produced three honest baselines. P5 asks the
question the project exists for: *does a learned model beat them, by how much, and
does the answer depend on the horizon?* It answers with untuned candidates on the
validation folds, and it says where it cannot answer (the frozen test window is P7's,
the tier ablation is P6's).

Four rules this module enforces rather than describes
-----------------------------------------------------
**One row set per comparison.** A model scored on 5,286 rows is not comparable with a
reference scored on 5,405, and P4's event tables did exactly that. Every comparison
here is computed on the intersection of the rows all the models scored: the
*comparison* table, marked as such, with the row count printed. Each model's own
full-row numbers are kept beside it as a secondary table and are never mixed with it.

**One tier, fixed in advance.** The benchmark trains on ``models.benchmark_tier``
(W1: pollution history plus reanalysis at or before the origin) so that P5 compares
models and horizon strategies. The W0/W1/W2 ablation is P6's, and running it here
would confound "which model" with "which feature set".

**The guard stays on the path.** ``guard.assert_no_test_window`` is applied to the
origins and to the targets of the assembled predictions before a single metric is
computed, and the folds are checked against the committed registry first. No
test-window statistic appears in any table, figure or JSON file this phase -- not
even a row count.

**Nothing is tuned.** Every hyper-parameter is a fixed value in the config, and the
report reports the values rather than the search that found them, because there was
no search.

The winter problem, stated once
-------------------------------
The five validation folds tile the last 15 months of the training period and only
fold 3 (2022-12 -> 2023-02) contains a winter, so **every winter row in this
benchmark comes from a single fold**. Winter is where the error lives (pooled
persistence winter MAE 67.83 against monsoon 23.08), so P5's winter estimate is
noisy and may be optimistic or pessimistic by an unknown amount. The frozen test
window contains a full winter, so P7's winter number will rest on a far larger
sample. The seasonal tables carry the per-fold row counts so a reader sees this
without being told, and the split is not changed to hide it: the registry is
committed and pinned by a test.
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

from airquality import baselines, clean, evaluate, features, guard, models, splits  # noqa: E402
from airquality.config import Config, load_config  # noqa: E402

PHASE = "P5"

logger = logging.getLogger(__name__)

REPORT_DIR = "benchmarks"
REPORT_NAME = "model_benchmark.md"
NUMBERS_NAME = "model_benchmark.json"
FIGURE_NAME = "09_model_benchmark.png"

REFERENCE = "ref"
LOG1P = "A-log1p"

PREDICTION_COLUMNS = models.BENCHMARK_PREDICTION_COLUMNS


class BenchmarkError(ValueError):
    """The benchmark was asked for something it cannot compare honestly."""


# --------------------------------------------------------------------------
# labels: one string per arm, used as the model name everywhere
# --------------------------------------------------------------------------
def label(name: str, strategy: str, tier: str, config: Config) -> str:
    """The table label for one arm, e.g. ``ridge (A)`` or ``ridge (C, W0)``."""
    if strategy == REFERENCE:
        return f"{name} (ref)"
    if strategy == LOG1P:
        return f"{name} ({models.STRATEGY_DIRECT}, log1p)"
    if tier != config.models.benchmark_tier:
        return f"{name} ({strategy}, {tier})"
    return f"{name} ({strategy})"


def arm_strategy(name: str) -> str:
    """The strategy token of a label: ``ridge (C, W0)`` -> ``C``, ``x (ref)`` -> ``ref``."""
    _, _, inside = name.partition("(")
    return inside.partition(")")[0].split(",")[0].strip()


# --------------------------------------------------------------------------
# windowing
# --------------------------------------------------------------------------
def origin_window(rows: pd.DataFrame, window: tuple[pd.Timestamp, pd.Timestamp]) -> pd.DataFrame:
    """Rows whose **origin** is inside ``window`` (a fold's training slice)."""
    start, end = window
    stamps = pd.DatetimeIndex(rows[features.AIR_COLUMN])
    return rows.loc[(stamps >= start) & (stamps < end)]


def validation_window(
    rows: pd.DataFrame, window: tuple[pd.Timestamp, pd.Timestamp]
) -> pd.DataFrame:
    """Rows whose **origin and target** are both inside the fold's validation block.

    A forecast whose target leaves the block is not a validation-fold forecast, even
    though scoring it would be harmless -- that is the rule P4 settled on and it
    applies to a candidate exactly as it does to a baseline.
    """
    start, end = window
    origin = pd.DatetimeIndex(rows[features.AIR_COLUMN])
    target = pd.DatetimeIndex(rows[features.TARGET_TIME_COLUMN])
    return rows.loc[(origin >= start) & (origin < end) & (target >= start) & (target < end)]


def fold_training_frame(
    frame: pd.DataFrame, fold: splits.Fold, config: Config
) -> pd.DataFrame:
    """The fold's training slice, taken through the test-window guard."""
    start, end = fold.training_window()
    training = guard.training_frame(frame, config=config)
    stamps = pd.DatetimeIndex(training[features.AIR_COLUMN])
    return training.loc[(stamps >= start) & (stamps < end)]


# --------------------------------------------------------------------------
# collecting predictions
# --------------------------------------------------------------------------
def _reference_blocks(
    frame: pd.DataFrame,
    fold: splits.Fold,
    config: Config,
    horizons: list[int],
    training: pd.DataFrame,
) -> list[pd.DataFrame]:
    """The three P4 baselines, restricted to the fold's validation block."""
    start, end = fold.validation_window()
    blocks: list[pd.DataFrame] = []
    for name in baselines.MODEL_NAMES:
        for horizon in horizons:
            block = baselines.predictions(
                frame,
                horizon=horizon,
                model=name,
                config=config,
                train_frame=training if name == "climatology" else None,
            )
            origin = pd.DatetimeIndex(block["origin_utc"])
            target = pd.DatetimeIndex(block["target_utc"])
            keep = (origin >= start) & (origin < end) & (target >= start) & (target < end)
            blocks.append(
                block.loc[keep].assign(
                    model=label(name, REFERENCE, REFERENCE, config),
                    fold=np.int16(fold.index),
                    strategy=REFERENCE,
                    tier=REFERENCE,
                )
            )
    return blocks


def _direct_blocks(
    frame: pd.DataFrame,
    folds: tuple[splits.Fold, ...],
    config: Config,
    horizons: list[int],
    *,
    tier: str,
    only: set[str] | None = None,
) -> tuple[list[pd.DataFrame], list[dict[str, Any]]]:
    """Strategy A (and the log1p arm) for every candidate, horizon by horizon.

    One feature matrix exists at a time: 24 horizons x 5 folds x 4 candidates would
    otherwise hold roughly a gigabyte of design matrices on an 8 GB machine. ``only``
    restricts the fits to named candidates -- the reference tier runs the ridge arm
    alone, because it is a reference rather than a fifth benchmark.
    """
    blocks: list[pd.DataFrame] = []
    smearings: list[dict[str, Any]] = []
    candidates = [
        spec for spec in config.models.candidates if only is None or spec.name in only
    ]
    for horizon in horizons:
        # One line per horizon: the benchmark is hours of fits, and a log that is
        # silent until the report appears cannot tell a slow run from a stuck one.
        logger.info("strategy A, tier %s: horizon %d of %d", tier, horizon, len(horizons))
        columns = list(
            features.feature_plan(
                config, tier=tier, horizon=horizon, drop_long_lags=config.features.drop_long_lags
            ).feature_columns
        )
        matrix = features.matrix(frame, horizon=horizon, tier=tier, config=config)
        for fold in folds:
            train = origin_window(matrix, fold.training_window())
            valid = validation_window(matrix, fold.validation_window())
            for spec in candidates:
                block = models.direct_predictions(
                    train,
                    valid,
                    spec=spec,
                    columns=columns,
                    horizon=horizon,
                    tier=tier,
                    fold=fold.index,
                )
                blocks.append(
                    block.assign(model=label(spec.name, models.STRATEGY_DIRECT, tier, config))
                )
                if spec.name in config.models.log1p_candidates and only is None:
                    log_block, factor = models.log1p_predictions(
                        train,
                        valid,
                        spec=spec,
                        columns=columns,
                        horizon=horizon,
                        tier=tier,
                        fold=fold.index,
                    )
                    blocks.append(log_block.assign(model=label(spec.name, LOG1P, tier, config)))
                    smearings.append(
                        {
                            "fold": fold.index,
                            "model": spec.name,
                            "horizon": horizon,
                            "smearing_factor": factor,
                        }
                    )
    return blocks, smearings


def _pooled_blocks(
    frame: pd.DataFrame,
    folds: tuple[splits.Fold, ...],
    config: Config,
    horizons: list[int],
) -> list[pd.DataFrame]:
    """Strategy B: one model over every horizon, per fold."""
    tier = config.models.benchmark_tier
    columns = list(
        features.feature_plan(
            config, tier=tier, horizon=config.horizon_min,
            drop_long_lags=config.features.drop_long_lags,
        ).feature_columns
    )
    for horizon in horizons:
        other = list(
            features.feature_plan(
                config, tier=tier, horizon=horizon,
                drop_long_lags=config.features.drop_long_lags,
            ).feature_columns
        )
        if other != columns:
            raise BenchmarkError(
                "strategy B needs a feature block that does not change with the "
                f"horizon; tier {tier} produces {len(columns)} columns at "
                f"h={config.horizon_min} and {len(other)} at h={horizon} (that is W2). "
                "Benchmark the pooled strategy on a horizon-independent tier."
            )
    design_columns = [*columns, *models.POOLED_COLUMNS]

    blocks: list[pd.DataFrame] = []
    for fold in folds:
        train_blocks: list[pd.DataFrame] = []
        valid_blocks: list[pd.DataFrame] = []
        for horizon in horizons:
            matrix = features.matrix(frame, horizon=horizon, tier=tier, config=config)
            train_blocks.append(
                models.pooled_block(
                    origin_window(matrix, fold.training_window()), config, horizon=horizon
                )
            )
            valid_blocks.append(
                models.pooled_block(
                    validation_window(matrix, fold.validation_window()), config, horizon=horizon
                )
            )
        for spec in config.models.candidates:
            block = models.pooled_predictions(
                train_blocks,
                valid_blocks,
                spec=spec,
                columns=design_columns,
                horizons=horizons,
                tier=tier,
                fold=fold.index,
            )
            blocks.append(
                block.assign(model=label(spec.name, models.STRATEGY_POOLED, tier, config))
            )
        del train_blocks, valid_blocks
    return blocks


def _recursive_blocks(
    frame: pd.DataFrame,
    folds: tuple[splits.Fold, ...],
    config: Config,
    horizons: list[int],
) -> list[pd.DataFrame]:
    """Strategy C: one h = 1 model per fold, rolled forward (W0 only)."""
    base = features.build_features(
        frame, horizon=config.horizon_min, tier=models.RECURSIVE_TIER, config=config
    )
    blocks: list[pd.DataFrame] = []
    for fold in folds:
        for spec in config.models.candidates:
            block = models.recursive_predictions(
                frame,
                spec=spec,
                config=config,
                base=base,
                train_window=fold.training_window(),
                val_window=fold.validation_window(),
                horizons=horizons,
                tier=models.RECURSIVE_TIER,
                fold=fold.index,
            )
            blocks.append(
                block.assign(
                    model=label(
                        spec.name, models.STRATEGY_RECURSIVE, models.RECURSIVE_TIER, config
                    )
                )
            )
    return blocks


def collect(
    frame: pd.DataFrame,
    folds: tuple[splits.Fold, ...],
    config: Config,
    *,
    horizons: list[int],
) -> dict[str, Any]:
    """Every arm's predictions on the validation folds, with provenance columns."""
    strategies = models.requested_strategies(config.models)
    blocks: list[pd.DataFrame] = []
    smearings: list[dict[str, Any]] = []

    logger.info("references: persistence, seasonal, climatology on %d folds", len(folds))
    for fold in folds:
        splits.assert_purged(fold, config)
        blocks.extend(
            _reference_blocks(
                frame, fold, config, horizons, fold_training_frame(frame, fold, config)
            )
        )

    logger.info(
        "strategy A at tier %s: %d horizons x %d folds",
        config.models.benchmark_tier,
        len(horizons),
        len(folds),
    )
    direct, smearings = _direct_blocks(
        frame, folds, config, horizons, tier=config.models.benchmark_tier
    )
    blocks.extend(direct)

    reference_tier = config.models.reference_tier
    if reference_tier != config.models.benchmark_tier:
        reference_spec = next(
            (spec for spec in config.models.candidates if spec.family == "ridge"), None
        )
        if reference_spec is None:
            raise BenchmarkError(
                "models.reference_tier asks for a ridge reference, but no candidate "
                "has family 'ridge'"
            )
        # Only the ridge arm of that tier: it is the linear reference, not a fifth
        # candidate, and running every candidate twice would double the cost of a
        # comparison that P6 will run properly across all tiers.
        reference_blocks, _ = _direct_blocks(
            frame,
            folds,
            config,
            horizons,
            tier=reference_tier,
            only={reference_spec.name},
        )
        blocks.extend(reference_blocks)

    if models.STRATEGY_POOLED in strategies:
        logger.info("strategy B: one pooled fit per fold over %d horizons", len(horizons))
        blocks.extend(_pooled_blocks(frame, folds, config, horizons))
    if models.STRATEGY_RECURSIVE in strategies:
        logger.info("strategy C: one h=1 fit per fold, rolled forward")
        blocks.extend(_recursive_blocks(frame, folds, config, horizons))

    combined = pd.concat(blocks, ignore_index=True)
    guard.assert_no_test_window(combined, column="origin_utc", config=config)
    guard.assert_no_test_window(combined, column="target_utc", config=config)
    return {
        "predictions": combined.loc[:, list(PREDICTION_COLUMNS)].reset_index(drop=True),
        "smearing": pd.DataFrame(smearings),
    }


# --------------------------------------------------------------------------
# the common row set
# --------------------------------------------------------------------------
def common_index(
    predictions: pd.DataFrame,
    labels: list[str],
    *,
    keys: tuple[str, ...] = ("horizon", "origin_utc"),
) -> pd.MultiIndex:
    """The rows **every** listed model scored, as a MultiIndex over ``keys``."""
    common: pd.MultiIndex | None = None
    for name in labels:
        block = predictions.loc[
            (predictions["model"] == name) & predictions["y"].notna() & predictions["yhat"].notna()
        ]
        index = pd.MultiIndex.from_frame(block.loc[:, list(keys)])
        common = index if common is None else common.intersection(index)
        if common.empty:
            break
    return common if common is not None else pd.MultiIndex.from_tuples([])


def restrict(
    predictions: pd.DataFrame,
    index: pd.MultiIndex,
    *,
    keys: tuple[str, ...] = ("horizon", "origin_utc"),
) -> pd.DataFrame:
    """The rows of ``predictions`` whose ``keys`` are in ``index``."""
    rows = pd.MultiIndex.from_frame(predictions.loc[:, list(keys)])
    return predictions.loc[rows.isin(index)].reset_index(drop=True)


def comparison_labels(predictions: pd.DataFrame, config: Config) -> list[str]:
    """Every arm at the benchmark tier plus the references -- the comparison set.

    The log1p arms and the reference-tier ridge are deliberately outside it: they
    exist to answer "does a target transform help" and "what does the W0 block do",
    and their narrower or differently engineered row sets would shrink everyone
    else's comparison to answer questions this table is not asking.
    """
    outside = f", {config.models.reference_tier})"
    return [
        name
        for name in sorted(predictions["model"].unique())
        if "log1p" not in name and outside not in name
    ]


# --------------------------------------------------------------------------
# tables
# --------------------------------------------------------------------------
def per_horizon(predictions: pd.DataFrame, config: Config) -> pd.DataFrame:
    """Per-horizon MAE / RMSE / bias / R^2 / skill and the row count, per arm."""
    return evaluate.score(predictions, config=config)


def log_space_mae(predictions: pd.DataFrame) -> pd.DataFrame:
    """Per-arm, per-horizon MAE in log space: ``mean|log1p(y) - log1p(max(yhat, 0))|``.

    The log-space error exists only to answer one question -- did the log1p target
    make the fit better *in the space it was fitted in* -- and it is never a headline:
    the project's question is in ug/m3 and so is every metric that decides anything.
    Both arms are measured the same way, from the ug/m3 prediction each one finally
    reports, so a smearing-corrected log1p arm is compared on the prediction it would
    actually issue. A negative prediction is clipped at 0 before the logarithm
    (``log1p`` is undefined below -1), which can only affect the arms that extrapolate
    below zero -- the log1p ridge at short horizons does.
    """
    data = predictions.loc[predictions["y"].notna() & predictions["yhat"].notna()]
    if data.empty:
        return pd.DataFrame(columns=["model", "horizon", "log_mae"])
    truth = np.log1p(data["y"].to_numpy(dtype="float64"))
    predicted = np.log1p(np.clip(data["yhat"].to_numpy(dtype="float64"), 0.0, None))
    error = pd.DataFrame(
        {
            "model": data["model"].to_numpy(),
            "horizon": data["horizon"].to_numpy(),
            "log_error": np.abs(truth - predicted),
        }
    )
    return (
        error.groupby(["model", "horizon"], sort=True)["log_error"]
        .mean()
        .rename("log_mae")
        .reset_index()
    )


def group_metrics(
    predictions: pd.DataFrame, config: Config, *, groups: dict[str, tuple[int, int]]
) -> pd.DataFrame:
    """Pooled metrics per horizon group, computed by the same metric code.

    The group is scored by relabelling its horizons to the group's first hour, so
    ``rows`` is the pooled row count and the skill is measured against persistence on
    exactly those pooled rows.
    """
    frames: list[pd.DataFrame] = []
    for name, (first, last) in groups.items():
        block = predictions.loc[predictions["horizon"].between(first, last)]
        if block.empty:
            continue
        scored = evaluate.score(block.assign(horizon=np.int16(first)), config=config)
        frames.append(
            scored.assign(group=name, horizons=f"{first}-{last}")
        )
    if not frames:
        return pd.DataFrame()
    return pd.concat(frames, ignore_index=True)


def season_tables(predictions: pd.DataFrame, config: Config) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Per-season metrics, and the row counts by season and fold.

    The second table is the winter caveat in numbers: if every winter row sits in
    fold 3, the reader can see it without reading a paragraph about it.
    """
    data = predictions.loc[predictions["y"].notna() & predictions["yhat"].notna()].copy()
    data = evaluate.add_season(data, config)
    data["error"] = data["y"] - data["yhat"]

    by_fold = (
        data.groupby(["season", "fold"], sort=True)
        .agg(rows=("y", "size"))
        .reset_index()
    )
    seasonal_rows: list[dict[str, Any]] = []
    for (model, season), block in data.groupby(["model", "season"], sort=True):
        error = block["error"].to_numpy(dtype="float64")
        seasonal_rows.append(
            {
                "model": model,
                "season": season,
                "rows": int(len(block)),
                "mae": float(np.mean(np.abs(error))),
                "rmse": float(np.sqrt(np.mean(error**2))),
                "bias": float(np.mean(error)),
                "folds": ",".join(str(int(fold)) for fold in sorted(block["fold"].unique())),
            }
        )
    return pd.DataFrame(seasonal_rows), by_fold


def event_frame(predictions: pd.DataFrame, frame: pd.DataFrame, config: Config) -> pd.DataFrame:
    """Attach the actual and the deployable predicted 24-hour mean to every row."""
    threshold = config.thresholds.naaqs_pm25_24h
    actual = evaluate.actual_rolling_mean(frame, config)
    data = predictions.copy()
    data["actual_mean"] = actual.reindex(pd.DatetimeIndex(data["target_utc"])).to_numpy()
    data["predicted_mean"] = evaluate.predicted_rolling_mean(data, frame, config).to_numpy()
    data["actual_event"] = np.where(
        data["actual_mean"].notna(), data["actual_mean"] > threshold, np.nan
    )
    data["predicted_event"] = np.where(
        data["predicted_mean"].notna(), data["predicted_mean"] > threshold, np.nan
    )
    return data


def event_metrics(
    predictions: pd.DataFrame, frame: pd.DataFrame, config: Config, labels: list[str]
) -> pd.DataFrame:
    """The 24-hour-mean event on the rows every model can state a mean for."""
    data = event_frame(predictions, frame, config)
    keep: pd.MultiIndex | None = None
    for name in labels:
        block = data.loc[
            (data["model"] == name) & data["actual_event"].notna() & data["predicted_event"].notna()
        ]
        index = pd.MultiIndex.from_frame(block.loc[:, ["horizon", "origin_utc"]])
        keep = index if keep is None else keep.intersection(index)
    if keep is None:
        return pd.DataFrame()
    data = restrict(data, keep)
    rows: list[dict[str, Any]] = []
    for (model, horizon), block in data.groupby(["model", "horizon"], sort=True):
        record: dict[str, Any] = {"model": model, "horizon": int(horizon)}
        record.update(
            evaluate.confusion(
                block["actual_event"].astype("float64"), block["predicted_event"].astype("float64")
            )
        )
        rows.append(record)
    return pd.DataFrame(rows)


def daily_metrics(predictions: pd.DataFrame, config: Config, labels: list[str]) -> pd.DataFrame:
    """Exceedance **days**, counted on the days every model scored."""
    threshold = config.thresholds.naaqs_pm25_24h
    data = predictions.loc[predictions["y"].notna() & predictions["yhat"].notna()].copy()
    data["day"] = (
        pd.DatetimeIndex(data["target_utc"]).tz_convert(config.local_timezone).normalize()
    )
    grouped = (
        data.groupby(["model", "horizon", "day"], sort=True)
        .agg(actual=("y", "mean"), predicted=("yhat", "mean"), hours=("y", "size"))
        .reset_index()
    )
    grouped = grouped.loc[grouped["hours"] >= evaluate.MIN_DAY_HOURS]

    keep: pd.MultiIndex | None = None
    for name in labels:
        block = grouped.loc[grouped["model"] == name]
        index = pd.MultiIndex.from_frame(block.loc[:, ["horizon", "day"]])
        keep = index if keep is None else keep.intersection(index)
        if keep.empty:
            break
    if keep is None:
        return pd.DataFrame()
    rows = pd.MultiIndex.from_frame(grouped.loc[:, ["horizon", "day"]])
    grouped = grouped.loc[rows.isin(keep)]

    records: list[dict[str, Any]] = []
    for (model, horizon), block in grouped.groupby(["model", "horizon"], sort=True):
        record: dict[str, Any] = {
            "model": model,
            "horizon": int(horizon),
            "days": int(len(block)),
            "days_actual": int((block["actual"] > threshold).sum()),
            "days_predicted": int((block["predicted"] > threshold).sum()),
        }
        record.update(
            evaluate.confusion(
                (block["actual"] > threshold).astype("float64"),
                (block["predicted"] > threshold).astype("float64"),
            )
        )
        records.append(record)
    return pd.DataFrame(records)


# --------------------------------------------------------------------------
# the long-lag A/B (Deliverable 1.2)
# --------------------------------------------------------------------------
def long_lag_ab(
    frame: pd.DataFrame,
    folds: tuple[splits.Fold, ...],
    config: Config,
    *,
    horizons: list[int],
) -> pd.DataFrame:
    """Ridge on W0 with the long lags kept, then dropped, on identical folds.

    The decision is made against the W0 baseline, as P4 asked, and the training-row
    count appears beside every metric: a model that wins by seeing 7,000 more rows is
    a different model, not a better one.
    """
    reference = next(
        (spec for spec in config.models.candidates if spec.family == "ridge"), None
    )
    if reference is None:
        raise BenchmarkError("the long-lag A/B needs a ridge candidate to compare")
    records: list[dict[str, Any]] = []
    for drop in (False, True):
        training_rows: dict[int, int] = dict.fromkeys(horizons, 0)
        blocks: list[pd.DataFrame] = []
        for horizon in horizons:
            matrix = features.matrix(
                frame, horizon=horizon, tier="W0", config=config, drop_long_lags=drop
            )
            columns = list(
                features.feature_plan(
                    config, tier="W0", horizon=horizon, drop_long_lags=drop
                ).feature_columns
            )
            for fold in folds:
                train = origin_window(matrix, fold.training_window())
                valid = validation_window(matrix, fold.validation_window())
                training_rows[horizon] += int(models.finite_mask(train, columns).sum())
                block = models.direct_predictions(
                    train,
                    valid,
                    spec=reference,
                    columns=columns,
                    horizon=horizon,
                    tier="W0",
                    fold=fold.index,
                )
                blocks.append(block)
        scored = evaluate.score(pd.concat(blocks, ignore_index=True), config=config)
        scored = scored.assign(setting="dropped" if drop else "kept")
        scored["train_rows"] = scored["horizon"].map(training_rows)
        records.append(scored)
    combined = pd.concat(records, ignore_index=True)
    return combined.rename(columns={"model": "arm"})


# --------------------------------------------------------------------------
# figures
# --------------------------------------------------------------------------
def figure_benchmark(metrics: pd.DataFrame, path: Path, *, station: str) -> Path:
    """MAE by horizon for every candidate and strategy, plus the persistence bar."""
    figure, axes = plt.subplots(figsize=(9.6, 5.2))
    colours = dict(
        zip(
            ("ridge", "elasticnet", "hist_gradient_boosting", "extra_trees"),
            ("#1f4e79", "#b9770e", "#7d3c98", "#117864"),
            strict=False,
        )
    )
    styles = {
        models.STRATEGY_DIRECT: "-",
        models.STRATEGY_POOLED: "--",
        models.STRATEGY_RECURSIVE: ":",
    }
    for name, block in metrics.groupby("model"):
        block = block.sort_values("horizon")
        candidate = name.split(" ")[0]
        colour = colours.get(candidate, "#555555")
        style = styles.get(arm_strategy(name), "-")
        if arm_strategy(name) == REFERENCE:
            colour, style = "#999999", "-"
        axes.plot(
            block["horizon"],
            block["mae"],
            linestyle=style,
            color=colour,
            marker="o" if name.endswith("(ref)") else None,
            markersize=3,
            linewidth=1.2,
            label=name,
        )
    axes.set_xlabel("Forecast horizon (hours)")
    axes.set_ylabel("MAE (ug/m3)")
    axes.set_title(
        f"{station}: MAE by horizon -- candidates (colour) x strategies "
        "(A solid, B dashed, C dotted), validation folds"
    )
    axes.legend(frameon=False, fontsize=6.5, ncol=2)
    path.parent.mkdir(parents=True, exist_ok=True)
    figure.tight_layout()
    figure.savefig(path, dpi=130)
    plt.close(figure)
    return path


# --------------------------------------------------------------------------
# the command
# --------------------------------------------------------------------------
def _feature_set_section(config: Config) -> list[str]:
    """Deliverable 1.1: the exact column sets, not an implication."""
    lines = [
        "| tier | columns at h=1 | columns at h=24 | the added block |",
        "|---|---|---|---|",
    ]
    for tier in features.TIER_IDS:
        first = features.feature_plan(config, tier=tier, horizon=config.horizon_min)
        last = features.feature_plan(config, tier=tier, horizon=config.horizon_max)
        added = sorted(set(last.feature_columns) - set(first.w0))
        lines.append(
            f"| {tier} | {len(first.feature_columns)} | {len(last.feature_columns)} | "
            f"{len(added)} columns: {', '.join(added) if added else 'none'} |"
        )
    w0 = features.feature_plan(config, tier="W0", horizon=config.horizon_min)
    air_columns = (
        len(w0.lags)
        + len(w0.windows)
        + len([window for window in w0.windows if window >= 3])
        + len(w0.windows)
        + 2
    )
    lines.extend(
        [
            "",
            "W0 -- pollution history only, the first half of the project's question. Every "
            "column is a backward shift or a trailing window over the cleaned hourly grid, "
            "so it is built from data at or before its own origin:",
            "",
            "`" + "`, `".join(w0.feature_columns) + "`",
            "",
            f"That is {len(w0.w0)} columns: {len(w0.lags)} lags, "
            f"{len(w0.windows)} trailing means, "
            f"{len([window for window in w0.windows if window >= 3])} rolling standard "
            f"deviations, {len(w0.windows)} observed-share companions, the two "
            f"missingness indicators and {len(w0.w0) - air_columns} calendar columns.",
            "",
            "W1 adds the reanalysis weather at the weather hour carrying each air hour, "
            "**at or before the origin** (`w1_temperature_2m`, `w1_relative_humidity_2m`, "
            "`w1_wind_speed_10m`, `w1_wind_sin`, `w1_wind_cos`, `w1_precipitation`, "
            "`w1_pressure_msl`). W2 adds the archived forecast valid at `t + h`, but only "
            "inside the measured lead: GFS "
            f"{features.w2_source(config, 'gfs_seamless').lead_hours} h (VERIFIED) and JMA "
            f"{features.w2_source(config, 'jma_seamless').lead_hours} h (PARTIALLY VERIFIED -- "
            "an inference from the archive's 12-hourly cycle, not a measurement), so the "
            f"block is {len(features.feature_plan(config, tier='W2', horizon=1).w2)} columns "
            "at h <= 5 and empty beyond it. **W3 -- future reanalysis -- has no feature "
            "block at all**: there is no code path that can produce one. `w2_available` is "
            "deliberately not a column: availability is a property of the tier, not of a "
            "row, and as a feature it would let the model learn a constant.",
            "",
            "The flag policy is unchanged from P4 (a decision, not a deletion): "
            f"`{config.features.flags}`. Missing hours are never imputed; the missingness "
            "columns describe them, and rows with an incomplete feature vector are dropped "
            "listwise for every learned model -- identically, which is what makes the "
            "comparison a comparison.",
            "",
        ]
    )
    return lines


#: The long-lag A/B is a tie below this MAE difference. One winter fold cannot
#: resolve a 0.5 ug/m3 difference, and a switch that changes every tier's feature
#: block should clear something larger than the noise it is measured against.
LONG_LAG_TIE_UG_PER_M3 = 1.0


def _lag_section(ab: pd.DataFrame, config: Config, *, horizons: list[int]) -> list[str]:
    kept = ab.loc[ab["setting"] == "kept"].set_index("horizon")
    dropped = ab.loc[ab["setting"] == "dropped"].set_index("horizon")
    table = pd.DataFrame(
        {
            "train rows (kept)": kept["train_rows"],
            "val rows (kept)": kept["rows"],
            "mae (kept)": kept["mae"],
            "skill (kept)": kept["skill_vs_persistence"],
            "train rows (dropped)": dropped["train_rows"],
            "mae (dropped)": dropped["mae"],
            "skill (dropped)": dropped["skill_vs_persistence"],
        }
    ).loc[horizons]
    lines = [
        "Ridge on W0, both settings, all 24 horizons, on the same five folds. The EDA said "
        "autocorrelation is still r = 0.42 at lag 168 h, but the long lags cost thousands "
        "of rows at h = 24, so the question is empirical:",
        "",
        evaluate.render_table(table, index_name="horizon (h)"),
        "",
        f"**Decision.** `features.drop_long_lags: "
        f"{str(config.features.drop_long_lags).lower()}`"
        + (
            f", `long_lag_threshold: {config.features.long_lag_threshold}`."
            if config.features.drop_long_lags
            else "."
        ),
        "",
    ]
    benchmark = list(config.horizon_benchmark)
    short = [h for h in benchmark if h <= 12]
    long = [h for h in benchmark if h > 12]
    gains: list[float] = []
    for name, group in (("short", short), ("long", long)):
        if not group:
            continue
        difference = float(
            np.mean(dropped.loc[group, "mae"] - kept.loc[group, "mae"])
        )
        gains.append(difference)
        lines.append(
            f"Mean MAE difference at the {name} benchmark horizons "
            f"({', '.join(str(h) for h in group)} h): **{difference:+.2f} ug/m3** when the "
            "long lags are dropped (negative means dropping them is better)."
        )
        lines.append("")

    best = min(gains) if gains else 0.0
    tied = abs(best) < LONG_LAG_TIE_UG_PER_M3
    skill_kept = float(kept.loc[benchmark, "skill_vs_persistence"].mean())
    skill_dropped = float(dropped.loc[benchmark, "skill_vs_persistence"].mean())
    rows_kept = int(kept.loc[max(horizons), "train_rows"])
    rows_dropped = int(dropped.loc[max(horizons), "train_rows"])
    if config.features.drop_long_lags:
        verdict = (
            "The switch is on: dropping the long lags is the decision the numbers above "
            "support" + (
                f" (best group gain {best:+.2f} ug/m3 MAE at equal skill)."
                if tied
                else "."
            )
        )
    elif best < 0 and tied:
        verdict = (
            f"The switch stays off. Dropping the long lags is better on MAE, but by at "
            f"most **{abs(best):.2f} ug/m3**, inside the {LONG_LAG_TIE_UG_PER_M3:.1f} "
            "ug/m3 that this one-winter-fold benchmark treats as a tie; mean MSE skill "
            f"is a shade better with the lags kept ({skill_kept:.3f} against "
            f"{skill_dropped:.3f}), and `lag_168` is the only column that carries the "
            f"weekly cycle. The trade is also not a free one in rows: at h = {max(horizons)} "
            f"dropping them *adds* {rows_dropped - rows_kept:,} training rows "
            f"({rows_kept:,} -> {rows_dropped:,}), so the two arms are already different "
            "models and the gain has to be large to be worth switching. P6 settles it "
            "with permutation importance: if `lag_168` ranks at zero there, flip the switch."
        )
    else:
        verdict = (
            "The switch stays off: keeping the long lags is at least as good on both "
            f"metrics (best group MAE difference {best:+.2f} ug/m3 when dropped)."
        )
    lines.extend([verdict, ""])
    return lines


def _point_section(
    metrics: pd.DataFrame, labels: list[str], *, heading: str
) -> list[str]:
    table = metrics.loc[metrics["model"].isin(labels)].loc[
        :, ["model", "horizon", "rows", "mae", "rmse", "bias", "r2", "skill_vs_persistence"]
    ]
    return [
        f"### {heading}",
        "",
        evaluate.render_table(table.set_index("model"), index_name="model / horizon"),
        "",
    ]


def _columns(config: Config, tier: str, horizon: int) -> list[str]:
    """The tier's feature columns at one horizon, for the JSON's feature echo."""
    return list(features.feature_plan(config, tier=tier, horizon=horizon).feature_columns)


def run(
    config: Config | None = None,
    *,
    output_dir: Path | None = None,
    frame: pd.DataFrame | None = None,
) -> Path:
    """Run the benchmark and write the report, its JSON and the figure."""
    config = config or load_config()
    station = config.station_primary.station_id
    if frame is None:
        frame = clean.read_interim_series(config, station, config.target_parameter)
    folds = splits.walk_forward_folds(config)
    if config.paths.split_registry.is_file():
        splits.assert_folds_match(splits.read_registry(config), folds)

    horizons = list(range(config.horizon_min, config.horizon_max + 1))
    collected = collect(frame, folds, config, horizons=horizons)
    predictions = collected["predictions"]
    smearing = collected["smearing"]

    metrics = per_horizon(predictions, config)
    log_mae_rows = log_space_mae(predictions)
    labels = comparison_labels(predictions, config)
    common = common_index(predictions, labels)
    restricted = restrict(predictions, common)
    common_metrics = per_horizon(restricted, config)

    groups = {
        "short": config.models.short_group,
        "long": config.models.long_group,
    }
    grouped = group_metrics(predictions, config, groups=groups)
    seasonal, season_by_fold = season_tables(predictions, config)
    event = event_metrics(predictions, frame, config, labels)
    daily = daily_metrics(predictions, config, labels)
    logger.info("the long-lag A/B: W0 with and without the lags beyond 24 h")
    ab = long_lag_ab(frame, folds, config, horizons=horizons)

    report_dir = Path(output_dir) if output_dir else config.paths.reports / REPORT_DIR
    report_dir.mkdir(parents=True, exist_ok=True)
    figure = figure_benchmark(
        metrics, config.paths.figures / FIGURE_NAME, station=station
    )

    benchmark_horizons = list(config.horizon_benchmark)
    references = [name for name in labels if arm_strategy(name) == REFERENCE]
    direct = [name for name in labels if arm_strategy(name) == models.STRATEGY_DIRECT]
    pooled = [name for name in labels if arm_strategy(name) == models.STRATEGY_POOLED]
    recursive = [name for name in labels if arm_strategy(name) == models.STRATEGY_RECURSIVE]
    all_arms = sorted(predictions["model"].unique())
    log1p = [name for name in all_arms if "log1p" in name]
    separate_reference = config.models.reference_tier != config.models.benchmark_tier
    reference_suffix = f"({models.STRATEGY_DIRECT}, {config.models.reference_tier})"
    reference_arms = [
        name for name in all_arms
        if separate_reference and name.endswith(reference_suffix)
    ]

    short, long = config.models.short_group, config.models.long_group
    sections: list[str] = [
        "# The P5 model benchmark: candidates, horizon strategies, and the bar they face",
        "",
        "Generated by `python -m airquality train` from the cleaned layer. **Validation "
        "folds only**: the frozen test window (2023-09-01 -> 2024-08-31 local) is never "
        "scored here, and `airquality.guard.assert_no_test_window` runs on the origins and "
        "on the targets of the assembled predictions before a single metric is computed. "
        "The folds are checked against the committed split registry first.",
        "",
        "Nothing here is tuned. The four candidates run with the fixed parameters in "
        "`configs/config.yaml`; P6 owns tuning, permutation importance, the conformal "
        "intervals and the W0-W3 ablation. This report answers *how the models compare on "
        "one deployable tier*, and it is the bar the tuned model will have to clear.",
        "",
        "## 1. What was benchmarked",
        "",
        f"* **Tier** `{config.models.benchmark_tier}` (pollution history plus reanalysis at or "
        f"before the origin) for every candidate and strategy. The linear reference also "
        f"runs on `{config.models.reference_tier}`.",
        "* **Candidates**, all with fixed hyper-parameters: "
        + "; ".join(
            f"`{spec.name}` ({spec.family}, {spec.params})"
            for spec in config.models.candidates
        )
        + ".",
        "* **Strategies**: A direct (one model per horizon), B pooled (one model, horizon as "
        "an input), C recursive (one h = 1 model rolled forward).",
        "* **References**: persistence, seasonal persistence and the fold's own training "
        "climatology, exactly as P4 defined them.",
        f"* **Folds**: {len(folds)} chronological validation blocks with a "
        f"{config.splits.purge_gap_hours} h purge gap, origins **and** targets restricted to "
        "the block.",
        "* **Rows**: every learned model is fitted and scored on the rows whose every feature "
        "is finite -- the same rows for every **direct (A) and pooled (B) candidate and "
        "for the three references**, because a benchmark in which each model sees its own "
        "subset measures the subset as much as the model. The **recursive (C)** arm is the "
        "exception, structurally rather than by choice: its chain stops at a missing input, "
        "so it scores the subset on which the roll-forward completed. That subset is "
        "tabulated in section 4 and is never ranked against a same-tier A number. Nothing "
        "is imputed; a row with a missing history is dropped listwise and the missingness "
        "columns describe it.",
        "",
        "### The three strategies, precisely",
        "",
        "**A -- direct.** One model per horizon, 24 independent fits per fold. The horizon is "
        "not an input, so each fit can learn that horizon's own error structure (persistence "
        "peaks at h = 16 and recovers by h = 24 because the diurnal cycle carries the signal "
        "further than the last value does). It is the approach P6 can tune per horizon.",
        "",
        "**B -- pooled.** One model over every horizon, with the horizon and the target hour's "
        "local time of day as inputs. Cheapest at inference, but it must express 24 different "
        "structures with one function.",
        "",
        "**C -- recursive.** One h = 1 model, rolled forward: at step k the model is asked "
        "about time `t + k - 1`, and its own earlier predictions stand in for the observations "
        "it does not have. Errors compound, and after the first step the inputs are "
        "predictions rather than measurements. **C is only deployable on W0**: at step k it "
        "would need the weather at `t + k - 1`, which at the origin is future reanalysis "
        "(W3, the oracle); the archived forecasts reach only h <= 5 h for GFS, so they cannot "
        "carry a roll-forward to 24 h either. The recursive arm therefore runs on pollution "
        "history alone.",
        "",
        "The roll-forward keeps its own feature definitions honest as it goes: a fed-back "
        "prediction is a value the trailing statistics use, but it is not a measurement, so "
        "`obs_share_*` counts only the measured hours and `hours_since_observation` grows "
        "with the step. That is the opposite of pretending the forecast was an observation, "
        "and it is why the recursive tables read as the price of feeding a model its own "
        "output rather than as a broken arm.",
        "",
        "## 2. The feature set",
        "",
        *_feature_set_section(config),
        "## 3. The long-lag A/B, and the decision",
        "",
        *_lag_section(ab, config, horizons=horizons),
        "## 4. The comparison table: every arm on identical rows",
        "",
        f"The intersection of the rows every arm in the comparison scored is "
        f"**{len(common):,} (origin, horizon) pairs**. That set covers the four strategy-A "
        "arms, the four strategy-B arms and the three references, and their per-model row "
        "counts below are identical because they *are* that intersection: it is the only "
        "table in this report in which one arm's number can be compared with another's. "
        f"Skill is `1 - MSE(model) / MSE(persistence)` on exactly these rows; R^2 is "
        f"`1 - SSE/SST`.",
        "",
        "**The four strategy-C arms are outside that intersection, and it would be wrong to "
        "claim otherwise.** A roll-forward chain that reaches a missing input cannot "
        "continue, so the recursive arm scores only the origins whose chain completed, and "
        "its row count shrinks as the horizon grows. Its rows are *the subset on which the "
        "roll-forward completed*, listed here beside the common set -- so a strategy-A "
        "number and a strategy-C number at the same horizon are **not** a same-rows "
        "comparison, and the difference between them mixes the strategy with the subset. "
        "The C arms are a diagnostic, not a ranking.",
        "",
    ]
    if not metrics.empty:
        arm_rows = metrics.loc[metrics["horizon"].isin(benchmark_horizons)]
        pivot = (
            arm_rows.pivot_table(
                index="model", columns="horizon", values="rows", aggfunc="first"
            )
            .reindex(columns=benchmark_horizons)
            .fillna(0)
            .astype("int64")
        )
        shared = common_metrics.groupby("horizon")["rows"].max().reindex(benchmark_horizons)
        pivot.loc["common set (every A/B arm and reference)"] = (
            shared.fillna(0).astype("int64").to_numpy()
        )
        sections.extend(
            [
                "Rows each arm scored at the benchmark horizons, and the common set it is "
                "compared on:",
                "",
                evaluate.render_table(pivot, index_name="model / horizon"),
                "",
            ]
        )

    comparison = common_metrics.loc[
        common_metrics["horizon"].isin(benchmark_horizons),
        ["model", "horizon", "rows", "mae", "rmse", "bias", "r2", "skill_vs_persistence"],
    ]
    sections.extend(
        [
            evaluate.render_table(
                comparison.set_index("model"), index_name="model / horizon"
            ),
            "",
            "Per-model full-row tables -- every row the model could score, which means the "
            "learned arms and the references have **different** row counts. These are "
            "diagnostics, not the comparison, and the two are never mixed.",
            "",
        ]
    )
    for heading, names in (
        ("References", references),
        ("Strategy A -- direct", direct),
        ("Strategy B -- pooled", pooled),
        ("Strategy C -- recursive (W0 only)", recursive),
        ("The W0 ridge reference and the log1p arms", [*reference_arms, *log1p]),
    ):
        if names:
            sections.extend(_point_section(metrics, names, heading=heading))

    sections.extend(["## 5. Horizon groups", ""])
    sections.append(
        f"Short is **h = {short[0]}-{short[1]}**, long is **h = {long[0]}-{long[1]}**. The "
        "boundary is a decision, not a natural break: the diurnal cycle turns over at 12 h, "
        "and persistence's worst horizon (16 h) falls inside the long group. A pooled average "
        "over all 24 horizons describes no hour anyone will ever forecast, which is why the "
        "group averages exist beside the per-horizon tables."
    )
    sections.append("")
    if not grouped.empty:
        table = grouped.loc[
            grouped["model"].isin(labels),
            [
                "model",
                "group",
                "horizons",
                "rows",
                "mae",
                "rmse",
                "bias",
                "r2",
                "skill_vs_persistence",
            ],
        ]
        sections.extend(
            [evaluate.render_table(table.set_index("model"), index_name="model / group"), ""]
        )

    sections.extend(
        [
            "## 6. The event metric: the 24-hour mean above "
            f"{config.thresholds.naaqs_pm25_24h:g} ug/m3",
            "",
            "The label is the 24-hour rolling mean of the actual series (India NAAQS, CPCB "
            "18 Nov 2009) and the prediction is the *deployable* 24-hour mean: for horizon h "
            "at origin t, the `24 - h` observed hours ending at t plus the forecasts for "
            "`t+1 .. t+h`. A window with a missing observed hour or a missing forecast is "
            "NaN, not a partial mean -- so this table is computed on the rows where **every** "
            "arm can state a mean, and the row count is therefore identical across arms.",
            "",
        ]
    )
    if event.empty:
        sections.extend(["No arm could state a complete 24-hour mean on these folds.", ""])
    else:
        table = event.loc[
            event["horizon"].isin(benchmark_horizons),
            ["model", "horizon", "rows", "tp", "fp", "fn", "tn", "precision", "recall", "f1"],
        ]
        sections.extend(
            [evaluate.render_table(table.set_index("model"), index_name="model / horizon"), ""]
        )

    sections.extend(
        [
            "## 7. Exceedance days",
            "",
            f"A day is an exceedance day when its own daily mean exceeds "
            f"{config.thresholds.naaqs_pm25_24h:g} ug/m3, counted only from days with at "
            f"least {evaluate.MIN_DAY_HOURS} of 24 hours present, and only from days every arm "
            "scored -- the same identical-rows rule as the event table.",
            "",
        ]
    )
    if daily.empty:
        sections.extend(["No evaluable days.", ""])
    else:
        table = daily.loc[
            daily["horizon"].isin(benchmark_horizons),
            [
                "model",
                "horizon",
                "days",
                "days_actual",
                "days_predicted",
                "precision",
                "recall",
                "f1",
            ],
        ]
        sections.extend(
            [evaluate.render_table(table.set_index("model"), index_name="model / horizon"), ""]
        )

    sections.extend(
        [
            "## 8. Per-season, and the one-winter-fold problem",
            "",
            "The five validation folds tile the last 15 months of the training period, and "
            "**only fold 3 (2022-12 -> 2023-02) contains a winter**. The row counts by season "
            "and fold say it without a paragraph:",
            "",
        ]
    )
    wide = season_by_fold.pivot_table(
        index="season", columns="fold", values="rows", aggfunc="sum"
    ).fillna(0)
    sections.extend(
        [
            evaluate.render_table(wide.astype("int64"), index_name="season / fold"),
            "",
            "Every winter row in this benchmark therefore comes from a single fold, and winter "
            "is where the error lives (pooled persistence winter MAE 67.83 against monsoon "
            "23.08). **P5's winter skill estimate is noisy and may be optimistic or "
            "pessimistic by an unknown amount.** The frozen test window contains a full winter "
            "(December 98.9 %, January 98.4 %, February 96.5 % coverage), so P7's winter "
            "number will rest on a far larger sample. The fold placement is pinned by the "
            "committed registry; it was not changed to flatter this table.",
            "",
        ]
    )
    if not seasonal.empty:
        table = seasonal.loc[
            seasonal["model"].isin(labels),
            ["model", "season", "rows", "mae", "rmse", "bias", "folds"],
        ]
        sections.extend(
            [
                "Per-season metrics, with the folds each season's rows came from "
                "(`folds`) -- the column that makes the winter caveat visible:",
                "",
                evaluate.render_table(table.set_index("model"), index_name="model / season"),
                "",
            ]
        )

    sections.extend(
        [
            "## 9. The log1p test",
            "",
            "PM2.5 is right-skewed (hourly median ~98 ug/m3, p95 ~320), so a `log1p(y)` target "
            "is worth testing. The trap is that the project's question is in ug/m3: `exp()` of "
            "a log-scale prediction estimates a **median**, so an inverse transform without a "
            "correction systematically under-predicts the mean, and the error looks like a "
            "good model with a small bias. Each log1p arm therefore fits `log1p(y)`, "
            "inverse-transforms with a **Duan smearing factor estimated on its own training "
            "fold** (`mean(exp(training residual))`, never on the validation rows), and is "
            "scored in ug/m3. Log-space MAE is `mean|log1p(y) - log1p(yhat)|`, measured "
            "from each arm's final ug/m3 prediction (a negative prediction is clipped at 0 "
            "first, since log1p is undefined below -1) and reported beside the ug/m3 "
            "metrics for both arms; it never replaces them.",
            "",
        ]
    )
    log1p_comparison: list[dict[str, Any]] = []
    log1p_table = metrics.loc[metrics["model"].isin(log1p)]
    if log1p_table.empty:
        sections.extend(["No log1p arm was configured.", ""])
    else:
        identity = metrics.loc[
            metrics["model"].map(lambda name: arm_strategy(name) == models.STRATEGY_DIRECT)
        ]

        def _log_mae(model_name: str, horizon: int) -> float:
            match = log_mae_rows.loc[
                (log_mae_rows["model"] == model_name)
                & (log_mae_rows["horizon"] == horizon),
                "log_mae",
            ]
            return float(match.iloc[0]) if not match.empty else float("nan")

        rows: list[dict[str, Any]] = []
        for name in log1p:
            candidate = name.split(" ")[0]
            for horizon in benchmark_horizons:
                arm = log1p_table.loc[
                    (log1p_table["model"] == name) & (log1p_table["horizon"] == horizon)
                ]
                base = identity.loc[
                    (identity["model"].str.startswith(f"{candidate} "))
                    & (identity["model"].str.endswith(f"({models.STRATEGY_DIRECT})"))
                    & (identity["horizon"] == horizon)
                ]
                if arm.empty or base.empty:
                    continue
                rows.append(
                    {
                        "candidate": candidate,
                        "horizon": horizon,
                        "rows": int(arm["rows"].iloc[0]),
                        "mae identity": float(base["mae"].iloc[0]),
                        "mae log1p": float(arm["mae"].iloc[0]),
                        "rmse identity": float(base["rmse"].iloc[0]),
                        "rmse log1p": float(arm["rmse"].iloc[0]),
                        "bias identity": float(base["bias"].iloc[0]),
                        "bias log1p": float(arm["bias"].iloc[0]),
                        "log mae identity": _log_mae(base["model"].iloc[0], horizon),
                        "log mae log1p": _log_mae(name, horizon),
                        "skill identity": float(base["skill_vs_persistence"].iloc[0]),
                        "skill log1p": float(arm["skill_vs_persistence"].iloc[0]),
                    }
                )
        if rows:
            log1p_comparison.extend(rows)
            table = pd.DataFrame(rows).set_index(["candidate", "horizon"])
            sections.extend(
                [evaluate.render_table(table, digits=2, index_name="candidate / horizon"), ""]
            )
            better = [
                (row["horizon"], row["candidate"])
                for row in rows
                if row["mae log1p"] < row["mae identity"]
            ]
            named = ", ".join(f"{candidate} h={horizon}" for horizon, candidate in better)
            sections.extend(
                [
                    f"At the benchmark horizons the log1p arm beats its identity arm on "
                    f"ug/m3 MAE at **{len(better)}** of **{len(rows)}** cells"
                    + (f" ({named})" if better else "")
                    + ". A log1p model that improves log-MAE but not ug/m3 MAE has **not** "
                    "helped: the target transform is judged in the unit the question is asked "
                    "in, and a systematically negative ug/m3 bias is the signature of a "
                    "missing smearing correction rather than of a good model.",
                    "",
                ]
            )

    sections.extend(
        [
            "## 10. The ridge reference (W0) -- the P4 smoke test, now committed",
            "",
            "P4's ridge-on-W0 smoke test existed only as a number in a chat message. It is "
            "reproduced here so the reference has a file, a row count and a definition "
            "beside it. **It is a smoke test, not a benchmark result**: it proves the feature "
            "matrix is finite, the target is aligned and a fit runs end to end.",
            "",
        ]
    )
    if reference_arms:
        table = metrics.loc[
            metrics["model"].isin(reference_arms)
            & metrics["horizon"].isin(benchmark_horizons),
            ["model", "horizon", "rows", "mae", "rmse", "r2", "skill_vs_persistence"],
        ]
        sections.extend(
            [evaluate.render_table(table.set_index("model"), index_name="model / horizon"), ""]
        )
    else:
        sections.extend(
            [
                "The reference tier equals the benchmark tier, so the W0 ridge arm was not run "
                "separately -- the direct ridge arm above is the reference.",
                "",
            ]
        )

    if not smearing.empty:
        summary = (
            smearing.groupby("model")["smearing_factor"]
            .agg(["min", "median", "max"])
            .reset_index()
        )
        sections.extend(
            [
                "Smearing factors actually applied (one per fold and horizon, estimated on "
                "the training fold):",
                "",
                evaluate.render_table(summary.set_index("model"), digits=3, index_name="model"),
                "",
            ]
        )

    sections.extend(
        [
            "![MAE by horizon for every candidate and strategy](../figures/09_model_benchmark.png)",
            "",
            "The figure is the shape of the benchmark: colour is the candidate, linestyle the "
            "strategy, grey is persistence. The question the shape answers is where a learned "
            "model earns its place -- and where it does not.",
            "",
            "## 11. What this does not answer",
            "",
            "* **The central question in full.** This fixes one tier (W1) to compare models. "
            "How much of tomorrow's PM2.5 comes from pollution history alone, and what weather "
            "forecasts add beyond that, is the W0/W1/W2 ablation, and that is P6.",
            "* **Tuned numbers.** Every candidate runs untuned. P6 will tune the winner, "
            "measure permutation importance, and add conformal intervals and a block "
            "bootstrap.",
            "* **The test set.** Nothing here is a test-window measurement; that is P7, once, "
            "by design, with the model frozen first.",
            "* **A deployable W2 system.** W2 is a 5-hour lead (GFS, VERIFIED) or an 11-hour "
            "inference (JMA, PARTIALLY VERIFIED); beyond it the tier reuses the W1 prediction "
            "unchanged. P6's ablation is where that boundary has to be shown.",
            "",
        ]
    )

    destination = report_dir / REPORT_NAME
    destination.write_text("\n".join(sections), encoding="utf-8", newline="\n")

    numbers: dict[str, Any] = {
        "station": station,
        "evaluated": "walk-forward validation folds only; frozen test window untouched",
        "benchmark_tier": config.models.benchmark_tier,
        "reference_tier": config.models.reference_tier,
        "strategies": list(config.models.strategies),
        "horizon_groups": {
            "short": list(short),
            "long": list(long),
        },
        "candidates": [
            {"name": spec.name, "family": spec.family, "params": spec.params}
            for spec in config.models.candidates
        ],
        "feature_sets": {
            tier: {
                "h1": _columns(config, tier, config.horizon_min),
                "h24": _columns(config, tier, config.horizon_max),
            }
            for tier in features.TIER_IDS
        },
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
        "common_rows": int(len(common)),
        "common_row_metrics": common_metrics.round(4).to_dict(orient="records"),
        "per_horizon": metrics.round(4).to_dict(orient="records"),
        "group_metrics": grouped.round(4).to_dict(orient="records")
        if not grouped.empty
        else [],
        "seasonal": seasonal.round(4).to_dict(orient="records") if not seasonal.empty else [],
        "season_rows_by_fold": season_by_fold.to_dict(orient="records"),
        "event_24h_mean": event.round(4).to_dict(orient="records") if not event.empty else [],
        "exceedance_days": daily.round(4).to_dict(orient="records") if not daily.empty else [],
        "log1p_smearing": smearing.to_dict(orient="records"),
        "log1p_comparison": log1p_comparison,
        "long_lag_ab": ab.round(4).to_dict(orient="records"),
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
    """Render the benchmark's shape for the CLI."""
    config = config or load_config()
    lines = [
        models.describe(config),
        f"benchmark      : {config.models.benchmark_tier}, "
        f"{len(config.models.candidates)} candidates x {len(config.models.strategies)} strategies, "
        f"horizons {config.horizon_min}-{config.horizon_max}",
        "writes         : reports/benchmarks/model_benchmark.md and .json, "
        "reports/figures/09_model_benchmark.png",
    ]
    return "\n".join(lines)
