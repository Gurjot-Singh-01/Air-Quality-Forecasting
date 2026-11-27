"""P6, deliverable 6: a block bootstrap on the skill, so the advantage has an interval.

Why blocks, and why the aggregate form
--------------------------------------
Hourly PM2.5 is autocorrelated (r(1) = 0.93, r(24) = 0.67), so resampling individual
hours would break the run structure that produces the errors and report a "significant"
skill against a null the data never had. Rows are therefore resampled in **blocks of
consecutive origins** (24 h by default, 168 h as a sensitivity check), which preserves
the within-block dependence and widens the interval accordingly.

The statistic is additive -- skill is `1 - SSE / SSE_persistence` and the MAE
difference is `SAE / n - SAE_persistence / n` -- so each block contributes its own
sums and a resample is a weighted sum over blocks. That makes 1,000 resamples a
matrix operation instead of a 150-million-row copy, and it means the bootstrap sees
exactly the rows the point estimate did.

The number that matters
-----------------------
If the interval for the h = 24 advantage includes zero, the report says so in those
words. It is the most useful sentence in the phase: a model whose long-horizon
advantage cannot be separated from no advantage at all should not be sold with one.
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

from airquality import clean, evaluate, guard, splits, tuning  # noqa: E402
from airquality.config import Config, load_config  # noqa: E402

PHASE = "P6"

logger = logging.getLogger(__name__)

REPORT_NAME = "p6_bootstrap.md"
NUMBERS_NAME = "p6_bootstrap.json"
FIGURE_NAME = "14_skill_bootstrap.png"

#: The two-sided 95 % interval, as percentiles of the resampled statistic.
PERCENTILES = (2.5, 97.5)

#: The horizons the headline section quotes. 23 h is in the list because it is where
#: the candidate's margin over persistence is smallest -- the Gate 2 report points at
#: that horizon -- and a pointer to an interval that does not exist is not a citation.
HEADLINE_HORIZONS = (12, 23, 24)


class BootstrapError(ValueError):
    """The bootstrap was asked for an interval it cannot produce."""


# --------------------------------------------------------------------------
# block aggregates
# --------------------------------------------------------------------------
def block_aggregates(data: pd.DataFrame, *, block_hours: int) -> pd.DataFrame:
    """Per-block sums of the four quantities skill and the MAE difference need.

    Blocks are cut on the **origin** time, because the origin is the forecast's issue
    time and a block of origins is a period of operation. A partial final block is
    kept: dropping it would quietly discard the most recent hours.
    """
    if block_hours < 1:
        raise BootstrapError(f"block_hours must be at least 1, got {block_hours}")
    usable = data.loc[data["y"].notna() & data["yhat"].notna() & data["y_origin"].notna()]
    if usable.empty:
        raise BootstrapError("no row has an observation, a forecast and a persistence value")
    stamps = pd.DatetimeIndex(usable["origin_utc"])
    # Integer hour numbers via a timedelta division, not an int64 view: the view's unit
    # follows the column's resolution, and treating microseconds as nanoseconds would
    # put every origin in block zero -- a bootstrap of one block.
    epoch_hours = np.asarray(
        (stamps - pd.Timestamp("1970-01-01", tz="UTC")) // pd.Timedelta(hours=1),
        dtype="int64",
    )
    block = (epoch_hours - epoch_hours.min()) // block_hours
    squared = (usable["y"] - usable["yhat"]).to_numpy(dtype="float64") ** 2
    squared_persistence = (usable["y"] - usable["y_origin"]).to_numpy(dtype="float64") ** 2
    absolute = np.abs(usable["y"] - usable["yhat"]).to_numpy(dtype="float64")
    absolute_persistence = np.abs(usable["y"] - usable["y_origin"]).to_numpy(dtype="float64")
    frame = pd.DataFrame(
        {
            "block": block,
            "n": 1.0,
            "sse_model": squared,
            "sse_persistence": squared_persistence,
            "sae_model": absolute,
            "sae_persistence": absolute_persistence,
        }
    )
    return frame.groupby("block", sort=True).sum().reset_index(drop=True)


# --------------------------------------------------------------------------
# the resampling
# --------------------------------------------------------------------------
def _statistics(
    n: np.ndarray, sse: np.ndarray, sse_p: np.ndarray, sae: np.ndarray, sae_p: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """Skill and the MAE difference, vectorised over any number of leading axes."""
    with np.errstate(divide="ignore", invalid="ignore"):
        skill = 1.0 - (sse / n) / np.where(sse_p > 0, sse_p / n, np.nan)
        delta_mae = sae / n - sae_p / n
    return skill, delta_mae


def resample(
    aggregates: pd.DataFrame,
    *,
    resamples: int,
    seed: int,
) -> tuple[dict[str, float], dict[str, float]]:
    """Point estimates and percentile intervals for skill and the MAE difference.

    The point estimate uses every block once (the real data); each resample draws
    ``n_blocks`` blocks with replacement, so the interval reflects how much the
    statistic moves when a different sample of *periods* is drawn.
    """
    if resamples < 100:
        raise BootstrapError(
            f"resamples must be at least 100, got {resamples}: a percentile interval "
            "from fewer is itself noise"
        )
    n = aggregates["n"].to_numpy(dtype="float64")
    sse = aggregates["sse_model"].to_numpy(dtype="float64")
    sse_p = aggregates["sse_persistence"].to_numpy(dtype="float64")
    sae = aggregates["sae_model"].to_numpy(dtype="float64")
    sae_p = aggregates["sae_persistence"].to_numpy(dtype="float64")
    point_skill, point_delta = _statistics(
        n.sum(), sse.sum(), sse_p.sum(), sae.sum(), sae_p.sum()
    )
    rng = np.random.default_rng(seed)
    draws = rng.integers(0, len(aggregates), size=(int(resamples), len(aggregates)))
    skill, delta = _statistics(
        n[draws].sum(axis=1),
        sse[draws].sum(axis=1),
        sse_p[draws].sum(axis=1),
        sae[draws].sum(axis=1),
        sae_p[draws].sum(axis=1),
    )
    low, high = np.percentile(skill, PERCENTILES)
    delta_low, delta_high = np.percentile(delta, PERCENTILES)
    # A skill is **undefined** when the reference has no error at all: the ratio is
    # 0/0, and the project's convention is NaN rather than a number dressed up as
    # one. NaN compares False against everything, so a bare `low <= 0 <= high` would
    # read an undefined interval as "excludes zero" -- the opposite of the truth.
    # The defined flag is what the verdict and the report are allowed to reason with.
    defined = bool(np.isfinite(low) and np.isfinite(high) and np.isfinite(point_skill))
    return (
        {
            "skill": float(point_skill),
            "skill_low": float(low),
            "skill_high": float(high),
            "skill_defined": defined,
            "skill_includes_zero": bool(low <= 0.0 <= high) if defined else True,
            "delta_mae": float(point_delta),
            "delta_mae_low": float(delta_low),
            "delta_mae_high": float(delta_high),
            "delta_mae_includes_zero": bool(delta_low <= 0.0 <= delta_high),
            "rows": int(n.sum()),
            "blocks": int(len(aggregates)),
        },
        {"skill_draws": skill, "delta_draws": delta},
    )


# --------------------------------------------------------------------------
# the paired statistic: two models, one row set
# --------------------------------------------------------------------------
def paired_block_aggregates(
    data: pd.DataFrame, *, block_hours: int, left: str, right: str
) -> pd.DataFrame:
    """Per-block sums for the error difference between two models on the same rows.

    The tier question is a *difference* between two models scored on the same rows, so
    the statistic has to be a difference of per-block sums over that one row set.
    Resampling one arm's blocks and not the other's would measure two different
    samples and would make the interval meaningless.
    """
    if block_hours < 1:
        raise BootstrapError(f"block_hours must be at least 1, got {block_hours}")
    usable = data.loc[data["y"].notna() & data[left].notna() & data[right].notna()]
    if usable.empty:
        raise BootstrapError("no row has an observation and a forecast for both models")
    stamps = pd.DatetimeIndex(usable["origin_utc"])
    epoch_hours = np.asarray(
        (stamps - pd.Timestamp("1970-01-01", tz="UTC")) // pd.Timedelta(hours=1),
        dtype="int64",
    )
    block = (epoch_hours - epoch_hours.min()) // block_hours
    error_left = (usable["y"] - usable[left]).to_numpy(dtype="float64")
    error_right = (usable["y"] - usable[right]).to_numpy(dtype="float64")
    frame = pd.DataFrame(
        {
            "block": block,
            "n": 1.0,
            "sae_left": np.abs(error_left),
            "sae_right": np.abs(error_right),
            "sse_left": error_left**2,
            "sse_right": error_right**2,
        }
    )
    return frame.groupby("block", sort=True).sum().reset_index(drop=True)


def paired_resample(
    aggregates: pd.DataFrame, *, resamples: int, seed: int
) -> dict[str, float]:
    """Interval for the MAE gap and the relative MSE gain of one model over another.

    ``mae_gap`` is ``MAE(left) - MAE(right)``: **positive means the right-hand model is
    the better one**. ``mse_gain`` is ``1 - MSE(right) / MSE(left)``: the fraction of
    the left model's squared error that the right model removes, which is the form the
    project's own "skill" statistic takes.
    """
    if resamples < 100:
        raise BootstrapError(
            f"resamples must be at least 100, got {resamples}: a percentile interval "
            "from fewer is itself noise"
        )
    n = aggregates["n"].to_numpy(dtype="float64")
    sae_left = aggregates["sae_left"].to_numpy(dtype="float64")
    sae_right = aggregates["sae_right"].to_numpy(dtype="float64")
    sse_left = aggregates["sse_left"].to_numpy(dtype="float64")
    sse_right = aggregates["sse_right"].to_numpy(dtype="float64")

    total_n = n.sum()
    point_mae_gap = sae_left.sum() / total_n - sae_right.sum() / total_n
    with np.errstate(divide="ignore", invalid="ignore"):
        point_mse_gain = 1.0 - (sse_right.sum() / total_n) / (sse_left.sum() / total_n)

    rng = np.random.default_rng(seed)
    draws = rng.integers(0, len(aggregates), size=(int(resamples), len(aggregates)))
    resampled_n = n[draws].sum(axis=1)
    mae_gap = (
        sae_left[draws].sum(axis=1) / resampled_n
        - sae_right[draws].sum(axis=1) / resampled_n
    )
    with np.errstate(divide="ignore", invalid="ignore"):
        mse_gain = 1.0 - (sse_right[draws].sum(axis=1) / resampled_n) / (
            sse_left[draws].sum(axis=1) / resampled_n
        )
    mae_low, mae_high = np.percentile(mae_gap, PERCENTILES)
    mse_low, mse_high = np.percentile(mse_gain, PERCENTILES)
    return {
        "mae_gap": float(point_mae_gap),
        "mae_gap_low": float(mae_low),
        "mae_gap_high": float(mae_high),
        "mae_gap_includes_zero": bool(mae_low <= 0.0 <= mae_high),
        "mse_gain": float(point_mse_gain),
        "mse_gain_low": float(mse_low),
        "mse_gain_high": float(mse_high),
        "mse_gain_includes_zero": bool(mse_low <= 0.0 <= mse_high),
        "rows": int(total_n),
        "blocks": int(len(aggregates)),
    }


# --------------------------------------------------------------------------
# the cuts
# --------------------------------------------------------------------------
def _tuned_predictions(
    frame: pd.DataFrame, folds: tuple[splits.Fold, ...], config: Config
) -> tuple[pd.DataFrame, str]:
    name = tuning.gate2_candidate(frame, folds, config)["candidate"]
    predictions, _, _ = tuning.load_predictions(frame, folds, config)
    data = predictions.loc[predictions["model"] == tuning.tuned_label(name)].copy()
    if data.empty:
        raise BootstrapError(
            f"no tuned predictions for {name!r}: run `python -m airquality tune` first"
        )
    guard.assert_no_test_window(data, column="origin_utc", config=config)
    guard.assert_no_test_window(data, column="target_utc", config=config)
    return evaluate.add_season(data, config), name


def _row(
    label: str,
    block: pd.DataFrame,
    *,
    config: Config,
    block_hours: int,
    resamples: int,
    seed: int,
) -> dict[str, Any]:
    aggregates = block_aggregates(block, block_hours=block_hours)
    point, _ = resample(aggregates, resamples=resamples, seed=seed)
    return {
        "cut": label,
        "block_hours": block_hours,
        **point,
        "resamples": resamples,
        "seed": seed,
    }


def bootstrap_table(
    data: pd.DataFrame, config: Config, *, block_hours: int | None = None
) -> pd.DataFrame:
    """One row per cut: the two headline horizons, the groups, and every season."""
    analysis = config.models.analysis
    hours = block_hours or analysis.bootstrap_block_hours
    common: dict[str, Any] = {
        "config": config,
        "block_hours": hours,
        "resamples": analysis.bootstrap_resamples,
        "seed": analysis.bootstrap_seed,
    }
    rows: list[dict[str, Any]] = [
        _row(f"h = {horizon} h", data.loc[data["horizon"] == horizon], **common)
        for horizon in HEADLINE_HORIZONS
        if (data["horizon"] == horizon).any()
    ]
    for label, block in (
        (
            f"short group ({config.models.short_group[0]}-{config.models.short_group[1]} h)",
            data.loc[data["horizon"] <= config.models.short_group[1]],
        ),
        (
            f"long group ({config.models.long_group[0]}-{config.models.long_group[1]} h)",
            data.loc[data["horizon"] > config.models.short_group[1]],
        ),
    ):
        rows.append(_row(label, block, **common))
    for season, block in data.groupby("season", sort=True):
        rows.append(_row(f"season: {season}", block, **common))
    return pd.DataFrame(rows)


def figure_bootstrap(table: pd.DataFrame, path: Path, *, station: str) -> Path:
    block = table.loc[~table["cut"].str.startswith("season")]
    figure, axes = plt.subplots(figsize=(7.6, 4.4))
    positions = np.arange(len(block))
    axes.errorbar(
        positions,
        block["skill"],
        yerr=[
            block["skill"] - block["skill_low"],
            block["skill_high"] - block["skill"],
        ],
        fmt="o",
        color="#1f4e79",
        capsize=4,
        label="skill vs persistence, 95 % block bootstrap",
    )
    axes.axhline(0.0, color="#b9770e", linewidth=1.2, linestyle="--", label="no skill")
    axes.set_xticks(positions)
    axes.set_xticklabels(block["cut"], fontsize=8)
    axes.set_ylabel("Skill (1 - MSE / MSE_persistence)")
    axes.set_title(f"{station}: does the advantage survive a block bootstrap?")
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
) -> Path:
    """Bootstrap the skill and the MAE difference, then write the report and figure."""
    config = config or load_config()
    if frame is None:
        frame = clean.read_interim_series(
            config, config.station_primary.station_id, config.target_parameter
        )
    folds = splits.walk_forward_folds(config)
    if config.paths.split_registry.is_file():
        splits.assert_folds_match(splits.read_registry(config), folds)

    data, name = _tuned_predictions(frame, folds, config)
    analysis = config.models.analysis
    main = bootstrap_table(data, config)
    sensitivity = bootstrap_table(
        data, config, block_hours=analysis.bootstrap_sensitivity_hours
    )

    figure = figure_bootstrap(
        main,
        config.paths.figures / FIGURE_NAME,
        station=config.station_primary.station_id,
    )

    report_dir = Path(output_dir) if output_dir else config.paths.reports / "benchmarks"
    report_dir.mkdir(parents=True, exist_ok=True)

    def headline(horizon: int, table: pd.DataFrame) -> str:
        row = table.loc[table["cut"] == f"h = {horizon} h"]
        if row.empty:
            return f"h = {horizon}: not scored."
        record = row.iloc[0]
        if not bool(record["skill_defined"]):
            # The reference had no error at this horizon, so the skill is 0/0 and the
            # project's convention is NaN. Printing "nan" and saying so is better than
            # printing a number that means nothing.
            return (
                f"**h = {horizon}: skill undefined** (the reference had no error here, "
                f"so the ratio is 0/0), MAE difference {record['delta_mae']:+.2f} "
                f"[{record['delta_mae_low']:+.2f}, {record['delta_mae_high']:+.2f}] ug/m3.**"
            )
        return (
            f"**h = {horizon}: skill {record['skill']:.3f} "
            f"[{record['skill_low']:.3f}, {record['skill_high']:.3f}], "
            f"MAE difference {record['delta_mae']:+.2f} "
            f"[{record['delta_mae_low']:+.2f}, {record['delta_mae_high']:+.2f}] ug/m3.** "
            + (
                "The interval **includes zero.**"
                if record["skill_includes_zero"]
                else "Excludes zero."
            )
        )

    def verdict(table: pd.DataFrame, *, scope: str) -> str:
        """One verdict per table, worded for the block length it was built on.

        The scope is in the sentence on purpose: the same verdict text on two
        different block lengths reads as a duplicated paragraph, and a reader cannot
        tell which cut it belongs to.

        Only cuts with a **defined** skill take part. An undefined skill means the
        reference had no error at that horizon, so there is no interval to reason
        about, and counting it as "excludes zero" would be a false statement.
        """
        hit = table.loc[table["cut"].str.startswith("h = ")]
        if hit.empty:
            return ""
        defined = hit.loc[hit["skill_defined"]]
        undefined = hit.loc[~hit["skill_defined"]]
        if defined.empty:
            return (
                f"**No skill is defined** on the {scope}: the reference had no error at "
                "these horizons, so the ratio is 0/0 and there is no interval to quote."
            )
        if bool(defined["skill_includes_zero"].all()):
            verdict_text = (
                f"**Every interval includes zero** on the {scope}: on these folds the "
                "advantage over persistence is not distinguishable from no advantage at "
                "all."
            )
        elif not bool(defined["skill_includes_zero"].any()):
            verdict_text = (
                f"**Every interval excludes zero** on the {scope}, so the advantage over "
                "persistence is not an artefact of which periods happened to be sampled: "
                "resampling whole blocks moves the point estimate by a few hundredths, "
                "not past zero. That is a statement about sampling within these folds, "
                "not about a different year."
            )
        else:
            verdict_text = (
                "**The intervals disagree across horizons** about whether zero is inside "
                "them; read each line rather than the group."
            )
        if not undefined.empty:
            # The cut label carries the horizon; the table has no separate ``horizon``
            # column, so the label is what gets quoted.
            cuts = ", ".join(
                f"the {row['cut']} cut"
                for row in undefined.to_dict(orient="records")
            )
            verb = "is" if len(undefined) == 1 else "are"
            verdict_text += (
                f" The skill on {cuts} {verb} undefined (the reference had no error "
                "there), so no interval is quoted for them and they are excluded from "
                "the verdict."
            )
        return verdict_text

    columns = [
        "cut",
        "rows",
        "blocks",
        "skill",
        "skill_low",
        "skill_high",
        "delta_mae",
        "delta_mae_low",
        "delta_mae_high",
    ]
    sections: list[str] = [
        "# P6: a block bootstrap on the skill",
        "",
        "Generated by `python -m airquality bootstrap`. **Validation folds only.** The "
        f"candidate is **{name}** (strategy A, tuned), the Gate 2 nomination, scored "
        "against persistence on the same rows.",
        "",
        "## 1. The method",
        "",
        f"* **Resampling unit**: blocks of {analysis.bootstrap_block_hours} consecutive "
        "**origins**. Hourly PM2.5 has r(1) = 0.93, so an i.i.d. bootstrap over hours "
        "would break the run structure that creates the errors and report a significance "
        "the data does not have.",
        f"* **Resamples**: {analysis.bootstrap_resamples:,} (seed {analysis.bootstrap_seed}).",
        f"* **Interval**: the {PERCENTILES[0]:g}th and {PERCENTILES[1]:g}th percentiles of "
        "the resampled statistic -- a 95 % interval.",
        "* **Statistic**: skill = `1 - MSE / MSE_persistence`, and the MAE difference "
        "`MAE - MAE_persistence` (negative means the model is better). Both are computed "
        "from per-block sums, so each resample weights exactly the rows the point "
        "estimate uses.",
        "",
        "## 2. The headline",
        "",
    ]
    for horizon in HEADLINE_HORIZONS:
        sections.extend([headline(horizon, main), ""])
    sections.extend(
        [
            verdict(main, scope=f"{analysis.bootstrap_block_hours}-hour blocks"),
            "",
            f"The same horizons with {analysis.bootstrap_sensitivity_hours}-hour blocks, the "
            "sensitivity check:",
            "",
        ]
    )
    for horizon in HEADLINE_HORIZONS:
        sections.extend([headline(horizon, sensitivity), ""])
    sections.extend(
        [
            verdict(
                sensitivity, scope=f"{analysis.bootstrap_sensitivity_hours}-hour blocks"
            ),
            "",
            "## 3. Every cut",
            "",
        evaluate.render_table(
            main.loc[:, columns].set_index("cut"), digits=3, index_name="cut"
        ),
        "",
        f"`blocks` is how many blocks each interval was built from: "
        f"{int(main['blocks'].min()):,} to {int(main['blocks'].max()):,} across these cuts. "
        f"A {analysis.bootstrap_block_hours}-hour block is a window of **time**, not a "
        "fixed number of rows -- this record has missing hours, so a block holds fewer "
        "rows than it has hours -- and the block count is the real limit on how finely "
        "the tail of the statistic is known.",
        "",
        "## 4. The season cuts, with the winter caveat",
        "",
        "Every winter row in the validation folds comes from **fold 3**, so the winter "
        "interval resamples blocks of a single three-month period. It is honest about the "
        "sampling variability *inside* that period and says nothing about winter in a "
        "different year -- which is exactly what the frozen test window is for.",
        "",
        evaluate.render_table(
            main.loc[main["cut"].str.startswith("season"), columns].set_index("cut"),
            digits=3,
            index_name="cut",
        ),
        "",
        "![Skill against persistence with its block-bootstrap interval]"
        "(../figures/14_skill_bootstrap.png)",
        "",
        "## 5. What this does not answer",
        "",
        "* **Whether the model is better on a different winter.** The bootstrap estimates "
        "sampling variability within this record, not across years.",
        "* **The test set.** Nothing here reads a test-window row.",
        "",
    ]
    )

    destination = report_dir / REPORT_NAME
    destination.write_text("\n".join(sections), encoding="utf-8", newline="\n")

    numbers = {
        "station": config.station_primary.station_id,
        "evaluated": "walk-forward validation folds only; frozen test window untouched",
        "candidate": name,
        "method": {
            "block_hours": analysis.bootstrap_block_hours,
            "sensitivity_hours": analysis.bootstrap_sensitivity_hours,
            "resamples": analysis.bootstrap_resamples,
            "seed": analysis.bootstrap_seed,
            "percentiles": list(PERCENTILES),
        },
        # Six decimals, not four: the Gate 2 report quotes these numbers at three
        # decimals and a four-decimal value can round to two different three-decimal
        # ones (0.2315 is 0.231 in one report and 0.232 in the next). The extra digits
        # cost 40 bytes and remove a discrepancy in the number the gate rests on.
        "by_cut": main.round(6).to_dict(orient="records"),
        "sensitivity": sensitivity.round(6).to_dict(orient="records"),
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
            f"blocks         : {analysis.bootstrap_block_hours} h "
            f"(sensitivity {analysis.bootstrap_sensitivity_hours} h), "
            f"{analysis.bootstrap_resamples:,} resamples",
            "cuts           : h = 12, 23 and 24, both horizon groups, all four seasons",
            "writes         : reports/benchmarks/p6_bootstrap.md and .json, "
            "reports/figures/14_skill_bootstrap.png",
        ]
    )
