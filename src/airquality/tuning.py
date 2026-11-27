"""P6, deliverable 1: the hyper-parameter search, and the tuned candidate.

The one rule this module exists to enforce
------------------------------------------
**The search never sees the rows it is judged on.** P5 benchmarked fixed parameters
against the validation folds; a search scored on those same folds would convert the
benchmark into a quantity fitted to its own evaluation, and every number P6 reports
afterwards would inherit that. So each fold's training window is split once:

    |<----------- fit rows ----------->|<-- inner slice -->|  purge  |  validation block |
    train_start                  cal_start           train_end         val_start

The grid is fitted on the fit rows and scored on the inner slice, whose origins and
targets both land inside the training window. The validation block is opened only
after a parameter set has been chosen, and the frozen test window is never opened at
all (`guard` checks the boundary in :func:`inner_windows`). :func:`run` states this in
the report, and a test asserts that no validation row enters the search.

What is searched, and what is not
---------------------------------
The grid lives in ``models.tuning.grid`` -- one explicit entry per candidate, with no
scikit-learn default left implicit. One parameter set is chosen per (fold, horizon
group), scored on the group's anchor horizons, and then fitted at every horizon in
that group. 24 horizon-specific optima chosen from ~2,000 inner rows each would be
noise promoted to structure; two groups is the smallest number that still lets the
short-horizon and long-horizon fits differ.

Two arms, one row set
---------------------
Every candidate is fitted **twice** on the same rows and folds: once with its chosen
parameters, once with the P5 values. The tuned-versus-untuned table therefore measures
the search, not a difference in rows, and both arms are scored on their intersection --
so a gain (or its absence) is attributable to tuning alone.
"""

from __future__ import annotations

import hashlib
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

from airquality import benchmark, evaluate, features, guard, models, splits  # noqa: E402
from airquality.config import Config, load_config  # noqa: E402

PHASE = "P6"

logger = logging.getLogger(__name__)

#: Everything P6 computes is written under ``data/processed/p6/``, which is git-ignored:
#: the fits are reproducible from the config, and the committed evidence is the report.
CACHE_DIR = "p6"
CACHE_VERSION = 1
TUNING_NAME = "tuning.json"
PREDICTIONS_NAME = "tuned_predictions.parquet"

REPORT_NAME = "p6_tuning.md"
NUMBERS_NAME = "p6_tuning.json"
FIGURE_NAME = "10_tuning.png"

TUNED = "tuned"
UNTUNED = "untuned"

#: Below this MAE change the two arms are **tied**. A 0.004 ug/m3 difference is
#: floating-point noise from two fits on the same rows, and calling it "better" would
#: be a claim the measurement does not make. One hundredth of an ug/m3 is still two
#: orders of magnitude below the 1.0 ug/m3 tie tolerance P5 used for a feature switch.
TUNING_TIE_UG_PER_M3 = 0.01


class TuningError(ValueError):
    """The search was asked to do something that would make it not a search."""


# --------------------------------------------------------------------------
# labels
# --------------------------------------------------------------------------
def tuned_label(name: str) -> str:
    return f"{name} ({models.STRATEGY_DIRECT}, {TUNED})"


def untuned_label(name: str) -> str:
    return f"{name} ({models.STRATEGY_DIRECT}, {UNTUNED})"


# --------------------------------------------------------------------------
# the cache: a search and a set of fits reused by the later deliverables
# --------------------------------------------------------------------------
def cache_directory(config: Config) -> Path:
    return config.paths.processed / CACHE_DIR


def config_digest(config: Config) -> str:
    """A hash of every config section the search and the fits depend on.

    A cached search that was run under a different grid is not a cache, it is a
    different result wearing the same filename; the digest makes that impossible.
    """
    payload = {
        key: config.raw.get(key)
        for key in (
            "models",
            "features",
            "splits",
            "lags",
            "rolling_windows",
            "horizons",
            "thresholds",
            "seasons",
        )
    }
    payload["seed"] = config.raw.get("project", {}).get("random_seed")
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()


def read_cache(config: Config, name: str) -> dict[str, Any] | None:
    path = cache_directory(config) / name
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if payload.get("version") != CACHE_VERSION or payload.get("digest") != config_digest(config):
        logger.info("ignoring a stale P6 cache entry: %s", path.name)
        return None
    return payload


def write_cache(config: Config, name: str, payload: dict[str, Any]) -> Path:
    directory = cache_directory(config)
    directory.mkdir(parents=True, exist_ok=True)
    body = {**payload, "version": CACHE_VERSION, "digest": config_digest(config)}
    path = directory / name
    path.write_text(
        json.dumps(body, indent=1, sort_keys=True, default=str) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return path


# --------------------------------------------------------------------------
# windows: the search's own split, inside the fold's training window
# --------------------------------------------------------------------------
def inner_windows(
    fold: splits.Fold, config: Config
) -> tuple[tuple[pd.Timestamp, pd.Timestamp], tuple[pd.Timestamp, pd.Timestamp]]:
    """``(fit_window, inner_window)`` carved out of one fold's training window.

    The inner slice is the **last** ``inner_validation_days`` of the training window,
    so it is the most recent history the fold has -- the closest thing to the block
    it will be scored on -- and it is still entirely before the purge gap. The
    frozen test window is checked here rather than trusted: an inner slice that
    reached it would be the exact leak this project refuses.
    """
    start, end = fold.training_window()
    boundary, _ = guard.test_window_bounds(config)
    if end > boundary:
        raise TuningError(
            f"{fold.name}: the training window ends {end.isoformat()}, after the frozen "
            f"test window opens ({boundary.isoformat()}); the search would fit on test rows"
        )
    calibration_start = end - pd.Timedelta(days=config.models.tuning.inner_validation_days)
    if calibration_start <= start + pd.Timedelta(days=30):
        raise TuningError(
            f"{fold.name}: a {config.models.tuning.inner_validation_days}-day inner slice "
            "leaves no fit rows before it"
        )
    return (start, calibration_start), (calibration_start, end)


def _matrix(frame: pd.DataFrame, horizon: int, config: Config) -> pd.DataFrame:
    return features.matrix(
        frame,
        horizon=horizon,
        tier=config.models.benchmark_tier,
        config=config,
        drop_long_lags=config.features.drop_long_lags,
    )


def _columns(config: Config, horizon: int) -> list[str]:
    return list(
        features.feature_plan(
            config,
            tier=config.models.benchmark_tier,
            horizon=horizon,
            drop_long_lags=config.features.drop_long_lags,
        ).feature_columns
    )


# --------------------------------------------------------------------------
# the search
# --------------------------------------------------------------------------
def _score(
    train: pd.DataFrame,
    scored: pd.DataFrame,
    columns: list[str],
    *,
    spec: Any,
    params: dict[str, Any],
    metric: str,
) -> tuple[float, int]:
    """Fit one grid point on ``train`` and score abs/ squared error on ``scored``."""
    usable = train.loc[models.finite_mask(train, columns)]
    usable_scored = scored.loc[models.finite_mask(scored, columns)]
    if usable.empty or usable_scored.empty:
        return float("nan"), 0
    estimator = models.build_estimator(spec, params)
    estimator.fit(
        models.design(usable, columns),
        usable[features.TARGET_COLUMN].to_numpy(dtype="float64"),
    )
    prediction = np.asarray(
        estimator.predict(models.design(usable_scored, columns)), dtype="float64"
    )
    error = usable_scored[features.TARGET_COLUMN].to_numpy(dtype="float64") - prediction
    value = (
        float(np.mean(np.abs(error)))
        if metric == "mae"
        else float(np.sqrt(np.mean(error**2)))
    )
    return value, int(len(usable_scored))


def search(frame: pd.DataFrame, folds: tuple[splits.Fold, ...], config: Config) -> pd.DataFrame:
    """Every grid point, scored on every fold's inner slice. One row per point.

    ``score`` is the mean over the group's anchor horizons; ``inner_rows`` is how many
    inner-slice rows those scores rest on, and ``train_rows`` how many fit rows the
    point saw. Both are reported, because a parameter set that wins by seeing more
    rows is a different model, not a better one.
    """
    tuning = config.models.tuning
    anchors = {"short": list(tuning.short_anchors), "long": list(tuning.long_anchors)}
    matrices: dict[int, pd.DataFrame] = {}
    columns: dict[int, list[str]] = {}
    records: list[dict[str, Any]] = []
    for fold in folds:
        splits.assert_purged(fold, config)
        fit_window, inner_window = inner_windows(fold, config)
        for group, horizons in anchors.items():
            for name in tuning.candidates:
                spec = models.candidate(config, name)
                for index, params in enumerate(tuning.grid[name]):
                    scores: list[float] = []
                    inner_rows = 0
                    train_rows = 0
                    for horizon in horizons:
                        if horizon not in matrices:
                            matrices[horizon] = _matrix(frame, horizon, config)
                            columns[horizon] = _columns(config, horizon)
                        matrix = matrices[horizon]
                        train = benchmark.origin_window(matrix, fit_window)
                        inner = benchmark.validation_window(matrix, inner_window)
                        value, rows = _score(
                            train,
                            inner,
                            columns[horizon],
                            spec=spec,
                            params=params,
                            metric=tuning.select_on,
                        )
                        scores.append(value)
                        inner_rows += rows
                        train_rows += int(models.finite_mask(train, columns[horizon]).sum())
                    finite = [value for value in scores if np.isfinite(value)]
                    records.append(
                        {
                            "fold": fold.index,
                            "group": group,
                            "candidate": name,
                            "grid_index": index,
                            "params": json.dumps(params, sort_keys=True),
                            "score": float(np.mean(finite)) if finite else float("nan"),
                            "anchors": ",".join(str(horizon) for horizon in horizons),
                            "inner_rows": int(inner_rows),
                            "train_rows": int(train_rows),
                        }
                    )
    return pd.DataFrame(records)


def choose(search_rows: pd.DataFrame, config: Config) -> pd.DataFrame:
    """The winning grid point per (candidate, fold, group), as a small table.

    Ties break towards the earlier grid entry, which is the P5 setting where the grid
    contains it: a search that cannot separate two settings has not found a reason to
    move, and the report says so instead of pretending the first cell is an optimum.
    """
    if search_rows.empty:
        raise TuningError("the search produced no rows")
    ranked = search_rows.loc[search_rows["score"].notna()].sort_values(
        ["candidate", "fold", "group", "score", "grid_index"]
    )
    if ranked.empty:
        raise TuningError(
            "every grid point scored NaN: an inner slice with no usable rows is not a "
            "search, it is a missing piece of evidence"
        )
    best = ranked.groupby(["candidate", "fold", "group"], sort=True).head(1)
    return best.reset_index(drop=True)


def parameter_map(chosen: pd.DataFrame) -> dict[tuple[str, int, str], dict[str, Any]]:
    """``(candidate, fold, group) -> params`` for the final fits."""
    return {
        (row["candidate"], int(row["fold"]), str(row["group"])): json.loads(row["params"])
        for row in chosen.to_dict(orient="records")
    }


# --------------------------------------------------------------------------
# the tuned and untuned arms
# --------------------------------------------------------------------------
def fitted_predictions(
    frame: pd.DataFrame,
    folds: tuple[splits.Fold, ...],
    config: Config,
    chosen: pd.DataFrame,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Fit every tuned and untuned arm once per fold and horizon on the validation folds.

    Returns the long prediction frame (the project's schema, with the arm in ``model``)
    and the training-row counts per (fold, horizon, candidate) -- the number that has to
    travel beside every metric in the tuning report.
    """
    params = parameter_map(chosen)
    tier = config.models.benchmark_tier
    boundaries = {
        "short": config.models.short_group[1],
        "long": config.models.long_group[0],
    }
    blocks: list[pd.DataFrame] = []
    counts: list[dict[str, Any]] = []
    for horizon in range(config.horizon_min, config.horizon_max + 1):
        matrix = _matrix(frame, horizon, config)
        columns = _columns(config, horizon)
        group = "short" if horizon <= boundaries["short"] else "long"
        for fold in folds:
            splits.assert_purged(fold, config)
            train = benchmark.origin_window(matrix, fold.training_window())
            valid = benchmark.validation_window(matrix, fold.validation_window())
            train_rows = int(models.finite_mask(train, columns).sum())
            for name in config.models.tuning.candidates:
                spec = models.candidate(config, name)
                counts.append(
                    {
                        "fold": fold.index,
                        "horizon": horizon,
                        "candidate": name,
                        "train_rows": train_rows,
                    }
                )
                for label, override in (
                    (tuned_label(name), params[(name, fold.index, group)]),
                    (untuned_label(name), None),
                ):
                    block = models.direct_predictions(
                        train,
                        valid,
                        spec=spec,
                        columns=columns,
                        horizon=horizon,
                        tier=tier,
                        fold=fold.index,
                        params=override,
                    )
                    blocks.append(block.assign(model=label))
        del matrix
    if not blocks:
        raise TuningError("no arm was fitted: the tuning candidate list is empty")
    predictions = pd.concat(blocks, ignore_index=True)
    guard.assert_no_test_window(predictions, column="origin_utc", config=config)
    guard.assert_no_test_window(predictions, column="target_utc", config=config)
    return predictions, pd.DataFrame(counts)


def chosen_table(
    frame: pd.DataFrame, folds: tuple[splits.Fold, ...], config: Config
) -> pd.DataFrame:
    """The chosen parameters, from the cache when valid, else from a fresh search.

    The later deliverables (importance, intervals, the ablation) all fit the tuned
    model, so they read the same decision rather than each running its own search --
    two searches would be two models wearing one name.
    """
    cached = read_cache(config, TUNING_NAME)
    if cached is not None and cached.get("chosen"):
        return pd.DataFrame(cached["chosen"])
    logger.info("no cached search: running it now so the fits share one parameter set")
    return choose(search(frame, folds, config), config)


def gate2_candidate(
    frame: pd.DataFrame, folds: tuple[splits.Fold, ...], config: Config
) -> dict[str, Any]:
    """Which tuned candidate Gate 2 should carry, and on what numbers.

    The rule is stated once and applied mechanically: **mean skill against persistence
    at h = 12 and h = 24, on the rows every tuned arm scored**, with the lower mean MAE
    as the tie-break. Those are the two horizons the project's question is asked at,
    and skill is the metric that already accounts for the difficulty of the rows.
    """
    cached = read_cache(config, TUNING_NAME)
    if cached is not None and cached.get("candidate"):
        return dict(cached["candidate"])
    predictions, _, _ = load_predictions(frame, folds, config)
    labels = [tuned_label(name) for name in config.models.tuning.candidates]
    common = benchmark.common_index(predictions, labels)
    restricted = benchmark.restrict(predictions, common)
    metrics = evaluate.score(restricted, config=config)
    picks = [
        horizon
        for horizon in ((12, 24) if 24 in config.horizon_benchmark else config.horizon_benchmark)
        if horizon <= config.horizon_max
    ]
    records: list[dict[str, Any]] = []
    for name in config.models.tuning.candidates:
        block = metrics.loc[
            (metrics["model"] == tuned_label(name)) & metrics["horizon"].isin(picks)
        ]
        if block.empty:
            continue
        records.append(
            {
                "candidate": name,
                "mean_skill": float(block["skill_vs_persistence"].mean()),
                "mean_mae": float(block["mae"].mean()),
                "rows": int(block["rows"].sum()),
                "horizons": [int(horizon) for horizon in block["horizon"]],
            }
        )
    if not records:
        raise TuningError("no tuned arm scored h = 12 or h = 24: nothing to nominate")
    records.sort(key=lambda row: (-row["mean_skill"], row["mean_mae"]))
    return {
        "candidate": records[0]["candidate"],
        "rule": "highest mean skill against persistence at h = 12 and h = 24, on the "
        "rows every tuned arm scored; lower mean MAE breaks a tie",
        "ranking": records,
        "common_rows": int(len(common)),
    }


def load_predictions(
    frame: pd.DataFrame, folds: tuple[splits.Fold, ...], config: Config
) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, Any]]:
    """The tuned predictions, from the cache when it is valid, else from a fresh fit."""
    from airquality import io

    cached = read_cache(config, TUNING_NAME)
    path = cache_directory(config) / PREDICTIONS_NAME
    if cached is not None and path.is_file():
        predictions = io.read_parquet(path)
        chosen = pd.DataFrame(cached["chosen"])
        counts = pd.DataFrame(cached["train_rows"])
        return predictions, counts, cached

    search_rows = search(frame, folds, config)
    chosen = choose(search_rows, config)
    predictions, counts = fitted_predictions(frame, folds, config, chosen)
    return predictions, counts, {}


# --------------------------------------------------------------------------
# the report
# --------------------------------------------------------------------------
def _grid_section(config: Config) -> list[str]:
    tuning = config.models.tuning
    lines = [
        "### The search space",
        "",
        "Every grid point is a complete parameter set: nothing falls back to a scikit-learn "
        "default, because a default that is not written down is a choice nobody made.",
        "",
        "| candidate | points | parameters |",
        "|---|---|---|",
    ]
    for name in tuning.candidates:
        entries = tuning.grid[name]
        rendered = "; ".join(
            "{" + ", ".join(f"{key}: {value}" for key, value in entry.items()) + "}"
            for entry in entries
        )
        lines.append(f"| `{name}` | {len(entries)} | {rendered} |")
    lines.extend(
        [
            "",
            f"Scored on `{tuning.select_on}` over the group's anchor horizons: short "
            f"{list(tuning.short_anchors)} h, long {list(tuning.long_anchors)} h.",
            "",
        ]
    )
    return lines


def _window_section(
    frame: pd.DataFrame,
    folds: tuple[splits.Fold, ...],
    config: Config,
) -> list[str]:
    """Prove the search's slice lies inside each training window, with rows behind it."""
    rows: list[dict[str, Any]] = []
    for fold in folds:
        fit_window, inner_window = inner_windows(fold, config)
        matrix = _matrix(frame, config.horizon_benchmark[-1], config)
        fit_rows = len(benchmark.origin_window(matrix, fit_window))
        inner_rows = len(benchmark.validation_window(matrix, inner_window))
        rows.append(
            {
                "fold": fold.index,
                "fit from": fit_window[0].strftime("%Y-%m-%d"),
                "fit to": fit_window[1].strftime("%Y-%m-%d"),
                "inner from": inner_window[0].strftime("%Y-%m-%d"),
                "inner to": inner_window[1].strftime("%Y-%m-%d"),
                "validation from": fold.val_start.strftime("%Y-%m-%d"),
                "fit rows (h=24)": fit_rows,
                "inner rows (h=24)": inner_rows,
            }
        )
        del matrix
    return [
        "### Where the search looked",
        "",
        "Each fold's training window is split once: the grid is fitted on the earlier "
        "part and scored on the last "
        f"{config.models.tuning.inner_validation_days} days of it. The inner slice's "
        "origins **and** targets both land before the training window ends, so the purge "
        "gap between it and the validation block is the configured one, untouched. "
        "`guard.test_window_bounds` is checked in `inner_windows` and raises if a training "
        "window ever reached the frozen test window.",
        "",
        evaluate.render_table(pd.DataFrame(rows), index_name="fold"),
        "",
        "The row counts are at h = 24, the horizon that needs the longest history, so "
        "they are the smallest of the 24 and the inner slice's size is not overstated.",
        "",
    ]


def _chosen_section(chosen: pd.DataFrame, config: Config) -> list[str]:
    rows: list[dict[str, Any]] = []
    for name in config.models.tuning.candidates:
        block = chosen.loc[chosen["candidate"] == name]
        for fold in sorted(block["fold"].unique()):
            record: dict[str, Any] = {"candidate": name, "fold": int(fold)}
            for group in ("short", "long"):
                match = block.loc[(block["fold"] == fold) & (block["group"] == group)]
                if match.empty:
                    continue
                best = match.iloc[0]
                record[f"{group} params"] = best["params"]
                record[f"{group} score"] = float(best["score"])
            rows.append(record)
    return [
        "### What the search chose",
        "",
        "One parameter set per (fold, horizon group), scored on that fold's inner slice. "
        "The score is the group's mean MAE over its anchor horizons, in ug/m3.",
        "",
        # Indexed by candidate rather than by a bare RangeIndex: a row label that is just
        # 0..9 beside a `fold` column reads as two folds and says nothing.
        evaluate.render_table(
            pd.DataFrame(rows).set_index("candidate"),
            digits=3,
            index_name="candidate",
        ),
        "",
    ]


def _tuned_vs_untuned(
    common_metrics: pd.DataFrame, counts: pd.DataFrame, config: Config
) -> pd.DataFrame:
    records: list[dict[str, Any]] = []
    for name in config.models.tuning.candidates:
        tuned = common_metrics.loc[common_metrics["model"] == tuned_label(name)]
        untuned = common_metrics.loc[common_metrics["model"] == untuned_label(name)]
        merged = tuned.merge(
            untuned, on="horizon", suffixes=("_tuned", "_untuned"), how="inner"
        )
        train_rows = (
            counts.loc[counts["candidate"] == name].groupby("horizon")["train_rows"].sum()
        )
        for row in merged.to_dict(orient="records"):
            records.append(
                {
                    "candidate": name,
                    "horizon": int(row["horizon"]),
                    "train rows": int(train_rows.get(row["horizon"], 0)),
                    "rows": int(row["rows_tuned"]),
                    "mae tuned": float(row["mae_tuned"]),
                    "mae untuned": float(row["mae_untuned"]),
                    "mae change": float(row["mae_tuned"] - row["mae_untuned"]),
                    "skill tuned": float(row["skill_vs_persistence_tuned"]),
                    "skill untuned": float(row["skill_vs_persistence_untuned"]),
                }
            )
    return pd.DataFrame(records)


def figure_tuning(table: pd.DataFrame, path: Path, *, station: str) -> Path:
    figure, axes = plt.subplots(figsize=(9.0, 4.8))
    colours = {"ridge": "#1f4e79", "hist_gradient_boosting": "#7d3c98"}
    for (candidate, column), style in (
        (("ridge", "mae tuned"), "-"),
        (("ridge", "mae untuned"), "--"),
        (("hist_gradient_boosting", "mae tuned"), "-"),
        (("hist_gradient_boosting", "mae untuned"), "--"),
    ):
        block = table.loc[table["candidate"] == candidate]
        if block.empty:
            continue
        axes.plot(
            block["horizon"],
            block[column],
            linestyle=style,
            color=colours.get(candidate, "#555555"),
            linewidth=1.4,
            label=f"{candidate} ({column.split()[-1]})",
        )
    axes.set_xlabel("Forecast horizon (hours)")
    axes.set_ylabel("MAE (ug/m3)")
    axes.set_title(
        f"{station}: tuned against untuned on identical rows, validation folds"
    )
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
    """Run the search, fit both arms, and write the tuning report, JSON and figure."""
    from airquality import clean

    config = config or load_config()
    if frame is None:
        frame = clean.read_interim_series(
            config, config.station_primary.station_id, config.target_parameter
        )
    folds = splits.walk_forward_folds(config)
    if config.paths.split_registry.is_file():
        splits.assert_folds_match(splits.read_registry(config), folds)

    started = time.perf_counter()
    cached = None if refresh else read_cache(config, TUNING_NAME)
    if cached is not None and (cache_directory(config) / PREDICTIONS_NAME).is_file():
        chosen = pd.DataFrame(cached["chosen"])
        counts = pd.DataFrame(cached["train_rows"])
        search_rows = pd.DataFrame(cached["search"])
        elapsed = float(cached["search_seconds"])
        fits = int(cached["fits"])
        logger.info("reusing the cached P6 search (%d grid rows)", len(search_rows))
    else:
        logger.info("the P6 search: %d candidates x their grids, inside each training window",
                    len(config.models.tuning.candidates))
        search_rows = search(frame, folds, config)
        chosen = choose(search_rows, config)
        elapsed = time.perf_counter() - started
        # One fit per (grid point, anchor horizon, fold): the anchors differ by group,
        # so the count is summed per row rather than multiplied by one group's size.
        fits = int(
            search_rows["anchors"]
            .map(lambda value: len(str(value).split(",")))
            .sum()
        )
        logger.info("chosen: %d (candidate, fold, group) optima from %d fits in %.1f s",
                    len(chosen), fits, elapsed)

    labels = [
        *[tuned_label(name) for name in config.models.tuning.candidates],
        *[untuned_label(name) for name in config.models.tuning.candidates],
    ]
    cache_file = cache_directory(config) / PREDICTIONS_NAME
    if cache_file.is_file() and not refresh and cached is not None:
        from airquality import io

        predictions = io.read_parquet(cache_file)
    else:
        logger.info("fitting the tuned and untuned arms on every fold and horizon")
        predictions, counts = fitted_predictions(frame, folds, config, chosen)

    common = benchmark.common_index(predictions, labels)
    if len(common) == 0:
        raise TuningError(
            "the tuned and untuned arms share no rows: a comparison table needs one row set"
        )
    restricted = benchmark.restrict(predictions, common)
    common_metrics = evaluate.score(restricted, config=config)
    table = _tuned_vs_untuned(common_metrics, counts, config)

    figure = figure_tuning(
        table, config.paths.figures / FIGURE_NAME, station=config.station_primary.station_id
    )

    report_dir = Path(output_dir) if output_dir else config.paths.reports / "benchmarks"
    report_dir.mkdir(parents=True, exist_ok=True)
    benchmark_horizons = list(config.horizon_benchmark)
    summary = table.loc[table["horizon"].isin(benchmark_horizons)].copy()
    summary["arm"] = (
        summary["candidate"] + "  h=" + summary["horizon"].astype(int).astype(str)
    )

    clauses: list[str] = []
    for candidate in config.models.tuning.candidates:
        block = summary.loc[summary["candidate"] == candidate]
        won = block.loc[block["mae change"] < -TUNING_TIE_UG_PER_M3, "horizon"].tolist()
        lost = block.loc[block["mae change"] > TUNING_TIE_UG_PER_M3, "horizon"].tolist()
        tied = block.loc[block["mae change"].abs() <= TUNING_TIE_UG_PER_M3, "horizon"].tolist()
        parts: list[str] = []
        if won:
            parts.append("better at " + ", ".join(f"h={h}" for h in won))
        if lost:
            parts.append("worse at " + ", ".join(f"h={h}" for h in lost))
        if tied:
            parts.append("tied at " + ", ".join(f"h={h}" for h in tied))
        clauses.append(f"{candidate}: " + "; ".join(parts))

    sections: list[str] = [
        "# P6: the hyper-parameter search, and the tuned candidate",
        "",
        "Generated by `python -m airquality tune` from the cleaned layer. **Validation "
        "folds only**: the frozen test window (2023-09-01 -> 2024-08-31 local) is never "
        "scored, and the search does not see it either -- nor the validation block it is "
        "judged on.",
        "",
        "P5 benchmarked four candidates with fixed parameters and found the winner changed "
        "with the horizon by margins of 0.01-0.03 in skill. This phase asks whether a "
        "search inside each training window moves those numbers, and by how much, on "
        "identical rows.",
        "",
        "## 1. What was searched",
        "",
        f"{len(config.models.tuning.candidates)} candidates -- "
        + ", ".join(f"`{name}`" for name in config.models.tuning.candidates)
        + f" -- on `{config.models.benchmark_tier}`, score "
        f"`{config.models.tuning.select_on}`.",
        "",
        *_grid_section(config),
        "## 2. The search's own split",
        "",
        *_window_section(frame, folds, config),
        "## 3. The chosen parameters",
        "",
        *_chosen_section(chosen, config),
        "## 4. Tuned against untuned, on identical rows",
        "",
        f"The two arms of each candidate are scored on the intersection of the rows they "
        f"both predicted: **{len(common):,} (origin, horizon) pairs**. Nothing else differs "
        "between them -- same folds, same training rows, same feature block -- so the "
        "`mae change` column is the search's whole contribution, in ug/m3.",
        "",
        evaluate.render_table(
            summary.set_index("arm")[
                [
                    "train rows",
                    "rows",
                    "mae tuned",
                    "mae untuned",
                    "mae change",
                    "skill tuned",
                    "skill untuned",
                ]
            ],
            digits=3,
            index_name="candidate / horizon",
        ),
        "",
    ]
    sections.extend(
        [
            f"At the benchmark horizons ({', '.join(str(h) for h in benchmark_horizons)} h), "
            f"counting a change smaller than {TUNING_TIE_UG_PER_M3:.2f} ug/m3 as a tie: "
            + "; ".join(clauses)
            + ".",
            "",
        ]
    )
    gains = summary["mae change"].to_numpy(dtype="float64")
    further_fits = (
        2
        * len(config.models.tuning.candidates)
        * (config.horizon_max - config.horizon_min + 1)
        * len(folds)
    )
    sections.extend(
        [
            f"Across the benchmark horizons the mean MAE change is **{np.mean(gains):+.2f} "
            f"ug/m3** (negative is a gain), on {int(summary['rows'].sum()):,} scored rows. "
            + (
                "That is inside the 1.0 ug/m3 the one-winter-fold benchmark treats as a "
                "tie: the search is not buying anything a reader could rely on, and the "
                "honest conclusion is that the P5 parameters were already at the flat part "
                "of the surface."
                if abs(float(np.mean(gains))) < 1.0
                else "The gain is larger than the 1.0 ug/m3 tie tolerance P5 set for a "
                "feature-set decision, so it is a real move and not search noise."
            ),
            "",
            "![MAE by horizon, tuned against untuned](../figures/10_tuning.png)",
            "",
            "## 5. Cost",
            "",
            f"The search ran **{len(search_rows):,} grid points** over "
            f"{len(config.models.tuning.candidates)} candidates, {len(folds)} folds and two "
            f"horizon groups, scored on "
            f"{len(config.models.tuning.short_anchors) + len(config.models.tuning.long_anchors)} "
            f"anchor horizons -- **{fits:,} fits** in **{elapsed / 60:.1f} min**. The "
            "tuned and untuned arms were then fitted once per fold and horizon: "
            f"{further_fits:,} further fits.",
            "",
            "## 6. What this does not answer",
            "",
            "* **The test set.** No test-window number appears here, by design; P7 is the "
            "single final evaluation.",
            "* **Whether tuning generalises.** A gain measured on the folds a search never "
            "saw is still measured on the same folds a *reader* has now seen. The frozen "
            "test window is the only defence against that, and it is P7's.",
            "* **Per-horizon optima.** One parameter set per (fold, group) was chosen on "
            "purpose: 24 optima from ~2,000 rows each would be noise wearing a table.",
            "",
        ]
    )

    destination = report_dir / REPORT_NAME
    destination.write_text("\n".join(sections), encoding="utf-8", newline="\n")

    numbers = {
        "station": config.station_primary.station_id,
        "evaluated": "walk-forward validation folds only; frozen test window untouched",
        "search": search_rows.round(6).to_dict(orient="records"),
        "chosen": chosen.round(6).to_dict(orient="records"),
        "grid": {
            name: [dict(entry) for entry in entries]
            for name, entries in config.models.tuning.grid.items()
        },
        "search_fits": fits,
        "search_seconds": round(elapsed, 1),
        "common_rows": int(len(common)),
        "tuned_vs_untuned": table.round(4).to_dict(orient="records"),
        "train_rows": counts.to_dict(orient="records"),
        "figure": figure.relative_to(config.paths.root).as_posix()
        if figure.is_relative_to(config.paths.root)
        else str(figure),
    }
    (report_dir / NUMBERS_NAME).write_text(
        json.dumps(numbers, indent=1, sort_keys=True, default=str) + "\n",
        encoding="utf-8",
        newline="\n",
    )

    from airquality import io

    io.write_parquet(predictions, cache_file, overwrite=True)
    write_cache(
        config,
        TUNING_NAME,
        {
            "chosen": chosen.round(6).to_dict(orient="records"),
            "search": search_rows.round(6).to_dict(orient="records"),
            "train_rows": counts.to_dict(orient="records"),
            "search_seconds": round(elapsed, 1),
            "fits": fits,
        },
    )
    # The nomination reads the cache written above, so the number in the report and the
    # model importance and the ablation fit cannot disagree.
    write_cache(
        config,
        TUNING_NAME,
        {**json.loads((cache_directory(config) / TUNING_NAME).read_text(encoding="utf-8")),
         "candidate": gate2_candidate(frame, folds, config)},
    )
    return destination


def describe(config: Config | None = None) -> str:
    config = config or load_config()
    tuning = config.models.tuning
    return "\n".join(
        [
            f"tuning         : {list(tuning.candidates)} on {config.models.benchmark_tier}, "
            f"inner slice {tuning.inner_validation_days} d, one parameter set per "
            "(fold, horizon group)",
            "grid           : "
            + ", ".join(f"{name} {len(entries)}" for name, entries in tuning.grid.items()),
            "writes         : reports/benchmarks/p6_tuning.md and .json, "
            "reports/figures/10_tuning.png",
        ]
    )
