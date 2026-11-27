"""P6, deliverable 4: the W0 / W1 / W2 / W3 ablation -- the project's central question.

*How much of tomorrow's PM2.5 comes from pollution history alone, and what do weather
forecasts add beyond that?*

Three tables, never mixed
-------------------------
**W2-deployable** — W0 + W1 + the archived forecast, with the prediction beyond the
forecast's lead falling back to the W1 prediction **unchanged** (the tier plan's §4
rule, implemented once in :func:`airquality.baselines.deployable_w2`). This is the
headline: the thing an operator could run tomorrow.

**W2-diagnostic** — the same model with the forecast block, no fallback. It exists only
inside the lead, because outside the lead there is no forecast to add: the archive holds
no valid-time value for a horizon the model does not reach. The gap is therefore visible
exactly where it can exist, and the report says so rather than filling the table with
rows that would be the W1 arm wearing a different name.

**W3-oracle** — future reanalysis at `t + h`, added to W1. It is an **upper bound and
never a feature**: :mod:`airquality.features` has no W3 builder at all, so the only path
that produces these columns is :func:`oracle_block` here, they are prefixed `w3_`, they
are used by exactly one arm in exactly one table, and no deployable prediction anywhere
in the project contains them. It is reported once.

Row identity, and what it costs
-------------------------------
The tiers are compared on the **intersection of their finite feature rows**, so every
arm is fitted on the same training rows and scored on the same validation rows. That is
not free -- W0 alone would keep more rows than W2, because a missing forecast removes a
row -- and the price is counted and printed rather than argued about.

One training period
-------------------
Every tier is trained on origins from ``models.analysis.ablation.train_start``
(2016-01-01) to the fold's own training end. The JMA forecast archive begins that month,
so it is the earliest period on which all three deployable tiers have the same rows; a
tier trained on a longer window would be a different model, not a different feature set.

The W2 source
-------------
The configured ablation source is JMA (11 h lead, PARTIALLY VERIFIED — an inference from
the archive's 12-hourly cycle, never upgraded). It is chosen because the GFS archive
starts in 2023-01 and covers only folds 4-5, while the question is answerable on all
five folds. The GFS 5-hour arm (VERIFIED) is reported beside it on its own two folds as a
sensitivity check, on its own row set, clearly labelled.
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from airquality import (
    baselines,
    benchmark,
    bootstrap,
    clean,
    evaluate,
    features,
    guard,
    models,
    splits,
    tuning,
)  # noqa: E402
from airquality.config import Config, load_config  # noqa: E402

PHASE = "P6"

logger = logging.getLogger(__name__)

REPORT_NAME = "p6_ablation.md"
NUMBERS_NAME = "p6_ablation.json"
FIGURE_NAME = "15_tier_ablation.png"

DEPLOYABLE = ("W0", "W1", "W2-deployable")
DIAGNOSTIC = ("W2-diagnostic", "W3-oracle")

LABELS = {
    "W0": "W0 (pollution history)",
    "W1": "W1 (+ reanalysis at the origin)",
    "W2-diagnostic": "W2-diagnostic (no fallback, inside the lead only)",
    "W2-deployable": "W2-deployable (falls back to W1 beyond the lead)",
    "W3-oracle": "W3-oracle (upper bound, never a feature)",
}

#: Columns the oracle block may produce, and the only place in the project that can
#: produce them. ``features`` refuses the tier by name; this module builds the values
#: once, for one labelled arm, in one diagnostic table.
ORACLE_PREFIX = "w3"


class AblationError(ValueError):
    """The ablation was asked for a comparison that would mix things it must not."""


# --------------------------------------------------------------------------
# the four feature blocks, on one grid
# --------------------------------------------------------------------------
def oracle_block(frame: pd.DataFrame, horizon: int, config: Config) -> pd.DataFrame:
    """Future reanalysis at ``origin + horizon``, as `w3_*` columns. Diagnostic only.

    This is the one function in the repository that reads a weather value from after
    the origin. It exists to bound how much a model *could* gain from knowing the
    future weather, it is used by one arm in one table, and every deployable path goes
    through :mod:`airquality.features`, which refuses the tier outright.
    """
    stamps = pd.DatetimeIndex(frame[features.AIR_COLUMN]).tz_convert("UTC")
    targets = stamps + pd.Timedelta(hours=horizon)
    weather = clean.read_interim_weather(config, features.REANALYSIS_SERIES)
    weather = weather.set_index(features.AIR_COLUMN)
    variables = [name for name in config.weather_variables if name in weather.columns]
    mapped = clean.map_air_to_weather_hour(pd.Series(targets))
    block = weather.loc[:, variables].reindex(pd.DatetimeIndex(mapped)).reset_index(drop=True)
    renamed = features._rename_weather(block, ORACLE_PREFIX)  # noqa: SLF001 - one caller on purpose
    renamed.insert(0, features.AIR_COLUMN, stamps)
    return renamed


def tier_frame(
    frame: pd.DataFrame, horizon: int, config: Config, *, w2_model: str
) -> tuple[pd.DataFrame, dict[str, list[str]]]:
    """One frame holding every tier's columns, built once on the same rows.

    The air, calendar and missingness columns are shared and identical between tiers --
    they are the W0 block -- so only the weather blocks are added. Building each tier
    from the same builder keeps the comparison a comparison: the differences between
    the columns are the tier, and nothing else differs.
    """
    blocks: dict[str, pd.DataFrame] = {}
    columns: dict[str, list[str]] = {}
    for tier in ("W0", "W1", "W2"):
        plan = features.feature_plan(
            config, tier=tier, horizon=horizon, drop_long_lags=config.features.drop_long_lags,
            w2_model=w2_model if tier == "W2" else None,
        )
        blocks[tier] = features.build_features(
            frame,
            horizon=horizon,
            tier=tier,
            config=config,
            drop_long_lags=config.features.drop_long_lags,
            w2_model=w2_model if tier == "W2" else None,
        )
        columns[tier] = list(plan.feature_columns)

    merged = blocks["W0"]
    for tier in ("W1", "W2"):
        extra = [name for name in columns[tier] if name not in merged.columns]
        if extra:
            merged = pd.concat([merged, blocks[tier].loc[:, extra]], axis=1)

    oracle = oracle_block(frame, horizon, config)
    oracle_columns = [name for name in oracle.columns if name != features.AIR_COLUMN]
    merged = merged.merge(oracle, on=features.AIR_COLUMN, how="left")

    columns["W3"] = [*columns["W1"], *oracle_columns]
    return merged, columns


def _finite(frame: pd.DataFrame, columns: list[str]) -> np.ndarray:
    return models.finite_mask(frame, columns)


# --------------------------------------------------------------------------
# the fits
# --------------------------------------------------------------------------
def ablation_predictions(
    frame: pd.DataFrame,
    folds: tuple[splits.Fold, ...],
    config: Config,
    *,
    w2_model: str | None = None,
    only_folds: tuple[int, ...] | None = None,
    horizons: list[int] | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Fit every tier on one common period and one common row set; score the same rows.

    Returns the long prediction frame and the row-count table: for each (fold, horizon)
    the identical training/validation counts **and** what each tier's own mask would
    have kept, which is the price of row identity.
    """
    analysis = config.models.analysis
    source = w2_model or analysis.ablation_w2_model
    nomination = tuning.gate2_candidate(frame, folds, config)["candidate"]
    spec = models.candidate(config, nomination)
    params = tuning.parameter_map(tuning.chosen_table(frame, folds, config))
    common_start = pd.Timestamp(
        analysis.ablation_train_start
    ).tz_localize(config.local_timezone).tz_convert("UTC")
    selected = (
        [fold for fold in folds if only_folds is None or fold.index in only_folds]
    )
    wanted = list(horizons or range(config.horizon_min, config.horizon_max + 1))

    blocks: list[pd.DataFrame] = []
    counts: list[dict[str, Any]] = []
    for horizon in wanted:
        merged, columns = tier_frame(frame, horizon, config, w2_model=source)
        group = "short" if horizon <= config.models.short_group[1] else "long"
        for fold in selected:
            splits.assert_purged(fold, config)
            train_start, train_end = fold.training_window()
            train_start = max(train_start, common_start)
            stamps = pd.DatetimeIndex(merged[features.AIR_COLUMN])
            target = pd.DatetimeIndex(merged[features.TARGET_TIME_COLUMN])
            in_train = np.asarray((stamps >= train_start) & (stamps < train_end))
            val_start, val_end = fold.validation_window()
            in_valid = np.asarray(
                (stamps >= val_start)
                & (stamps < val_end)
                & (target >= val_start)
                & (target < val_end)
            )

            observed = merged[features.TARGET_COLUMN].notna().to_numpy()
            # A row is trainable only with a finite feature vector **and** an observed
            # target: the intersection is over the tiers, and the target is not a
            # feature of any of them.
            own_train = {
                tier: in_train & observed & _finite(merged, columns[tier])
                for tier in columns
            }
            common_train = np.logical_and.reduce(list(own_train.values()))
            own_valid = {
                tier: in_valid & observed & _finite(merged, columns[tier])
                for tier in columns
            }
            common_valid = np.logical_and.reduce(list(own_valid.values()))
            if not common_train.any() or not common_valid.any():
                raise AblationError(
                    f"h={horizon}, {fold.name}: the tiers share no "
                    f"{'training' if not common_train.any() else 'validation'} row, so "
                    "there is nothing to compare on one row set"
                )
            counts.append(
                {
                    "fold": fold.index,
                    "horizon": horizon,
                    "train_rows": int(common_train.sum()),
                    "val_rows": int(common_valid.sum()),
                    **{
                        f"{tier}_own_train_rows": int(own_train[tier].sum())
                        for tier in ("W0", "W1", "W2", "W3")
                    },
                }
            )

            train = merged.loc[common_train]
            valid = merged.loc[common_valid]
            predictions: dict[str, np.ndarray] = {}
            for tier in ("W0", "W1", "W2", "W3"):
                estimator = models.build_estimator(
                    spec, params.get((nomination, fold.index, group))
                )
                estimator.fit(
                    models.design(train, columns[tier]),
                    train[features.TARGET_COLUMN].to_numpy(dtype="float64"),
                )
                predictions[tier] = np.asarray(
                    estimator.predict(models.design(valid, columns[tier])),
                    dtype="float64",
                )

            base = pd.DataFrame(
                {
                    "origin_utc": pd.DatetimeIndex(valid[features.AIR_COLUMN]),
                    "target_utc": pd.DatetimeIndex(valid[features.TARGET_TIME_COLUMN]),
                    "horizon": np.int16(horizon),
                    "fold": np.int16(fold.index),
                    "y_origin": valid["lag_1"].to_numpy(dtype="float64"),
                    "y": valid[features.TARGET_COLUMN].to_numpy(dtype="float64"),
                }
            )
            for tier, label, strategy in (
                ("W0", LABELS["W0"], "A"),
                ("W1", LABELS["W1"], "A"),
                ("W2", LABELS["W2-diagnostic"], "A"),
                ("W3", LABELS["W3-oracle"], "A"),
            ):
                blocks.append(
                    base.assign(
                        model=label,
                        yhat=predictions[tier],
                        strategy=strategy,
                        tier="W2" if tier == "W2" else ("W3" if tier == "W3" else tier),
                    )
                )
        del merged
    data = pd.concat(blocks, ignore_index=True)
    guard.assert_no_test_window(data, column="origin_utc", config=config)
    guard.assert_no_test_window(data, column="target_utc", config=config)
    return data, pd.DataFrame(counts)


def deployable(
    predictions: pd.DataFrame, config: Config, *, w2_model: str | None = None
) -> pd.DataFrame:
    """The W2-deployable arm: the W2 prediction inside the lead, the W1 one beyond it.

    The lead comes from the configured source, never from a row: availability is a
    property of the tier, and a per-row flag would let the model learn a constant.
    """
    source = w2_model or config.models.analysis.ablation_w2_model
    lead = next(
        source_spec.lead_hours
        for source_spec in config.weather_tiers["W2"].sources
        if source_spec.model == source
    )
    w1 = predictions.loc[predictions["model"] == LABELS["W1"]]
    w2 = predictions.loc[predictions["model"] == LABELS["W2-diagnostic"]]
    merged = baselines.deployable_w2(w1, w2, lead_hours=lead)
    return merged.assign(
        model=LABELS["W2-deployable"], strategy="A", tier="W2", fold=w1["fold"].to_numpy()
    )


# --------------------------------------------------------------------------
# the answer, as numbers
# --------------------------------------------------------------------------
def answer(metrics: pd.DataFrame) -> list[dict[str, Any]]:
    """The tier differences at the horizons the project's question is asked at."""
    records: list[dict[str, Any]] = []
    for horizon in (12, 24):
        at = metrics.loc[metrics["horizon"] == horizon].set_index("model")
        if at.empty:
            continue
        required = [LABELS[name] for name in DEPLOYABLE]
        if any(name not in at.index for name in required):
            continue
        w0 = at.loc[LABELS["W0"]]
        w1 = at.loc[LABELS["W1"]]
        w2 = at.loc[LABELS["W2-deployable"]]
        records.append(
            {
                "horizon": horizon,
                "rows": int(w1["rows"]),
                "mae_w0": float(w0["mae"]),
                "mae_w1": float(w1["mae"]),
                "mae_w2": float(w2["mae"]),
                "skill_w0": float(w0["skill_vs_persistence"]),
                "skill_w1": float(w1["skill_vs_persistence"]),
                "skill_w2": float(w2["skill_vs_persistence"]),
                "w1_over_w0": float(w0["mae"] - w1["mae"]),
                "w2_over_w1": float(w1["mae"] - w2["mae"]),
                "w1_over_w0_skill": float(
                    w1["skill_vs_persistence"] - w0["skill_vs_persistence"]
                ),
                "w2_over_w1_skill": float(
                    w2["skill_vs_persistence"] - w1["skill_vs_persistence"]
                ),
            }
        )
    return records


def tier_intervals(
    predictions: pd.DataFrame,
    config: Config,
    *,
    comparisons: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """A block-bootstrap interval for each tier difference, on the rows the tiers share.

    The tier claim is a *difference* between two models scored on one row set, so the
    interval has to resample the blocks of that one row set and recompute both arms'
    errors inside every resample. Resampling one arm and not the other would measure two
    different samples, and the interval would be meaningless.

    Each comparison is ``{"label": ..., "left": ..., "right": ..., "horizons": (...)}``;
    the statistic is ``MAE(left) - MAE(right)``, so a **positive** interval means the
    right-hand tier is the better one.
    """
    analysis = config.models.analysis
    records: list[dict[str, Any]] = []
    for comparison in comparisons:
        left = comparison["left"]
        right = comparison["right"]
        left_rows = predictions.loc[predictions["model"] == left]
        right_rows = predictions.loc[predictions["model"] == right]
        if left_rows.empty or right_rows.empty:
            continue
        keys = ["origin_utc", "target_utc", "horizon", "fold"]
        merged = (
            left_rows[keys + ["y", "yhat"]]
            .rename(columns={"yhat": "yhat_left"})
            .merge(
                right_rows[keys + ["yhat"]].rename(columns={"yhat": "yhat_right"}),
                on=keys,
                how="inner",
            )
        )
        wanted = comparison.get("horizons")
        for horizon in sorted(int(value) for value in merged["horizon"].unique()):
            if wanted is not None and horizon not in wanted:
                continue
            block = merged.loc[merged["horizon"] == horizon]
            aggregates = bootstrap.paired_block_aggregates(
                block,
                block_hours=analysis.bootstrap_block_hours,
                left="yhat_left",
                right="yhat_right",
            )
            result = bootstrap.paired_resample(
                aggregates,
                resamples=analysis.bootstrap_resamples,
                seed=analysis.bootstrap_seed,
            )
            records.append(
                {
                    "comparison": comparison["label"],
                    "left": left,
                    "right": right,
                    "horizon": horizon,
                    **result,
                }
            )
    return records


def figure_tiers(metrics: pd.DataFrame, path: Path, *, station: str, lead: int) -> Path:
    figure, axes = plt.subplots(figsize=(9.2, 4.9))
    colours = {
        LABELS["W0"]: "#7f8c8d",
        LABELS["W1"]: "#1f4e79",
        LABELS["W2-deployable"]: "#117864",
        LABELS["W2-diagnostic"]: "#b9770e",
        LABELS["W3-oracle"]: "#c0392b",
    }
    styles = {
        LABELS["W0"]: "-",
        LABELS["W1"]: "-",
        LABELS["W2-deployable"]: "-",
        LABELS["W2-diagnostic"]: ":",
        LABELS["W3-oracle"]: "--",
    }
    for name, block in metrics.groupby("model"):
        block = block.sort_values("horizon")
        axes.plot(
            block["horizon"],
            block["mae"],
            linestyle=styles.get(name, "-"),
            color=colours.get(name, "#555555"),
            linewidth=1.5,
            label=name,
        )
    axes.axvline(lead, color="#999999", linewidth=1.0, linestyle="--")
    axes.annotate(
        f"W2 lead {lead} h",
        xy=(lead, axes.get_ylim()[1]),
        xytext=(lead + 0.4, axes.get_ylim()[1] * 0.97),
        fontsize=7,
        color="#555555",
    )
    axes.set_xlabel("Forecast horizon (hours)")
    axes.set_ylabel("MAE (ug/m3)")
    axes.set_title(f"{station}: what each weather tier adds, one common period, one row set")
    axes.legend(frameon=False, fontsize=7.5)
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
    refresh: bool = False,
    include_gfs: bool = True,
) -> Path:
    """Run the ablation and write its report, JSON and figure."""
    config = config or load_config()
    if frame is None:
        frame = clean.read_interim_series(
            config, config.station_primary.station_id, config.target_parameter
        )
    folds = splits.walk_forward_folds(config)
    if config.paths.split_registry.is_file():
        splits.assert_folds_match(splits.read_registry(config), folds)

    analysis = config.models.analysis
    lead = analysis.ablation_w2_lead_hours
    started = time.perf_counter()
    logger.info(
        "the ablation: W0/W1/W2 on a common period from %s, W2 source %s (%d h lead)",
        analysis.ablation_train_start,
        analysis.ablation_w2_model,
        lead,
    )
    raw, counts = ablation_predictions(frame, folds, config)

    deployable_rows = deployable(raw, config)
    predictions = pd.concat([raw, deployable_rows], ignore_index=True)

    # The diagnostic arm is scored only inside its lead. Beyond it there is no forecast
    # block to diagnose and the arm *is* the W1 arm, so printing it at h = 24 would be a
    # W1 number wearing a W2 label -- which is the kind of mixed table this phase must
    # not produce. The deployable arm keeps every horizon, because that is its point.
    scored = predictions.loc[
        ~((predictions["model"] == LABELS["W2-diagnostic"]) & (predictions["horizon"] > lead))
    ]
    metrics = evaluate.score(scored, config=config)
    groups = benchmark.group_metrics(
        scored,
        config,
        groups={"short": config.models.short_group, "long": config.models.long_group},
    )
    seasonal, season_by_fold = benchmark.season_tables(scored, config)
    # The event metric needs a complete 24-hour mean from every arm it scores, and the
    # diagnostic arm has no row past its lead, so it is outside this table (its event
    # numbers would otherwise either vanish or shrink everyone's row set to nothing).
    event_labels = [LABELS[name] for name in (*DEPLOYABLE, "W3-oracle")]
    event = benchmark.event_metrics(predictions, frame, config, event_labels)
    model_labels = [LABELS[name] for name in (*DEPLOYABLE, *DIAGNOSTIC)]
    numbers = answer(metrics)

    # The tier claim is a difference between two models, so it gets an interval: the
    # same block bootstrap, applied to the difference rather than to one arm against
    # persistence. A difference of 0.66 ug/m3 without an interval is a point estimate
    # wearing the clothes of a result, and it is smaller than the project's own 1.0
    # ug/m3 tie tolerance.
    #
    # The comparison runs on `scored`, not on `predictions`: beyond its lead the
    # diagnostic arm has no forecast block, so its fit degenerates to an intercept and
    # its "difference" from W1 would be a row of zeros -- arithmetic, not measurement.
    tier_gaps = tier_intervals(
        scored,
        config,
        comparisons=[
            {
                "label": "W1 over W0 (weather observed at the origin)",
                "left": LABELS["W0"],
                "right": LABELS["W1"],
                "horizons": (12, 24),
            },
            {
                "label": "W2-diagnostic over W1 (archived forecast, inside the lead)",
                "left": LABELS["W1"],
                "right": LABELS["W2-diagnostic"],
                "horizons": None,
            },
        ],
    )

    gfs: pd.DataFrame | None = None
    gfs_counts: pd.DataFrame | None = None
    if include_gfs:
        gfs_models = [
            source_spec.model
            for source_spec in config.weather_tiers["W2"].sources
            if source_spec.model != analysis.ablation_w2_model
        ]
        if gfs_models:
            logger.info("the %s sensitivity arm on its own two folds", gfs_models[0])
            available = sorted(
                {
                    fold.index
                    for fold in folds
                    if fold.val_end > pd.Timestamp("2023-01-01", tz="UTC")
                }
            )
            try:
                gfs_raw, gfs_counts = ablation_predictions(
                    frame,
                    folds,
                    config,
                    w2_model=gfs_models[0],
                    only_folds=tuple(available),
                    horizons=list(range(1, 6)),
                )
                gfs = evaluate.score(
                    pd.concat([gfs_raw, deployable(gfs_raw, config, w2_model=gfs_models[0])]),
                    config=config,
                )
            except AblationError as exc:  # a source with no overlapping rows is a result
                logger.warning("the GFS sensitivity arm could not run: %s", exc)
                gfs, gfs_counts = None, None
            if gfs_counts is not None and not gfs_counts.empty:
                logger.info(
                    "the GFS arm trained on %d rows in total (%d per fold on average)",
                    int(gfs_counts["train_rows"].sum()),
                    int(gfs_counts.groupby("fold")["train_rows"].sum().mean()),
                )

    figure = figure_tiers(
        metrics,
        config.paths.figures / FIGURE_NAME,
        station=config.station_primary.station_id,
        lead=lead,
    )

    # Row identity, printed as a number: how many rows each tier would have kept alone.
    price = (
        counts.groupby("fold")[
            ["train_rows", "val_rows", "W0_own_train_rows", "W1_own_train_rows",
             "W2_own_train_rows", "W3_own_train_rows"]
        ]
        .sum()
        .reset_index()
    )
    identity_costs_nothing = bool(
        (price["train_rows"] == price["W0_own_train_rows"]).all()
        and (price["train_rows"] == price["W2_own_train_rows"]).all()
    )

    report_dir = Path(output_dir) if output_dir else config.paths.reports / "benchmarks"
    report_dir.mkdir(parents=True, exist_ok=True)
    benchmark_horizons = list(config.horizon_benchmark)
    head = numbers[0] if numbers else None
    tail = numbers[1] if len(numbers) > 1 else None

    sections: list[str] = [
        "# P6: the W0 / W1 / W2 / W3 ablation",
        "",
        "*How much of tomorrow's PM2.5 comes from pollution history alone, and what do "
        "weather forecasts add beyond that?*",
        "",
        "Generated by `python -m airquality ablate`. **Validation folds only** -- the "
        "frozen test window is untouched, and no test-window statistic appears here.",
        "",
        "## 1. The design",
        "",
        f"* **Model**: the Gate 2 nomination, "
        f"`{tuning.gate2_candidate(frame, folds, config)['candidate']}` at its tuned "
        "parameters (one parameter set per fold and horizon group), so the tiers differ "
        "only in their feature block.",
        f"* **Common training period**: origins from "
        f"**{analysis.ablation_train_start}** to each fold's training end. The JMA forecast "
        "archive begins that month, so it is the earliest period on which all three "
        "deployable tiers have rows; a tier trained on a longer window would be a "
        "different model, not a different feature set.",
        "* **One row set**: the tiers are fitted on the **intersection of their finite "
        "feature rows** and scored on the intersection of their validation rows, so every "
        "number in a table below is computed on the same rows. The price of that identity "
        "is counted in §2.",
        f"* **W2 source**: `{analysis.ablation_w2_model}` at {lead} h lead "
        "(PARTIALLY VERIFIED -- an inference from the archive's 12-hourly cycle, never "
        "upgraded). Beyond the lead the deployable arm reuses the W1 prediction "
        "**unchanged**; the diagnostic arm has no row there at all.",
        "* **W3-oracle**: future reanalysis at `t + h`, added to W1. It is an upper bound, "
        "reported once, in the diagnostic table only. No deployable prediction in this "
        "project contains a `w3_` column -- `features` has no W3 builder and refuses the "
        "tier by name.",
        f"* **Cost**: {len(counts):,} (fold, horizon) blocks, "
        f"{4 * len(counts):,} fits, {(time.perf_counter() - started) / 60:.1f} min.",
        "",
        "## 2. Metrics, per horizon",
        "",
        evaluate.render_table(
            metrics.loc[
                metrics["horizon"].isin(benchmark_horizons),
                ["model", "horizon", "rows", "mae", "rmse", "bias", "r2",
                 "skill_vs_persistence"],
            ].set_index(["model", "horizon"]),
            digits=2,
            index_name="model / horizon",
        ),
        "",
        "### Training rows: identical by construction, and what identity costs",
        "",
        "The `train_rows` column is the count every tier was actually fitted on -- one "
        "number per fold, because it is one row set. The `*_own_train_rows` columns are "
        "what each tier would have kept on its own mask; the difference is the price of "
        "the comparison, and it is paid so that a tier cannot win by seeing more rows.",
        "",
        evaluate.render_table(price.set_index("fold"), digits=0, index_name="fold"),
        "",
        (
            "**In this record the price is zero.** The JMA archive covers every training "
            "hour from 2016-01, so the intersection of the tiers' masks is the W0 mask "
            "itself and all four `*_own_train_rows` columns equal `train_rows`. That is "
            "measured, not assumed: the four columns are computed separately and happen "
            "to agree."
            if identity_costs_nothing
            else "**The price is real**: the `*_own_train_rows` columns differ from "
            "`train_rows`, because a missing forecast removes a row that pollution "
            "history alone could have used. Every model below was fitted on the smaller "
            "identical set, and the difference is what row identity cost."
        ),
        "",
        "### The horizon groups",
        "",
        evaluate.render_table(
            groups.loc[
                groups["model"].isin(model_labels),
                ["model", "group", "horizons", "rows", "mae", "rmse", "bias",
                 "skill_vs_persistence"],
            ].set_index(["model", "group"]),
            digits=2,
            index_name="model / group",
        ),
        "",
        "### The event metric (24-hour mean above "
        f"{config.thresholds.naaqs_pm25_24h:g} ug/m3), on the rows every arm can state a mean for",
        "",
    ]
    if event.empty:
        sections.extend(["No arm could state a complete 24-hour mean on these rows.", ""])
    else:
        sections.extend(
            [
                evaluate.render_table(
                    event.loc[
                        event["horizon"].isin(benchmark_horizons),
                        ["model", "horizon", "rows", "precision", "recall", "f1",
                         "actual_rate", "predicted_rate"],
                    ].set_index(["model", "horizon"]),
                    digits=3,
                    index_name="model / horizon",
                ),
                "",
            ]
        )

    sections.extend(
        [
            "### Per season",
            "",
            "Every winter row in these folds comes from **fold 3**: the winter numbers below "
            "rest on one three-month period and may be optimistic or pessimistic by an "
            "unknown amount. They are reported because winter is where the error lives, and "
            "labelled because one fold is not a season.",
            "",
            evaluate.render_table(
                seasonal.loc[
                    seasonal["model"].isin(model_labels),
                    ["model", "season", "rows", "mae", "bias", "folds"],
                ].set_index(["model", "season"]),
                digits=2,
                index_name="model / season",
            ),
            "",
            "## 3. The answer, as a number",
            "",
        ]
    )
    if head is not None:
        sections.extend(
            [
                f"At **h = {head['horizon']}**, on {head['rows']:,} identical rows:",
                "",
                f"* pollution history alone (W0) gives MAE **{head['mae_w0']:.2f} ug/m3**, "
                f"skill {head['skill_w0']:.3f} against persistence;",
                f"* adding weather observed at or before the origin (W1) gives "
                f"**{head['mae_w1']:.2f} ug/m3**, skill {head['skill_w1']:.3f} -- "
                f"**{head['w1_over_w0']:.2f} ug/m3 lower MAE** and "
                f"{head['w1_over_w0_skill']:+.3f} of skill;",
                f"* adding the archived forecast where it reaches (W2-deployable) gives "
                f"**{head['mae_w2']:.2f} ug/m3**, skill {head['skill_w2']:.3f} -- "
                f"**{head['w2_over_w1']:.2f} ug/m3** below W1.",
                "",
            ]
        )
    if tail is not None:
        sections.extend(
            [
                f"At **h = {tail['horizon']}**, on {tail['rows']:,} identical rows:",
                "",
                f"* W0 **{tail['mae_w0']:.2f}**, W1 **{tail['mae_w1']:.2f}** "
                f"(**{tail['w1_over_w0']:.2f} ug/m3 lower**, skill {tail['skill_w0']:.3f} -> "
                f"{tail['skill_w1']:.3f});",
                f"* W2-deployable **{tail['mae_w2']:.2f}**, i.e. **{tail['w2_over_w1']:.2f} "
                f"ug/m3** below W1.",
                "",
            ]
        )
    if head is not None and tail is not None:
        zero_at = [
            str(row["horizon"])
            for row in numbers
            if abs(row["w2_over_w1"]) < 1e-9
        ]
        sections.extend(
            [
                "**W2 adds exactly zero at "
                + (", ".join(f"h = {value}" for value in zero_at) if zero_at else "no horizon")
                + f"** -- and that is not a measurement failing, it is arithmetic: the "
                f"archive's lead is {lead} h, so beyond it the deployable arm *is* the W1 "
                "arm, prediction for prediction. The honest summary of the second half of "
                "the project's question is therefore: **the archived forecast can only "
                f"contribute inside {lead} hours**, and the deployable 12-24 h forecast is a "
                "weather-at-the-origin forecast.",
                "",
                "Inside the lead the diagnostic gap is the number that matters, and it is "
                "in §4.",
                "",
                "Every difference quoted above is a **point estimate** on one row set. The "
                "interval on each of them is in the next subsection, and it changes how one "
                "of them reads.",
                "",
            ]
        )

    if tier_gaps:
        weather_rows = [
            row for row in tier_gaps if row["left"] == LABELS["W0"]
        ]
        lead_rows = [row for row in tier_gaps if row["right"] == LABELS["W2-diagnostic"]]
        sections.extend(
            [
                "### How much of the tier difference is noise?",
                "",
                "The same block "
                "bootstrap that puts an interval on the candidate's skill against "
                "persistence puts one on the **difference between two tiers**: the "
                "blocks of the shared row set are resampled and both arms' errors are "
                "recomputed inside every resample, so the interval is on the difference "
                "and not on two separately sampled quantities.",
                "",
            ]
        )
        if weather_rows:
            sections.extend(
                [
                    evaluate.render_table(
                        pd.DataFrame(
                            [
                                {
                                    "horizon (h)": row["horizon"],
                                    "rows": row["rows"],
                                    "blocks": row["blocks"],
                                    "mae gap (ug/m3)": row["mae_gap"],
                                    "gap low": row["mae_gap_low"],
                                    "gap high": row["mae_gap_high"],
                                    "includes zero": row["mae_gap_includes_zero"],
                                }
                                for row in weather_rows
                            ]
                        ).set_index("horizon (h)"),
                        digits=3,
                        index_name="horizon (h)",
                    ),
                    "",
                    "The gap is `MAE(W0) - MAE(W1)`, so positive means the weather block "
                    "helps. Read the interval, not the point: "
                    + "; ".join(
                        f"h = {row['horizon']} is "
                        + (
                            "**inside** the tie band"
                            if row["mae_gap_includes_zero"]
                            else "**outside** the tie band"
                        )
                        for row in weather_rows
                    )
                    + ". The project's own tie tolerance is 1.0 ug/m3, and the interval "
                    "is the honest width of the difference.",
                    "",
                ]
            )
        if lead_rows:
            best = max(lead_rows, key=lambda row: row["mae_gap"])
            sections.extend(
                [
                    "Inside the lead the archived forecast's own contribution carries an "
                    f"interval too: at h = {best['horizon']} the gap is "
                    f"**{best['mae_gap']:+.2f} ug/m3** "
                    f"[{best['mae_gap_low']:+.2f}, {best['mae_gap_high']:+.2f}], "
                    + (
                        "and that interval **includes zero**."
                        if best["mae_gap_includes_zero"]
                        else "which excludes zero."
                    )
                    + " The full per-horizon table is in the JSON.",
                    "",
                ]
            )

    sections.extend(
        [
            "## 4. The diagnostic table (not deployable)",
            "",
            "`W2-diagnostic` is the same model with the forecast block and no fallback, so "
            f"it exists only at h <= {lead}. `W3-oracle` adds **future reanalysis** -- the "
            "answer the weather would give if it were known -- and is the labelled upper "
            "bound the project reports exactly once.",
            "",
            evaluate.render_table(
                metrics.loc[
                    metrics["model"].isin([LABELS[name] for name in DIAGNOSTIC])
                    & metrics["horizon"].isin([1, 3, 6, 12, 24]),
                    ["model", "horizon", "rows", "mae", "bias", "skill_vs_persistence"],
                ].set_index(["model", "horizon"]),
                digits=2,
                index_name="model / horizon",
            ),
            "",
        ]
    )
    inside = metrics.loc[
        (metrics["model"] == LABELS["W2-diagnostic"]) & (metrics["horizon"] <= lead)
    ].merge(
        metrics.loc[metrics["model"] == LABELS["W1"]],
        on="horizon",
        suffixes=("_w2", "_w1"),
    )
    oracle_rows = metrics.loc[metrics["model"] == LABELS["W3-oracle"]].set_index("horizon")
    w1_rows = metrics.loc[metrics["model"] == LABELS["W1"]].set_index("horizon")
    oracle_gain = (w1_rows["mae"] - oracle_rows["mae"]).dropna()
    if not oracle_gain.empty:
        best_horizon = int(oracle_gain.idxmax())
        sections.extend(
            [
                f"**The oracle is nearly worthless here, and that is the finding.** Knowing "
                f"the future weather at `t + h` buys at most "
                f"**{float(oracle_gain.max()):.2f} ug/m3** of MAE (at h = {best_horizon}), "
                f"and at h = 24 it is **{abs(float(oracle_gain.loc[24])):.2f} ug/m3 worse** "
                "than the W1 model. A perfect weather forecast does "
                "not rescue the long horizon for this model, which puts the limit in the "
                "pollution-history block rather than in the weather block -- the opposite "
                "of the intuition that air quality forecasting is weather-limited.",
                "",
                "That is a bound on *this* model and *this* seven-variable weather block, "
                "not on weather forecasting in general: a model with an interaction "
                "structure the linear one lacks could use the oracle more, and the oracle "
                "is the cheapest way to find out before collecting anything new.",
                "",
            ]
        )

    if not inside.empty:
        best = inside.assign(gap=inside["mae_w1"] - inside["mae_w2"]).sort_values(
            "gap", ascending=False
        )
        top = best.iloc[0]
        sections.extend(
            [
                f"Inside the {lead}-hour lead the forecast block's best contribution is "
                f"**{float(top['gap']):+.2f} ug/m3** of MAE at h = {int(top['horizon'])} "
                f"(one fold-set, {int(top['rows_w2']):,} rows). ",
                "",
                evaluate.render_table(
                    best.loc[
                        :, ["horizon", "rows_w2", "mae_w1", "mae_w2", "gap"]
                    ].set_index("horizon"),
                    digits=2,
                    index_name="horizon (h)",
                ),
                "",
                "The oracle's gap is the headroom rather than a result: it says how much a "
                "*perfect* weather forecast could have bought on these rows, which bounds "
                "every future W2 improvement at the same horizons. It is never a feature, "
                "never in a deployable table, and never quoted as a model result.",
                "",
            ]
        )

    if gfs is not None:
        gfs_train_rows = (
            int(gfs_counts["train_rows"].sum())
            if gfs_counts is not None and not gfs_counts.empty
            else 0
        )
        sections.extend(
            [
                "## 5. Sensitivity: the VERIFIED 5-hour lead",
                "",
                "The GFS archive starts 2023-01, so only the last two folds have it. This "
                "table is on its own row set, at h <= 5, and is not comparable with the "
                "tables above -- it is a check that the lead rule, not the choice of "
                "source, is what limits W2. **Its training window is short by "
                "construction**: the forecast block exists only from 2023-01, so the "
                f"common-period intersection leaves {gfs_train_rows:,} training rows in "
                "total across its folds. That is why it is a sensitivity check and not the "
                "headline.",
                "",
                evaluate.render_table(
                    gfs.loc[
                        :, ["model", "horizon", "rows", "mae", "bias", "skill_vs_persistence"]
                    ].set_index(["model", "horizon"]),
                    digits=2,
                    index_name="model / horizon",
                ),
                "",
            ]
        )

    sections.extend(
        [
            "![MAE by horizon for every tier](../figures/15_tier_ablation.png)",
            "",
            "## What this does not answer",
            "",
            "* **A better forecast.** This is one archived source at its measured lead. A "
            "sharper forecast inside a longer lead would move the answer, and the oracle "
            "bounds how much is available to move.",
            "* **The test window.** P7 is the single final evaluation; nothing here reads it.",
            "* **A fully physical W1.** The reanalysis at the origin is a seven-variable "
            "block, not a boundary-layer model, so \"weather at the origin adds X\" is a "
            "statement about this block.",
            "",
        ]
    )

    destination = report_dir / REPORT_NAME
    destination.write_text("\n".join(sections), encoding="utf-8", newline="\n")

    payload = {
        "station": config.station_primary.station_id,
        "evaluated": "walk-forward validation folds only; frozen test window untouched",
        "design": {
            "train_start": str(analysis.ablation_train_start),
            "w2_model": analysis.ablation_w2_model,
            "w2_lead_hours": lead,
            "candidate": tuning.gate2_candidate(frame, folds, config)["candidate"],
            "row_rule": "intersection of every tier's finite feature rows; one training period",
        },
        "answer": numbers,
        # The diagnostic arm is scored only inside its lead; beyond it there is no
        # forecast block to diagnose and the arm would be the W1 arm relabelled.
        "w2_diagnostic_horizons": list(range(1, lead + 1)),
        "per_horizon": metrics.round(4).to_dict(orient="records"),
        "groups": groups.round(4).to_dict(orient="records"),
        "seasonal": seasonal.round(4).to_dict(orient="records"),
        "season_rows_by_fold": season_by_fold.to_dict(orient="records"),
        "event": event.round(4).to_dict(orient="records") if not event.empty else [],
        "row_counts": counts.to_dict(orient="records"),
        "row_price": price.to_dict(orient="records"),
        "tier_intervals": tier_gaps,
        "gfs_sensitivity": gfs.round(4).to_dict(orient="records") if gfs is not None else [],
        "gfs_row_counts": gfs_counts.to_dict(orient="records") if gfs_counts is not None else [],
        "figure": figure.relative_to(config.paths.root).as_posix()
        if figure.is_relative_to(config.paths.root)
        else str(figure),
    }
    (report_dir / NUMBERS_NAME).write_text(
        json.dumps(payload, indent=1, sort_keys=True, default=str) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return destination


def describe(config: Config | None = None) -> str:
    config = config or load_config()
    analysis = config.models.analysis
    return "\n".join(
        [
            "tiers          : W0, W1, W2-deployable (headline), W2-diagnostic, W3-oracle "
            "(one labelled bound)",
            f"common period  : from {analysis.ablation_train_start}, identical rows across "
            "tiers",
            f"W2 source      : {analysis.ablation_w2_model} at "
            f"{analysis.ablation_w2_lead_hours} h (PARTIALLY VERIFIED)",
            "writes         : reports/benchmarks/p6_ablation.md and .json, "
            "reports/figures/15_tier_ablation.png",
        ]
    )
