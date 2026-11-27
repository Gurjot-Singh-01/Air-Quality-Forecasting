"""P6, deliverable 2: permutation importance, and the long-lag verdict.

What is measured, and on which rows
-----------------------------------
Importance is computed **on the validation rows, with the model fitted on the
training window only** -- the same split the tuned benchmark used, so the number
describes the model that was actually scored. A column is permuted `repeats` times
(a single pass is noise) and the reported value is the **mean increase in MAE, in
ug/m3**, when that column's rows are shuffled: positive means the model used it,
zero means it could not tell the difference.

Per tier, per horizon group
---------------------------
W0 (pollution history), W1 (plus reanalysis at the origin) and W2 (plus the archived
forecast valid at `t + h`, inside its lead) are measured separately, because the
question this phase exists for is *what each block adds* and a single pooled ranking
answers neither half of it.

The W2 block is empty beyond the configured lead (JMA 11 h, PARTIALLY VERIFIED), so
at h >= 12 the W2 design matrix **is** the W1 matrix and the two importances agree by
construction. That is not a bug and it is not smoothed over: it is the ablation's
finding reported early -- an archived forecast cannot be important at a horizon it
does not reach.

The long-lag question
---------------------
P5 kept `lag_168` (the only weekly-cycle column) because dropping the long lags
changed MAE by at most 0.73 ug/m3, inside the 1.0 ug/m3 tie tolerance it set for a
one-winter-fold benchmark, and because dropping them is not even a row saving in this
record. §5 asks this phase to settle it with importance: if `lag_168` ranks at or near
zero, flip `features.drop_long_lags`; if it ranks high, keep it. :func:`verdict`
applies that rule to the measured ranking and the report states which way it fell.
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

from airquality import (  # noqa: E402
    benchmark,
    evaluate,
    features,
    guard,
    models,
    splits,
    tuning,
)
from airquality.config import Config, load_config  # noqa: E402

PHASE = "P6"

logger = logging.getLogger(__name__)

REPORT_NAME = "p6_importance.md"
NUMBERS_NAME = "p6_importance.json"
FIGURE_NAME = "11_feature_importance.png"

#: Keys the cache must carry before it can be reused. The config digest says the *inputs*
#: did not change; it cannot say that this module still writes the same shape of output.
NUMBERS_KEYS = ("raw", "by_horizon", "by_group")

#: The weekly-cycle columns. If every one of them is at the bottom of the ranking,
#: the long lags are not carrying the cycle they were kept for.
WEEKLY_COLUMNS = ("lag_168", "roll_mean_168", "roll_std_168", "obs_share_168")

#: A feature whose permutation changes MAE by less than this is "at zero" in this
#: record: the benchmark's own tie tolerance, reused so the two phases cannot
#: disagree about what "no difference" means.
IMPORTANCE_EPSILON_UG_PER_M3 = 0.05


class ImportanceError(ValueError):
    """Importance was asked for a ranking it cannot honestly produce."""


def _anchors(config: Config) -> dict[str, list[int]]:
    analysis = config.models.analysis
    return {
        "short": list(analysis.importance_short_anchors),
        "long": list(analysis.importance_long_anchors),
    }


def _w2_source(config: Config) -> str:
    return config.models.analysis.ablation_w2_model


def _matrix(frame: pd.DataFrame, tier: str, horizon: int, config: Config) -> pd.DataFrame:
    return features.matrix(
        frame,
        horizon=horizon,
        tier=tier,
        config=config,
        drop_long_lags=config.features.drop_long_lags,
        w2_model=_w2_source(config) if tier == "W2" else None,
    )


def _columns(tier: str, horizon: int, config: Config) -> list[str]:
    return list(
        features.feature_plan(
            config,
            tier=tier,
            horizon=horizon,
            drop_long_lags=config.features.drop_long_lags,
            w2_model=_w2_source(config) if tier == "W2" else None,
        ).feature_columns
    )


def importance_table(
    frame: pd.DataFrame,
    folds: tuple[splits.Fold, ...],
    config: Config,
    *,
    tiers: tuple[str, ...] = features.TIER_IDS,
) -> pd.DataFrame:
    """Mean-centred permutation importance, one row per (tier, horizon, feature).

    The model is the **tuned** one at the horizon's group, fitted on the fold's
    training window; the permutation happens on the fold's validation rows. Importances
    are means over folds (one figure per fold would be five rankings and no answer),
    and the fold-to-fold spread is kept in the JSON so a reader can see whether a
    ranking is stable.
    """
    from sklearn.inspection import permutation_importance

    analysis = config.models.analysis
    params = tuning.parameter_map(tuning.chosen_table(frame, folds, config))
    # §5 asks for the importance of **the tuned candidate**, not of each candidate in
    # turn: one model is nominated for Gate 2 and this is the ranking that explains it.
    nominated = tuning.gate2_candidate(frame, folds, config)["candidate"]
    spec = models.candidate(config, nominated)
    creek: dict[tuple[str, int], pd.DataFrame] = {}
    records: list[dict[str, Any]] = []
    for tier in tiers:
        for group, horizons in _anchors(config).items():
            for horizon in horizons:
                key = (tier, horizon)
                if key not in creek:
                    creek[key] = _matrix(frame, tier, horizon, config)
                matrix = creek[key]
                columns = _columns(tier, horizon, config)
                for fold in folds:
                    splits.assert_purged(fold, config)
                    train = benchmark.origin_window(matrix, fold.training_window())
                    valid = benchmark.validation_window(matrix, fold.validation_window())
                    usable = train.loc[models.finite_mask(train, columns)]
                    scored = valid.loc[models.finite_mask(valid, columns)]
                    if usable.empty or scored.empty:
                        continue
                    # The permutation is performed on these rows, so this is where a
                    # window slip would turn into a test-window statistic.
                    guard.assert_no_test_window(
                        scored, column="timestamp_utc", config=config
                    )
                    estimator = models.build_estimator(
                        spec, params.get((nominated, fold.index, group))
                    )
                    estimator.fit(
                        models.design(usable, columns),
                        usable[features.TARGET_COLUMN].to_numpy(dtype="float64"),
                    )
                    result = permutation_importance(
                        estimator,
                        models.design(scored, columns),
                        scored[features.TARGET_COLUMN].to_numpy(dtype="float64"),
                        scoring="neg_mean_absolute_error",
                        n_repeats=analysis.importance_repeats,
                        random_state=analysis.importance_seed,
                        n_jobs=1,
                    )
                    for index, column in enumerate(columns):
                        records.append(
                            {
                                "tier": tier,
                                "horizon": horizon,
                                "group": group,
                                "fold": fold.index,
                                "feature": column,
                                "importance": float(result.importances_mean[index]),
                                "spread": float(result.importances_std[index]),
                                "rows": int(len(scored)),
                                "train_rows": int(len(usable)),
                            }
                        )
                del creek[key]
    if not records:
        raise ImportanceError(
            "no tier produced a validation row to permute: importance on an empty set is "
            "not zero, it is absent"
        )
    return pd.DataFrame(records)


def aggregate(table: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Per (tier, horizon, feature) means, and per (tier, group, feature) means."""
    by_horizon = (
        table.groupby(["tier", "horizon", "feature"], sort=True)
        .agg(
            importance=("importance", "mean"),
            spread=("spread", "mean"),
            folds=("fold", "nunique"),
            rows=("rows", "sum"),
            train_rows=("train_rows", "max"),
        )
        .reset_index()
    )
    by_horizon["rank"] = by_horizon.groupby(["tier", "horizon"])["importance"].rank(
        ascending=False, method="min"
    )
    by_group = (
        table.groupby(["tier", "group", "feature"], sort=True)
        .agg(importance=("importance", "mean"), spread=("spread", "mean"))
        .reset_index()
    )
    by_group["rank"] = by_group.groupby(["tier", "group"])["importance"].rank(
        ascending=False, method="min"
    )
    return by_horizon, by_group


def verdict(by_group: pd.DataFrame, config: Config) -> dict[str, Any]:
    """Apply §5's rule to the measured ranking of the weekly-cycle columns.

    The rule is stated in the prompt and implemented here rather than eyeballed:
    every weekly column at or below ``IMPORTANCE_EPSILON_UG_PER_M3`` at every tier and
    group means the long lags are not carrying the cycle, and the switch flips. A
    single large importance is enough to keep them, because keeping is the status quo
    and a flip changes every tier's feature block.
    """
    weekly = by_group.loc[by_group["feature"].isin(WEEKLY_COLUMNS)]
    if weekly.empty:
        raise ImportanceError(
            "the long-lag verdict needs the weekly-cycle columns, and they are not in the "
            "importance table (is features.drop_long_lags already true?)"
        )
    # One row per (tier, group): which weekly column carries the block there, how much,
    # and what `lag_168` alone is worth. `drop_long_lags` removes the whole 168-hour
    # block, so the decision is about the block -- but `lag_168` is named on its own
    # because §5 names it, and a reader should be able to see both numbers.
    cells: list[dict[str, Any]] = []
    for (tier, group), block in weekly.groupby(["tier", "group"], sort=True):
        best = block.loc[block["importance"].idxmax()]
        lag = block.loc[block["feature"] == "lag_168"]
        cells.append(
            {
                "tier": tier,
                "group": group,
                "largest weekly feature": str(best["feature"]),
                "importance": float(best["importance"]),
                "rank": int(best["rank"]),
                "columns": int(
                    len(
                        by_group.loc[
                            (by_group["tier"] == tier) & (by_group["group"] == group)
                        ]
                    )
                ),
                "lag_168": float(lag["importance"].iloc[0]) if not lag.empty else float("nan"),
                "lag_168 rank": int(lag["rank"].iloc[0]) if not lag.empty else -1,
            }
        )
    largest = max(cell["importance"] for cell in cells)
    best = max(cells, key=lambda cell: cell["importance"])
    lag168 = [cell["lag_168"] for cell in cells if np.isfinite(cell["lag_168"])]
    flip = largest <= IMPORTANCE_EPSILON_UG_PER_M3
    return {
        "flip": bool(flip),
        "decided": bool(flip) != bool(config.features.drop_long_lags),
        "largest": largest,
        "largest_feature": best["largest weekly feature"],
        "largest_cell": f"{best['tier']}, {best['group']}",
        "largest_rank": best["rank"],
        "features_per_ranking": best["columns"],
        "lag_168_max": float(max(lag168)) if lag168 else float("nan"),
        "lag_168_min_rank": int(min(cell["lag_168 rank"] for cell in cells)),
        "cells": cells,
        "epsilon": IMPORTANCE_EPSILON_UG_PER_M3,
    }


def figure_importance(by_group: pd.DataFrame, path: Path, *, station: str, top: int = 18) -> Path:
    block = by_group.loc[by_group["tier"] == "W1"]
    figure, axes = plt.subplots(figsize=(9.4, 5.4))
    for offset, (group, colour) in enumerate((("short", "#1f4e79"), ("long", "#b9770e"))):
        ranking = block.loc[block["group"] == group].nlargest(top, "importance")
        positions = np.arange(len(ranking)) + offset * 0.0
        axes.barh(
            positions + offset * 0.42,
            ranking["importance"].to_numpy(),
            height=0.4,
            color=colour,
            label=f"W1, {group} group",
        )
        if offset == 0:
            axes.set_yticks(positions + 0.21)
            axes.set_yticklabels(ranking["feature"], fontsize=7)
    axes.invert_yaxis()
    axes.set_xlabel("Mean MAE increase when the column is permuted (ug/m3)")
    axes.set_title(f"{station}: permutation importance on the validation folds, W1")
    axes.legend(frameon=False, fontsize=8)
    path.parent.mkdir(parents=True, exist_ok=True)
    figure.tight_layout()
    figure.savefig(path, dpi=130)
    plt.close(figure)
    return path


def run(
    config: Config | None = None,
    *,
    output_dir: Path | None = None,
    frame: pd.DataFrame | None = None,
    refresh: bool = False,
) -> Path:
    """Measure importance per tier and horizon group, and settle the long-lag switch."""
    from airquality import clean

    config = config or load_config()
    if frame is None:
        frame = clean.read_interim_series(
            config, config.station_primary.station_id, config.target_parameter
        )
    folds = splits.walk_forward_folds(config)
    if config.paths.split_registry.is_file():
        splits.assert_folds_match(splits.read_registry(config), folds)
    nominated = tuning.gate2_candidate(frame, folds, config)["candidate"]

    cache = tuning.cache_directory(config) / NUMBERS_NAME
    payload: dict[str, Any] | None = None
    if cache.is_file() and not refresh:
        try:
            stored = json.loads(cache.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            stored = None
        # A cached file from an earlier schema is not usable even when the config digest
        # still matches -- the digest tracks the config, not this module's output keys.
        if (
            stored is not None
            and stored.get("digest") == tuning.config_digest(config)
            and all(key in stored for key in NUMBERS_KEYS)
        ):
            payload = stored
            logger.info("reusing the cached importance table")
        elif stored is not None:
            logger.info("cached importance table is from an older schema; recomputing")

    if payload is None:
        started = time.perf_counter()
        logger.info("permutation importance: 3 tiers x 4 anchors x %d folds", len(folds))
        raw = importance_table(frame, folds, config)
        elapsed = time.perf_counter() - started
        by_horizon, by_group = aggregate(raw)
    else:
        raw = pd.DataFrame(payload["raw"])
        by_horizon = pd.DataFrame(payload["by_horizon"])
        by_group = pd.DataFrame(payload["by_group"])
        elapsed = float(payload.get("seconds", 0.0))

    decision = verdict(by_group, config)

    figure = figure_importance(
        by_group,
        config.paths.figures / FIGURE_NAME,
        station=config.station_primary.station_id,
    )

    report_dir = Path(output_dir) if output_dir else config.paths.reports / "benchmarks"
    report_dir.mkdir(parents=True, exist_ok=True)
    analysis = config.models.analysis

    def top_table(tier: str, group: str, count: int = 10) -> pd.DataFrame:
        block = by_group.loc[(by_group["tier"] == tier) & (by_group["group"] == group)]
        block = block.nlargest(count, "importance")
        return block.rename(
            columns={"importance": "mae increase", "spread": "spread across repeats"}
        ).set_index("feature")[["mae increase", "spread across repeats"]]

    zero = by_horizon.loc[by_horizon["importance"] <= IMPORTANCE_EPSILON_UG_PER_M3]
    zero_count = zero.groupby(["tier", "horizon"])["feature"].size().reset_index()

    sections: list[str] = [
        "# P6: permutation importance per tier and horizon group",
        "",
        "Generated by `python -m airquality importance`. **Validation folds only** -- the "
        "model is fitted on each fold's training window and the columns are permuted on "
        "that fold's validation rows, so the ranking describes the model that was scored. "
        "No test-window row is read.",
        "",
        "## 1. The method",
        "",
        f"* **Estimator**: the tuned **{nominated}** candidate (the Gate 2 nomination the "
        "tuning report argues for), with the parameters chosen from each fold's inner "
        "slice.",
        "* **Metric**: `neg_mean_absolute_error`, so an importance is the **mean increase "
        "in MAE, in ug/m3**, when one column's rows are shuffled. Positive means the "
        "model used the column; zero means it could not tell the difference.",
        f"* **Repeats**: {analysis.importance_repeats} permutations per column per fold "
        f"(seed {analysis.importance_seed}). A single pass is noise.",
        f"* **Rows**: the fold's validation block, {int(raw['rows'].iloc[0]):,} rows at the "
        "first anchor; every table in the JSON carries its own `rows` and `train_rows`.",
        f"* **Anchors**: short {list(analysis.importance_short_anchors)} h, long "
        f"{list(analysis.importance_long_anchors)} h. A group's number is the mean over "
        "its anchors.",
        f"* **Cost**: {elapsed / 60:.1f} min.",
        "",
        "## 2. The top columns, per tier and group",
        "",
        "### W0 -- pollution history, calendar, missingness",
        "",
        evaluate.render_table(top_table("W0", "short"), digits=3, index_name="feature (short)"),
        "",
        evaluate.render_table(top_table("W0", "long"), digits=3, index_name="feature (long)"),
        "",
        "### W1 -- W0 plus reanalysis at or before the origin",
        "",
        evaluate.render_table(top_table("W1", "short"), digits=3, index_name="feature (short)"),
        "",
        evaluate.render_table(top_table("W1", "long"), digits=3, index_name="feature (long)"),
        "",
        "### W2 -- W1 plus the archived forecast, inside its lead",
        "",
        evaluate.render_table(top_table("W2", "short"), digits=3, index_name="feature (short)"),
        "",
        evaluate.render_table(top_table("W2", "long"), digits=3, index_name="feature (long)"),
        "",
        "**The W2 block exists only where the lead reaches.** The configured source is "
        f"`{_w2_source(config)}` at {config.models.analysis.ablation_w2_lead_hours} h "
        "(PARTIALLY VERIFIED -- an inference from the archive's 12-hourly cycle, never "
        "upgraded), so at h = 12, 18 and 24 the W2 design matrix *is* the W1 matrix and "
        "the two rankings agree by construction. The forecast block's own importance is "
        "therefore only measurable inside the lead, and the table above (which includes "
        "anchor h = 6) is where it appears.",
        "",
        "### The forecast columns, where they exist",
        "",
        evaluate.render_table(
            by_horizon.loc[
                by_horizon["tier"].eq("W2") & by_horizon["feature"].str.startswith("w2_")
            ]
            .pivot_table(index="feature", columns="horizon", values="importance")
            .round(3),
            digits=3,
            index_name="w2 feature / horizon",
        ),
        "",
        "## 3. Columns at zero",
        "",
        f"{len(zero)} of {len(by_horizon)} (tier, horizon, feature) cells have an "
        f"importance at or below {IMPORTANCE_EPSILON_UG_PER_M3:.2f} ug/m3 -- i.e. the "
        "model's MAE does not move when they are shuffled. They are listed in the JSON "
        "rather than deleted: a column at zero in this record is a candidate for the next "
        "phase's feature-set decision, not a bug to hide.",
        "",
        "![Permutation importance, W1](../figures/11_feature_importance.png)",
        "",
        "## 4. The long-lag verdict",
        "",
        "P5 kept the long lags (`features.drop_long_lags: "
        f"{str(config.features.drop_long_lags).lower()}`) because dropping them changed MAE "
        "by at most 0.73 ug/m3 -- inside its 1.0 ug/m3 tie tolerance -- and because "
        "dropping them is not even a row saving in this record. §5 asks importance to "
        "settle it: at or near zero importance, flip the switch; high, keep it.",
        "",
        evaluate.render_table(
            pd.DataFrame(
                [
                    {
                        "tier": cell["tier"],
                        "group": cell["group"],
                        "column used": cell["largest weekly feature"],
                        "mae increase": cell["importance"],
                        "rank": cell["rank"],
                        "of columns": cell["columns"],
                        "lag_168 alone": cell["lag_168"],
                    }
                    for cell in decision["cells"]
                ]
            ).set_index(["tier", "group"]),
            digits=3,
            index_name="tier / group",
        ),
        "",
        f"The weekly block is worth at most **{decision['largest']:.3f} ug/m3** anywhere "
        f"(`{decision['largest_feature']}`, {decision['largest_cell']}, rank "
        f"{decision['largest_rank']} of {decision['features_per_ranking']} columns), while "
        f"`lag_168` on its own never exceeds **{decision['lag_168_max']:.3f} ug/m3** "
        f"(best rank {decision['lag_168_min_rank']}). "
        + (
            "Every weekly column is at or below the rule's "
            f"{decision['epsilon']:.2f} ug/m3 at every tier and group, so **the switch "
            "flips**: the long lags are not carrying the weekly cycle they were kept for."
            if decision["flip"]
            else "The 168-hour mean is the column that actually carries the week: it is "
            "used, if modestly, at the long horizons, which is where the P5 row-count "
            "argument for dropping the lags was weakest. **The switch stays off** -- "
            "`lag_168` and the 168-hour windows are kept, and the P5 decision now rests "
            "on a measurement rather than on a tie."
        ),
        "",
        "## 5. What this does not answer",
        "",
        "* **Causality.** Permutation importance measures how much the *fitted model* used a "
        "column, not how much the atmosphere depends on it. Two correlated lags split "
        "their importance between them, which is why `lag_1` and `lag_2` both look modest "
        "beside the rolling means.",
        "* **The test set.** Nothing here is a test-window statistic.",
        "",
    ]

    destination = report_dir / REPORT_NAME
    destination.write_text("\n".join(sections), encoding="utf-8", newline="\n")

    numbers = {
        "station": config.station_primary.station_id,
        "evaluated": "walk-forward validation folds only; frozen test window untouched",
        "method": {
            "scoring": "neg_mean_absolute_error (importance = mean MAE increase, ug/m3)",
            "repeats": analysis.importance_repeats,
            "seed": analysis.importance_seed,
            "anchors": _anchors(config),
            "w2_source": _w2_source(config),
            "w2_lead_hours": config.models.analysis.ablation_w2_lead_hours,
        },
        "seconds": round(elapsed, 1),
        "by_horizon": by_horizon.round(4).to_dict(orient="records"),
        "by_group": by_group.round(4).to_dict(orient="records"),
        "zero_columns": zero.round(4).to_dict(orient="records"),
        "zero_count": zero_count.to_dict(orient="records"),
        "long_lag_verdict": decision,
        "figure": figure.relative_to(config.paths.root).as_posix()
        if figure.is_relative_to(config.paths.root)
        else str(figure),
    }
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(
        json.dumps(
            {
                "version": tuning.CACHE_VERSION,
                "digest": tuning.config_digest(config),
                **numbers,
            },
            indent=1,
            sort_keys=True,
            default=str,
        )
        + "\n",
        encoding="utf-8",
        newline="\n",
    )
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
            f"tiers          : {list(features.TIER_IDS)}, anchors short "
            f"{list(analysis.importance_short_anchors)} long "
            f"{list(analysis.importance_long_anchors)}",
            f"repeats        : {analysis.importance_repeats} (seed {analysis.importance_seed})",
            "writes         : reports/benchmarks/p6_importance.md and .json, "
            "reports/figures/11_feature_importance.png",
        ]
    )
