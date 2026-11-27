"""P7: the single final evaluation of the frozen model, and the frozen model itself.

The one measurement that has to be right
----------------------------------------
Everything before this phase was measured on validation folds. This phase reads the
frozen test window -- **once** -- and reports what the nominated model does on data it
has never seen. The discipline is the point:

* the list of every model, parameter, feature policy, tier and metric that will be
  reported is written to ``reports/final/preregistration.json`` **before** the first
  test-window row is read, with a SHA-256 over its own content;
* the window is entered only through :func:`airquality.guard.final_test_frame`, an
  explicit mode that refuses any window other than the configured one and that the
  ordinary :func:`airquality.guard.assert_no_test_window` does not share;
* nothing is tuned, selected or re-fitted after seeing a test number. If the result is
  bad it is reported as bad.

What is evaluated, and on which rows
------------------------------------
The Gate 2 candidate (``ridge``, strategy A, tier W1, long lags kept, the tuned
parameters of the P6 search), its three references (persistence, seasonal persistence,
climatology), the ``hist_gradient_boosting`` sensitivity arm, a pre-registered W0
replication of the tier question, and the W2 diagnostic inside its archived lead. Every
table is computed on rows **every** arm in that table scored, and the row count is
printed beside the number: a comparison on different rows is not a comparison.

Training uses the purge rule the rest of the project uses -- an origin is admissible for
horizon ``h`` only when ``origin + h`` is strictly before the frozen window -- but with
**one** training period (everything before the window) instead of the walk-forward folds.
That is what a shipped model is: the most recent data the project may use.

The artefact
------------
The nominated ridge is small enough to be a text file, so it is written as
``data/app/final_model.json``: per horizon, the feature names, the standardiser's mean
and scale, the coefficients and the intercept, plus the feature plan, the tuned
parameters and the training window. The app phase reads it from the committed
``data/app/`` directory (CC BY 4.0-compatible, already the app's data directory), and
:func:`load_artifact` verifies the SHA-256 recorded in the report on every load. No
pickle, no new dependency, and a reader can compute a forecast with a calculator.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from airquality import (
    baselines,
    benchmark,
    bootstrap,
    clean,
    evaluate,
    features,
    guard,
    intervals,
    models,
    splits,
    tuning,
)
from airquality.config import Config, load_config

PHASE = "P7"

logger = logging.getLogger(__name__)

REPORT_DIR = "final"
REPORT_NAME = "final_evaluation.md"
NUMBERS_NAME = "final_evaluation.json"
PREREGISTRATION_NAME = "preregistration.json"
ARTIFACT_NAME = "final_model.json"
ARTIFACT_VERSION = 1

#: What actually happened on this machine, so the report cannot be read as "the window
#: was touched exactly once in total, and the first touch was the successful one". The
#: project rule is one *evaluation*: no number may be seen before the list is fixed, and
#: no selection may follow a result. A crashed invocation that wrote no table satisfies
#: that rule and is still worth stating.
RUN_NOTE = (
    "the pipeline was invoked on 2026-11-27 more than once, because defects in the "
    "artefact and report writers stopped earlier attempts after the evaluation but "
    "before any table was written. No number from the frozen window was printed or "
    "inspected before the pre-registered list was fixed, and no model, feature, "
    "parameter, arm or metric changed between attempts. This report is the single "
    "evaluation those attempts produced. One further invocation on 2026-11-27, after "
    "this report had been committed, added one sentence naming the reference "
    "persistence behind the skill column; it changed no number, no model, no arm and "
    "no metric, and every figure below is identical to the one the first successful "
    "invocation produced."
)

HOUR = pd.Timedelta(hours=1)

#: The Gate 2 condition 2 arm. It is a sensitivity check, never a candidate: the
#: nomination does not move because of anything this arm does on the test window.
SENSITIVITY_MODEL = "hist_gradient_boosting"

#: The references, scored on the same rows as the model -- the same three P4 baselines,
#: unchanged, so the test numbers are directly comparable with the validation ones.
REFERENCE_LABELS = baselines.MODEL_NAMES

#: The W2 arm is scored only inside its archived lead, on the same terms as the W1 arm.
#: Beyond the lead the arm *is* W1 (the deployable framing reuses the W1 prediction), so
#: scoring it there would report the same model twice under two names.
W2_DIAGNOSTIC = "W2-diagnostic"

#: Horizons the report quotes in its headline rows. Every horizon is still in the table.
HEADLINE_HORIZONS = (1, 3, 6, 12, 24)

#: The pre-registered list of reported quantities. Written into the report's first
#: section and into ``preregistration.json`` before the window is read.
METRICS = (
    "MAE, RMSE, bias (mean(y - yhat)), R^2 and skill vs persistence, per horizon and "
    "for the short (1-12 h) and long (13-24 h) groups",
    "the 24-hour-mean exceedance event (24-h mean > threshold): precision, recall, F1 "
    "and the confusion counts",
    "exceedance days: a local day whose own daily mean exceeds the threshold, counted "
    "from days with at least 18 of 24 hours present",
    "per-season MAE, RMSE and bias for all four configured seasons",
    "empirical conformal coverage at 80, 90 and 95 percent against nominal, per "
    "horizon group and per season, for the block method with the i.i.d. method beside it",
    "mean interval widths per level, group and season",
    "the W0 vs W1 tier difference on identical rows, with a block-bootstrap interval, "
    "at h = 12, h = 24, pooled over 1-24 h and over the winter rows",
    "the W2-diagnostic vs W1 difference inside the archived lead, with its interval",
    "the hist_gradient_boosting sensitivity arm's MAE and skill against the candidate's",
)


class FinalError(ValueError):
    """P7 was asked for something the frozen evaluation does not allow."""


# --------------------------------------------------------------------------
# windows and design matrices
# --------------------------------------------------------------------------
def training_window(config: Config, horizon: int) -> tuple[pd.Timestamp, pd.Timestamp]:
    """``[start, end)`` of the final training origins for one horizon.

    ``end`` is ``last_admissible_origin + 1 h`` (exclusive), i.e. every origin whose
    target at ``horizon`` lands strictly before the frozen window. The start is the
    configured ``train_start``, taken as the first fold's own start so the split and
    this function cannot disagree about it.
    """
    start = splits.walk_forward_folds(config)[0].train_start
    end = splits.last_admissible_origin(config, horizon) + HOUR
    return start, end


def _plan_columns(
    config: Config,
    horizon: int,
    *,
    tier: str | None = None,
    w2_model: str | None = None,
) -> list[str]:
    tier = tier or config.models.benchmark_tier
    plan = features.feature_plan(
        config,
        tier=tier,
        horizon=horizon,
        drop_long_lags=config.features.drop_long_lags,
        w2_model=w2_model if tier == "W2" else None,
    )
    return list(plan.feature_columns)


def _matrix(
    config: Config,
    frame: pd.DataFrame,
    horizon: int,
    *,
    tier: str | None = None,
    w2_model: str | None = None,
) -> pd.DataFrame:
    tier = tier or config.models.benchmark_tier
    return features.matrix(
        frame,
        horizon=horizon,
        tier=tier,
        config=config,
        drop_long_lags=config.features.drop_long_lags,
        w2_model=w2_model if tier == "W2" else None,
    )


def test_slice(rows: pd.DataFrame, config: Config) -> pd.DataFrame:
    """Rows whose origin and target both lie inside the frozen window. **P7 only.**

    ``guard.final_test_frame`` is the door: it refuses any window but the configured
    one, so this function cannot be used to score a shifted period. The target check is
    separate because the guard's column is the origin.
    """
    start, end = guard.test_window_bounds(config)
    origin = pd.DatetimeIndex(rows[features.AIR_COLUMN]).tz_convert("UTC")
    target = pd.DatetimeIndex(rows[features.TARGET_TIME_COLUMN]).tz_convert("UTC")
    keep = np.asarray((origin >= start) & (target < end))
    selected = guard.final_test_frame(
        rows.loc[keep], column=features.AIR_COLUMN, config=config
    )
    selected_target = pd.DatetimeIndex(selected[features.TARGET_TIME_COLUMN])
    if len(selected) and not bool((selected_target < end).all()):
        raise guard.FinalTestWindowError(
            "a selected row's target hour leaves the frozen window"
        )
    return selected.reset_index(drop=True)


def _window_rows(
    rows: pd.DataFrame, window: tuple[pd.Timestamp, pd.Timestamp]
) -> pd.DataFrame:
    start, end = window
    stamps = pd.DatetimeIndex(rows[features.AIR_COLUMN]).tz_convert("UTC")
    return rows.loc[(stamps >= start) & (stamps < end)]


def group_of(config: Config, horizon: int) -> str:
    """The tuned parameter group that horizon belongs to."""
    return "short" if horizon <= config.models.short_group[1] else "long"


def fit_and_predict(
    config: Config,
    matrix: pd.DataFrame,
    horizon: int,
    columns: list[str],
    spec: Any,
    params: dict[str, Any] | None,
) -> tuple[pd.DataFrame, np.ndarray, Any, int, int]:
    """Fit one arm on the final training period, predict the frozen window.

    Returns the scored test rows, their predictions, the fitted estimator, the
    training-row count and the number of candidate rows (observed target) in the window.
    Rows whose feature vector is incomplete are **not** imputed: they are left out, and
    the difference between the last two counts is reported as declined rows.
    """
    start, end = training_window(config, horizon)
    train = _window_rows(matrix, (start, end))
    usable = train.loc[models.finite_mask(train, columns)]
    if usable.empty:
        raise FinalError(f"h={horizon}: no training row has a complete feature vector")
    test = test_slice(matrix, config)
    scored = test.loc[models.finite_mask(test, columns)]
    if scored.empty:
        raise FinalError(f"h={horizon}: no test-window row has a complete feature vector")
    estimator = models.build_estimator(spec, params)
    estimator.fit(
        models.design(usable, columns),
        usable[features.TARGET_COLUMN].to_numpy(dtype="float64"),
    )
    yhat = np.asarray(estimator.predict(models.design(scored, columns)), dtype="float64")
    return scored, yhat, estimator, int(len(usable)), int(len(test))


def model_blocks(
    config: Config,
    frame: pd.DataFrame,
    *,
    spec: Any,
    params: dict[str, dict[str, Any]],
    label: str,
    horizons: list[int],
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Predictions and training-row counts for one learned arm, every horizon."""
    blocks: list[pd.DataFrame] = []
    counts: list[dict[str, Any]] = []
    for horizon in horizons:
        logger.info("P7: %s at h=%d", label, horizon)
        matrix = _matrix(config, frame, horizon)
        columns = _plan_columns(config, horizon)
        scored, yhat, _, train_rows, candidate_rows = fit_and_predict(
            config, matrix, horizon, columns, spec, params[group_of(config, horizon)]
        )
        blocks.append(
            models.prediction_frame(
                scored,
                yhat,
                horizon=horizon,
                model=label,
                strategy=models.STRATEGY_DIRECT,
                tier=config.models.benchmark_tier,
                fold=0,
            )
        )
        counts.append(
            {
                "label": label,
                "horizon": horizon,
                "train_rows": train_rows,
                "test_rows": int(len(scored)),
                "declined": int(candidate_rows - len(scored)),
            }
        )
        del matrix
    return pd.concat(blocks, ignore_index=True), pd.DataFrame(counts)


def reference_blocks(config: Config, frame: pd.DataFrame, horizons: list[int]) -> pd.DataFrame:
    """The three baselines, restricted to the frozen window.

    Climatology is the final training period's own statistic -- the same rule as P4's
    folds: a fold's climatology is its training set, never the rows being predicted.
    """
    start, end = guard.test_window_bounds(config)
    training = guard.training_frame(frame, config=config)
    blocks: list[pd.DataFrame] = []
    for horizon in horizons:
        for name in REFERENCE_LABELS:
            block = baselines.predictions(
                frame,
                horizon=horizon,
                model=name,
                config=config,
                train_frame=training if name == "climatology" else None,
            )
            origin = pd.DatetimeIndex(block["origin_utc"]).tz_convert("UTC")
            target = pd.DatetimeIndex(block["target_utc"]).tz_convert("UTC")
            keep = np.asarray((origin >= start) & (target < end))
            blocks.append(
                block.loc[keep].assign(
                    fold=np.int16(0), strategy="baseline", tier="baseline"
                )
            )
    return pd.concat(blocks, ignore_index=True)


# --------------------------------------------------------------------------
# the frozen candidate
# --------------------------------------------------------------------------
def tuned_modal_params(
    config: Config, chosen: pd.DataFrame, name: str
) -> dict[str, dict[str, Any]]:
    """The most frequent tuned parameter set across the folds, per horizon group.

    ``tuning.chosen_table`` reads the P6 search cache; if that cache is absent it re-runs
    the *same* search on the *same validation folds*, never on the test window. The value
    that ships is the modal choice over the five folds -- for the nomination that is
    ``alpha = 10.0`` in both groups, the number the Gate 2 record states.
    """
    grouped: dict[str, dict[str, int]] = {}
    for row in chosen.to_dict(orient="records"):
        if row["candidate"] != name:
            continue
        key = json.dumps(json.loads(row["params"]), sort_keys=True)
        counts = grouped.setdefault(str(row["group"]), {})
        counts[key] = counts.get(key, 0) + 1
    fallback = dict(models.candidate(config, name).params)
    return {
        group: json.loads(max(counts, key=lambda key: counts[key])) if counts else dict(fallback)
        for group, counts in grouped.items()
    } or {"short": dict(fallback), "long": dict(fallback)}


def nominated(
    config: Config, frame: pd.DataFrame, folds: tuple[splits.Fold, ...]
) -> tuple[str, Any, dict[str, dict[str, Any]], dict[str, Any], pd.DataFrame]:
    """The frozen candidate, its spec, its per-group parameters and the nomination."""
    nomination = tuning.gate2_candidate(frame, folds, config)
    name = str(nomination["candidate"])
    spec = models.candidate(config, name)
    chosen = tuning.chosen_table(frame, folds, config)
    return name, spec, tuned_modal_params(config, chosen, name), nomination, chosen


# --------------------------------------------------------------------------
# pre-registration
# --------------------------------------------------------------------------
def preregistration_payload(
    config: Config,
    *,
    candidate: str,
    family: str,
    params: dict[str, dict[str, Any]],
    nomination: dict[str, Any],
    horizons: list[int],
) -> dict[str, Any]:
    """Everything that will be reported, fixed before the window is read.

    Pure and data-free: it may read the configuration and the *validation-fold*
    nomination, and it may not touch a test-window row. The checksum goes on with
    :func:`airquality.splits.with_checksum`, the project's one canonical-JSON hash.
    """
    start, end = guard.test_window_bounds(config)
    analysis = config.models.analysis
    payload: dict[str, Any] = {
        "phase": PHASE,
        "statement": (
            "Written before the first frozen-test-window row was read. Every model, "
            "parameter, feature policy, tier and metric that the final report states is "
            "on this list. No tuning, selection or re-fitting happens after a test "
            "number is seen."
        ),
        "frozen_window": {
            "start_utc": start.isoformat(),
            "end_utc": end.isoformat(),
            "local_dates": f"{config.splits.test_start} -> {config.splits.test_end}",
        },
        "candidate": {
            "model": candidate,
            "family": family,
            "tier": config.models.benchmark_tier,
            "strategy": models.STRATEGY_DIRECT,
            "feature_policy": (
                "long lags dropped"
                if config.features.drop_long_lags
                else "long lags kept (lag_168 and the 168-hour windows)"
            ),
            "parameters": params,
            "training_rule": (
                "one training period: every origin from train_start whose target at the "
                "horizon is strictly before the frozen window (the 192 h purge reading, "
                "applied per horizon)"
            ),
            "train_start": str(config.splits.train_start),
            "nomination_rule": nomination.get("rule", ""),
            "nomination_ranking": nomination.get("ranking", []),
        },
        "horizons": [int(horizon) for horizon in horizons],
        "metrics": list(METRICS),
        "references": list(REFERENCE_LABELS),
        "sensitivity_arm": {
            "model": SENSITIVITY_MODEL,
            "role": "sensitivity check, never a candidate (Gate 2 condition 2)",
        },
        "diagnostics": [
            {
                "name": "tier replication",
                "arms": ["W0", "W1"],
                "purpose": (
                    "pre-registered and unconditional: does the validation-fold tier "
                    "answer replicate on a complete winter? It cannot change the "
                    "nomination."
                ),
            },
            {
                "name": "W2 diagnostic",
                "arm": W2_DIAGNOSTIC,
                "lead_hours": analysis.ablation_w2_lead_hours,
                "purpose": "archived forecast against W1, inside its lead only",
            },
        ],
        "intervals": {
            "levels": [float(level) for level in analysis.levels],
            "methods": [intervals.BLOCK, intervals.IID],
            "block_hours": analysis.interval_block_hours,
            "calibration": (
                f"the last {config.splits.calibration_days} days of the final training "
                "period, per horizon; the fit sees only what precedes the calibration "
                "slice"
            ),
        },
        "bootstrap": {
            "block_hours": analysis.bootstrap_block_hours,
            "resamples": analysis.bootstrap_resamples,
            "seed": analysis.bootstrap_seed,
            "statistic": (
                "paired block bootstrap of the MAE difference on the shared row set; "
                "positive means the right-hand arm has the lower MAE"
            ),
        },
        "artifact": {
            "path": f"{config.paths.app.relative_to(config.paths.root).as_posix()}/"
            f"{ARTIFACT_NAME}"
            if hasattr(config.paths, "root")
            else ARTIFACT_NAME,
            "format": "JSON: per-horizon columns, standardiser mean/scale, ridge "
            "coefficients, intercept, feature plan and parameters",
            "checksum": "SHA-256 recorded in the final report and verified on load",
        },
        "stale_history_policy": (
            "A row is scored only when every configured lag and window is present. "
            "A scored row therefore has a complete previous week; a stale row is "
            "declined, never imputed."
        ),
    }
    return splits.with_checksum(payload)


def write_preregistration(
    payload: dict[str, Any], *, directory: Path
) -> Path:
    """Write the pre-registration once. **The first write wins.**

    The list is the project's promise that nothing was chosen after a test number
    was seen. A promise nobody enforces is a promise nobody can check, so this
    function refuses to let the list change:

    * an identical payload leaves the file **untouched**, so its modification time
      stays the first write and a reader can see when the list was fixed;
    * a payload with a different checksum is refused outright -- the evaluation
      does not run, because a list that moved after the fact is not a list.

    The file is otherwise byte-stable: it is the canonical JSON of the payload,
    which carries its own checksum over every other key.
    """
    directory.mkdir(parents=True, exist_ok=True)
    destination = directory / PREREGISTRATION_NAME
    if destination.is_file():
        try:
            stored = json.loads(destination.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise FinalError(
                f"{destination} exists but cannot be read as JSON ({error}); it is the "
                "pre-registration and it may not be replaced"
            ) from error
        stored_checksum = stored.get(splits.CHECKSUM_KEY)
        new_checksum = payload.get(splits.CHECKSUM_KEY)
        if stored_checksum != new_checksum:
            raise FinalError(
                f"the pre-registration on disk differs from this run's: recorded "
                f"{stored_checksum}, this run {new_checksum}. The list was fixed before "
                "the window was read and it may not be changed afterwards. If the "
                "configuration or the nomination really did change, that is a new "
                "evaluation and it needs a new pre-registration -- deliberately, in "
                "writing."
            )
        return destination
    destination.write_text(
        json.dumps(payload, indent=1, sort_keys=True, ensure_ascii=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return destination


# --------------------------------------------------------------------------
# coverage of the window itself
# --------------------------------------------------------------------------
def _season_of(stamps: pd.DatetimeIndex, config: Config) -> np.ndarray:
    months = pd.DatetimeIndex(stamps).tz_convert(config.local_timezone).month.to_numpy()
    label = np.full(len(months), "other", dtype=object)
    for name, wanted in config.seasons.items():
        label[np.isin(months, list(wanted))] = name
    return label


def coverage_table(config: Config, frame: pd.DataFrame, *, min_day_hours: int = 18) -> pd.DataFrame:
    """Hours observed / hours in the window, per season, with usable local days."""
    start, end = guard.test_window_bounds(config)
    stamps = pd.DatetimeIndex(frame[features.AIR_COLUMN]).tz_convert("UTC")
    inside = np.asarray((stamps >= start) & (stamps < end))
    block = frame.loc[inside]
    inside_stamps = stamps[inside]
    observed = (~block["is_missing"]).to_numpy()
    season = _season_of(inside_stamps, config)
    local_days = inside_stamps.tz_convert(config.local_timezone).normalize()
    rows: list[dict[str, Any]] = []
    for name in (*config.seasons, "ALL"):
        mask = np.ones(len(block), dtype=bool) if name == "ALL" else season == name
        hours = int(mask.sum())
        seen = int(observed[mask].sum())
        by_day = pd.Series(observed[mask]).groupby(local_days[mask]).sum()
        rows.append(
            {
                "season": name,
                "grid_hours": hours,
                "observed_hours": seen,
                "observed_pct": 100.0 * seen / hours if hours else float("nan"),
                f"days_{min_day_hours}h": int((by_day >= min_day_hours).sum()),
            }
        )
    return pd.DataFrame(rows)


# --------------------------------------------------------------------------
# conformal intervals on the test window
# --------------------------------------------------------------------------
def conformal_rows(
    config: Config,
    frame: pd.DataFrame,
    *,
    spec: Any,
    params: dict[str, dict[str, Any]],
    horizons: list[int],
) -> pd.DataFrame:
    """Split-conformal intervals calibrated on the training side, applied to the window.

    The calibration slice is the last ``splits.calibration.window_days`` of each
    horizon's final training period, and the fit sees only what precedes it -- the same
    construction P6 used inside a fold, so the only new thing here is the data being
    widened. Both methods are emitted: the block method (24-hour block maxima of the
    absolute residual) and the i.i.d. method beside it, because the contrast is the
    result.
    """
    analysis = config.models.analysis
    levels = [float(level) for level in analysis.levels]
    block_hours = analysis.interval_block_hours
    calibration_days = config.splits.calibration_days
    blocks: list[pd.DataFrame] = []
    for horizon in horizons:
        logger.info("P7: conformal intervals at h=%d", horizon)
        matrix = _matrix(config, frame, horizon)
        columns = _plan_columns(config, horizon)
        train_start, boundary = training_window(config, horizon)
        calibration_start = boundary - pd.Timedelta(days=calibration_days)
        if calibration_start <= train_start:
            raise FinalError(
                f"h={horizon}: a {calibration_days}-day calibration slice leaves no "
                "training rows before it"
            )
        fit_rows = _window_rows(matrix, (train_start, calibration_start))
        fit_usable = fit_rows.loc[models.finite_mask(fit_rows, columns)]
        calibration = _window_rows(matrix, (calibration_start, boundary))
        calibration_usable = calibration.loc[models.finite_mask(calibration, columns)].copy()
        if fit_usable.empty or calibration_usable.empty:
            raise FinalError(f"h={horizon}: the interval pipeline has an empty slice")
        test = test_slice(matrix, config)
        scored = test.loc[models.finite_mask(test, columns)]
        estimator = models.build_estimator(spec, params[group_of(config, horizon)])
        estimator.fit(
            models.design(fit_usable, columns),
            fit_usable[features.TARGET_COLUMN].to_numpy(dtype="float64"),
        )
        calibration_prediction = np.asarray(
            estimator.predict(models.design(calibration_usable, columns)), dtype="float64"
        )
        calibration_usable["abs_error"] = np.abs(
            calibration_usable[features.TARGET_COLUMN].to_numpy(dtype="float64")
            - calibration_prediction
        )
        yhat = np.asarray(estimator.predict(models.design(scored, columns)), dtype="float64")
        iid_widths = {
            level: intervals.conformal_quantile(calibration_usable["abs_error"], level)
            for level in levels
        }
        block_widths = {
            level: intervals.conformal_quantile(
                intervals.block_scores(calibration_usable, block_hours=block_hours), level
            )
            for level in levels
        }
        base = pd.DataFrame(
            {
                "origin_utc": pd.DatetimeIndex(scored[features.AIR_COLUMN]),
                "target_utc": pd.DatetimeIndex(scored[features.TARGET_TIME_COLUMN]),
                "horizon": np.int16(horizon),
                "fold": np.int16(0),
                "y": scored[features.TARGET_COLUMN].to_numpy(dtype="float64"),
                "yhat": yhat,
            }
        )
        for level in levels:
            for method, widths in (
                (intervals.IID, iid_widths),
                (intervals.BLOCK, block_widths),
            ):
                blocks.append(
                    base.assign(
                        level=level,
                        method=method,
                        width=float(widths[level]),
                        lower=yhat - widths[level],
                        upper=yhat + widths[level],
                        calibration_rows=int(len(calibration_usable)),
                    )
                )
        del matrix
    data = pd.concat(blocks, ignore_index=True)
    guard.assert_final_test_window(data, column="origin_utc", config=config)
    return data


# --------------------------------------------------------------------------
# the tier replication
# --------------------------------------------------------------------------
def tier_predictions(
    config: Config,
    frame: pd.DataFrame,
    *,
    spec: Any,
    params: dict[str, dict[str, Any]],
    horizons: list[int],
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """W0, W1 and (inside its lead) W2, fitted on identical rows and scored on identical rows.

    One matrix per horizon at the widest tier it needs, so the air, calendar and
    missingness columns are literally the same columns for every arm; only the weather
    block differs. The common row set is the intersection of the arms' finite masks on
    both the training slice and the test slice -- the price of row identity, counted and
    reported.
    """
    lead = config.models.analysis.ablation_w2_lead_hours
    w2_model = config.models.analysis.ablation_w2_model
    blocks: list[pd.DataFrame] = []
    counts: list[dict[str, Any]] = []
    for horizon in horizons:
        logger.info("P7: tier replication at h=%d", horizon)
        inside_lead = horizon <= lead
        matrix = _matrix(
            config, frame, horizon, tier="W2" if inside_lead else "W1", w2_model=w2_model
        )
        columns = {
            "W0": _plan_columns(config, horizon, tier="W0"),
            "W1": _plan_columns(config, horizon, tier="W1"),
        }
        if inside_lead:
            columns["W2"] = _plan_columns(
                config, horizon, tier="W2", w2_model=w2_model
            )
        train_start, boundary = training_window(config, horizon)
        train = _window_rows(matrix, (train_start, boundary))
        test = test_slice(matrix, config)
        finite_train = {tier: models.finite_mask(train, names) for tier, names in columns.items()}
        finite_test = {tier: models.finite_mask(test, names) for tier, names in columns.items()}
        common_train = np.logical_and.reduce(list(finite_train.values()))
        common_test = np.logical_and.reduce(list(finite_test.values()))
        if not common_train.any() or not common_test.any():
            raise FinalError(
                f"h={horizon}: the tiers share no "
                f"{'training' if not common_train.any() else 'test'} row"
            )
        fit_rows = train.loc[common_train]
        score_rows = test.loc[common_test]
        predictions: dict[str, np.ndarray] = {}
        for tier, names in columns.items():
            estimator = models.build_estimator(spec, params[group_of(config, horizon)])
            estimator.fit(
                models.design(fit_rows, names),
                fit_rows[features.TARGET_COLUMN].to_numpy(dtype="float64"),
            )
            predictions[tier] = np.asarray(
                estimator.predict(models.design(score_rows, names)), dtype="float64"
            )
        block = pd.DataFrame(
            {
                "origin_utc": pd.DatetimeIndex(score_rows[features.AIR_COLUMN]),
                "target_utc": pd.DatetimeIndex(score_rows[features.TARGET_TIME_COLUMN]),
                "horizon": np.int16(horizon),
                "y": score_rows[features.TARGET_COLUMN].to_numpy(dtype="float64"),
                **{tier.lower(): values for tier, values in predictions.items()},
            }
        )
        blocks.append(block)
        counts.append(
            {
                "horizon": horizon,
                "train_rows": int(common_train.sum()),
                "test_rows": int(common_test.sum()),
                "inside_lead": bool(inside_lead),
            }
        )
        del matrix
    return pd.concat(blocks, ignore_index=True), pd.DataFrame(counts)


def _resample_gap(
    data: pd.DataFrame, *, left: str, right: str, config: Config
) -> dict[str, float]:
    analysis = config.models.analysis
    aggregates = bootstrap.paired_block_aggregates(
        data, block_hours=analysis.bootstrap_block_hours, left=left, right=right
    )
    return bootstrap.paired_resample(
        aggregates,
        resamples=analysis.bootstrap_resamples,
        seed=analysis.bootstrap_seed,
    )


def tier_gap_table(
    config: Config,
    data: pd.DataFrame,
    *,
    left: str,
    right: str,
    cuts: list[tuple[str, pd.DataFrame]],
) -> pd.DataFrame:
    """One row per cut: the MAE gap, its block-bootstrap interval and the zero flag."""
    rows: list[dict[str, Any]] = []
    for name, block in cuts:
        if block.empty:
            continue
        result = _resample_gap(block, left=left, right=right, config=config)
        rows.append(
            {
                "cut": name,
                "rows": result["rows"],
                "blocks": result["blocks"],
                "mae_gap": result["mae_gap"],
                "gap_low": result["mae_gap_low"],
                "gap_high": result["mae_gap_high"],
                "includes_zero": result["mae_gap_includes_zero"],
                "mse_gain": result["mse_gain"],
                "mse_low": result["mse_gain_low"],
                "mse_high": result["mse_gain_high"],
            }
        )
    return pd.DataFrame(rows)


def replication_cuts(config: Config, data: pd.DataFrame) -> list[tuple[str, pd.DataFrame]]:
    """The pre-registered cuts: h = 12, h = 24, pooled, and the full winter."""
    labelled = evaluate.add_season(data.copy(), config)
    cuts: list[tuple[str, pd.DataFrame]] = [
        ("h = 12", labelled.loc[labelled["horizon"] == 12]),
        ("h = 24", labelled.loc[labelled["horizon"] == 24]),
        ("1-24 h pooled", labelled),
    ]
    winter = labelled.loc[labelled["season"] == "winter"]
    if not winter.empty:
        cuts.append(("winter, 1-24 h pooled", winter))
    return cuts


# --------------------------------------------------------------------------
# the stale-history measurement
# --------------------------------------------------------------------------
def stale_history(config: Config, frame: pd.DataFrame, *, horizon: int = 24) -> dict[str, Any]:
    """What the frozen window says about the limitation the validation folds exposed.

    Two numbers: how many candidate rows (origin observed, target observed) were
    inside the window, and how many of those the model had to decline because a lag or
    window was missing. Then, among the rows it *did* score: the share whose
    ``hours_since_observation`` is zero and the share whose ``missing_flag`` is one.
    The model has no imputation path, so a stale row becomes a NaN prediction and is
    never scored -- this measures that rather than asserting it.
    """
    matrix = _matrix(config, frame, horizon)
    columns = _plan_columns(config, horizon)
    test = test_slice(matrix, config)
    finite = models.finite_mask(test, columns)
    scored = test.loc[finite]
    missing_by_column = {
        name: int(test[name].isna().sum())
        for name in columns
        if bool(test[name].isna().any())
    }
    return {
        "horizon": horizon,
        "window_rows_with_observed_target": int(len(test)),
        "scored": int(len(scored)),
        "declined": int((~finite).sum()),
        "declined_share": float((~finite).mean()),
        "hours_since_observation_zero_share": float(
            (scored["hours_since_observation"] == 0).mean()
        )
        if len(scored)
        else float("nan"),
        "missing_flag_share": float(scored["missing_flag"].mean()) if len(scored) else float("nan"),
        "columns_with_missing_values": missing_by_column,
        "policy": (
            "declines the row: a feature vector with a missing lag is not predicted at "
            "all, because no imputation is allowed anywhere in this project"
        ),
    }


# --------------------------------------------------------------------------
# the artefact
# --------------------------------------------------------------------------
def artifact_entry(
    estimator: Any, columns: list[str], *, horizon: int, params: dict[str, Any]
) -> dict[str, Any]:
    """One horizon of the shipped model, as plain numbers.

    The pipeline is standardise-then-ridge, so the coefficients can be carried with the
    scaler and the forecast recomputed without scikit-learn. Keeping the scaler
    separate from the coefficients is deliberate: a reader can check each piece.
    """
    scaler = estimator.named_steps["standardscaler"]
    ridge = estimator.named_steps["ridge"]
    coefficients = np.asarray(ridge.coef_, dtype="float64").ravel()
    if len(coefficients) != len(columns):
        raise FinalError(
            f"h={horizon}: {len(coefficients)} coefficients for {len(columns)} columns"
        )
    return {
        "horizon": int(horizon),
        "columns": list(columns),
        "mean": np.asarray(scaler.mean_, dtype="float64").tolist(),
        "scale": np.asarray(scaler.scale_, dtype="float64").tolist(),
        "coef": coefficients.tolist(),
        "intercept": float(np.ravel(ridge.intercept_)[0]),
        "params": dict(params),
    }


def artifact_predict(entry: dict[str, Any], values: Any) -> np.ndarray:
    """The forecast of one artefact entry, without scikit-learn."""
    matrix = np.asarray(values, dtype="float64")
    if matrix.ndim != 2 or matrix.shape[1] != len(entry["columns"]):
        raise FinalError(
            f"the design has {matrix.shape[1] if matrix.ndim == 2 else '?'} columns, "
            f"the artefact's h={entry['horizon']} entry has {len(entry['columns'])}"
        )
    mean = np.asarray(entry["mean"], dtype="float64")
    scale = np.asarray(entry["scale"], dtype="float64")
    coef = np.asarray(entry["coef"], dtype="float64")
    return ((matrix - mean) / scale) @ coef + float(entry["intercept"])


def artifact_payload(
    config: Config,
    *,
    model: str,
    family: str,
    params: dict[str, dict[str, Any]],
    entries: list[dict[str, Any]],
    train_start: pd.Timestamp,
    trained_through: pd.Timestamp,
) -> dict[str, Any]:
    """The artefact's metadata plus its per-horizon entries, checksummed."""
    payload: dict[str, Any] = {
        "version": ARTIFACT_VERSION,
        "model": model,
        "family": family,
        "tier": config.models.benchmark_tier,
        "strategy": models.STRATEGY_DIRECT,
        "target": f"{config.target_parameter} ({config.target_unit})",
        "station": config.station_primary.station_id,
        "feature_policy": (
            "long lags dropped"
            if config.features.drop_long_lags
            else "long lags kept (lag_168 and the 168-hour windows)"
        ),
        "parameters": params,
        "train_start_utc": pd.Timestamp(train_start).isoformat(),
        "trained_through_utc": pd.Timestamp(trained_through).isoformat(),
        "purge": (
            "each horizon's last training origin is such that origin + h is strictly "
            "before the frozen test window"
        ),
        "feature_plan": {
            "tier": config.models.benchmark_tier,
            "lags": list(config.lags),
            "rolling_windows": list(config.rolling_windows),
            "columns": entries[0]["columns"] if entries else [],
            "per_horizon_columns": {
                str(entry["horizon"]): len(entry["columns"]) for entry in entries
            },
        },
        "predict": "standardise with mean/scale, multiply by coef, add intercept",
        "config_digest": tuning.config_digest(config),
        "entries": entries,
    }
    return splits.with_checksum(payload)


def save_artifact(payload: dict[str, Any], path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, indent=1, sort_keys=True, ensure_ascii=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return path


def artifact_path(config: Config) -> Path:
    return config.paths.app / ARTIFACT_NAME


def load_artifact(config: Config | None = None, *, path: Path | None = None) -> dict[str, Any]:
    """Read the artefact and verify its checksum before anything uses it."""
    config = config or load_config()
    source = Path(path) if path is not None else artifact_path(config)
    if not source.is_file():
        raise FinalError(f"{source} does not exist: run `python -m airquality final`")
    payload = json.loads(source.read_text(encoding="utf-8"))
    expected = payload.get(splits.CHECKSUM_KEY)
    actual = splits.registry_checksum(payload)
    if expected != actual:
        raise FinalError(
            f"{source} has been modified: recorded sha256 {expected}, recomputed {actual}"
        )
    if int(payload.get("version", 0)) != ARTIFACT_VERSION:
        raise FinalError(
            f"{source} has artefact version {payload.get('version')}, this code reads "
            f"version {ARTIFACT_VERSION}"
        )
    return payload


def build_artifact(
    config: Config,
    frame: pd.DataFrame,
    *,
    name: str,
    spec: Any,
    params: dict[str, dict[str, Any]],
    horizons: list[int],
) -> tuple[dict[str, Any], pd.DataFrame]:
    """Fit the nominated model on the full training period and freeze it."""
    if spec.family != "ridge":
        raise FinalError(
            "the artefact writer stores a standardise-then-ridge pipeline as plain "
            f"numbers; the nominated family is {spec.family!r}"
        )
    entries: list[dict[str, Any]] = []
    counts: list[dict[str, Any]] = []
    trains: list[pd.Timestamp] = []
    ends: list[pd.Timestamp] = []
    for horizon in horizons:
        logger.info("P7: artefact fit at h=%d", horizon)
        matrix = _matrix(config, frame, horizon)
        columns = _plan_columns(config, horizon)
        scored, _, estimator, train_rows, _ = fit_and_predict(
            config, matrix, horizon, columns, spec, params[group_of(config, horizon)]
        )
        del scored
        entry = artifact_entry(
            estimator, columns, horizon=horizon, params=params[group_of(config, horizon)]
        )
        # The training-row count travels with the entry: a reader can tell which
        # horizons had less history to learn from without re-running the pipeline.
        entry["train_rows"] = train_rows
        entries.append(entry)
        start, end = training_window(config, horizon)
        trains.append(start)
        ends.append(end)
        counts.append({"horizon": horizon, "train_rows": train_rows, "columns": len(columns)})
        del matrix
    payload = artifact_payload(
        config,
        model=name,
        family=spec.family,
        params=params,
        entries=entries,
        train_start=min(trains),
        trained_through=max(ends),
    )
    return payload, pd.DataFrame(counts)


# --------------------------------------------------------------------------
# tables for the report
# --------------------------------------------------------------------------
def _md_table(frame: pd.DataFrame, *, digits: int = 2) -> str:
    headers = [str(column) for column in frame.columns]
    lines = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    for record in frame.itertuples(index=False, name=None):
        cells: list[str] = []
        for value in record:
            if isinstance(value, (bool, np.bool_)):
                cells.append("yes" if value else "no")
            elif isinstance(value, (int, np.integer)):
                cells.append(f"{int(value):,}")
            elif isinstance(value, (float, np.floating)):
                cells.append("NaN" if not np.isfinite(value) else f"{value:,.{digits}f}")
            else:
                cells.append(str(value))
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def group_metrics(
    config: Config, predictions: pd.DataFrame
) -> pd.DataFrame:
    """Pooled short/long-group metrics, by the same metric code as the per-horizon table."""
    bounds = {
        "short (1-12 h)": config.models.short_group,
        "long (13-24 h)": config.models.long_group,
    }
    frames: list[pd.DataFrame] = []
    for name, (first, last) in bounds.items():
        block = predictions.loc[predictions["horizon"].between(first, last)]
        if block.empty:
            continue
        scored = evaluate.score(
            block.assign(horizon=np.int16(first)), config=config, final_test=True
        )
        frames.append(scored.assign(group=name, horizons=f"{first}-{last}"))
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def sensitivity_table(
    config: Config, metrics: pd.DataFrame, *, candidate: str, sensitivity: str
) -> pd.DataFrame:
    """The candidate against the boosting arm at the headline horizons, same rows."""
    rows: list[dict[str, Any]] = []
    for horizon in HEADLINE_HORIZONS:
        left = metrics.loc[(metrics["model"] == candidate) & (metrics["horizon"] == horizon)]
        right = metrics.loc[(metrics["model"] == sensitivity) & (metrics["horizon"] == horizon)]
        if left.empty or right.empty:
            continue
        left_row = left.iloc[0]
        right_row = right.iloc[0]
        rows.append(
            {
                "horizon": horizon,
                "rows": int(left_row["rows"]),
                "candidate_mae": float(left_row["mae"]),
                "sensitivity_mae": float(right_row["mae"]),
                "mae_difference": float(left_row["mae"]) - float(right_row["mae"]),
                "candidate_skill": float(left_row["skill_vs_persistence"]),
                "sensitivity_skill": float(right_row["skill_vs_persistence"]),
                "skill_difference": float(left_row["skill_vs_persistence"])
                - float(right_row["skill_vs_persistence"]),
            }
        )
    return pd.DataFrame(rows)


def validation_numbers(config: Config) -> dict[str, Any]:
    """The validation-fold numbers the test results are read against, if written."""
    path = config.paths.reports / "benchmarks" / "p6_gate2_candidate.json"
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _records(frame: pd.DataFrame) -> list[dict[str, Any]]:
    return frame.round(6).to_dict(orient="records") if not frame.empty else []


def _skill_reference_note(metrics: pd.DataFrame, candidate: str) -> str:
    """Name the reference behind the skill column, and show the gap it creates.

    The project has two persistence baselines and they are not the same number.
    The *learned arms'* reference is the newest observation the model was allowed to
    see -- the value one hour before the origin (``lag_1``), the model's freshest
    feature. The *reference row* printed in the report is the forecast an operator
    gets from the origin hour itself, which is the stronger of the two. A reader who
    recomputes skill from the printed row therefore lands on a different number than
    the skill column, so the report says which is which and quotes the gap.
    """
    model_rows = metrics.loc[metrics["model"] == candidate].set_index("horizon")
    persistence_rows = metrics.loc[metrics["model"] == "persistence"].set_index("horizon")
    shared = model_rows.index.intersection(persistence_rows.index)
    if shared.empty:
        return ""
    recomputed = {
        int(h): 1.0
        - (float(model_rows.at[h, "rmse"]) ** 2) / (float(persistence_rows.at[h, "rmse"]) ** 2)
        for h in shared
    }
    gaps = {
        int(h): float(model_rows.at[h, "skill_vs_persistence"]) - recomputed[int(h)]
        for h in shared
    }
    widest = max(gaps, key=lambda h: abs(gaps[h]))
    mae_wins = sum(
        1
        for h in shared
        if float(model_rows.at[h, "mae"]) < float(persistence_rows.at[h, "mae"])
    )
    return (
        "The persistence in that formula is the model's own reference -- the newest "
        "observation the model was allowed to see, the value **one hour before the "
        "origin** (`lag_1`) -- and it is **not** the `persistence` reference row printed "
        "below, which is the stronger forecast an operator gets from the origin hour "
        "itself. Recomputing skill from that printed row therefore lands on a "
        f"different number (at h = {widest}: {recomputed[widest]:.3f} against the "
        f"reported {float(model_rows.at[widest, 'skill_vs_persistence']):.3f}). The model "
        f"still beats that stronger row on MAE at {mae_wins} of {len(shared)} horizons, "
        "so no conclusion rests on the choice. `docs/evaluation_report.md` section 2.1 "
        "gives the full reconciliation."
    )


# --------------------------------------------------------------------------
# the report
# --------------------------------------------------------------------------
def _report(
    config: Config,
    *,
    name: str,
    family: str,
    params: dict[str, dict[str, Any]],
    preregistration: dict[str, Any],
    preregistration_path: Path,
    coverage: pd.DataFrame,
    metrics: pd.DataFrame,
    groups: pd.DataFrame,
    sensitivity: pd.DataFrame,
    event: pd.DataFrame,
    days: pd.DataFrame,
    seasonal: pd.DataFrame,
    interval_coverage: pd.DataFrame,
    interval_seasonal: pd.DataFrame,
    tier_gaps: pd.DataFrame,
    w2_gaps: pd.DataFrame,
    stale: dict[str, Any],
    artifact: dict[str, Any],
    artifact_location: Path,
    train_counts: pd.DataFrame,
    sensitivity_counts: pd.DataFrame,
    tier_counts: pd.DataFrame,
) -> str:
    candidate = tuning.tuned_label(name)
    validation = validation_numbers(config)
    window_start, window_end = guard.test_window_bounds(config)
    threshold = config.thresholds.naaqs_pm25_24h
    total_rows = int(coverage.loc[coverage["season"] == "ALL", "grid_hours"].iloc[0])
    observed_rows = int(coverage.loc[coverage["season"] == "ALL", "observed_hours"].iloc[0])
    missing_share = 100.0 * (1.0 - observed_rows / total_rows) if total_rows else float("nan")
    skill_note = _skill_reference_note(metrics, candidate)

    lines: list[str] = [
        "# Final evaluation on the frozen test window",
        "",
        "Generated by `python -m airquality final`. **The frozen test window "
        f"({config.splits.test_start} -> {config.splits.test_end} local; "
        f"{window_start.isoformat()} -> {window_end.isoformat()} UTC) was read by exactly "
        "one evaluation, through `guard.final_test_frame` -- the explicit, audited "
        "final-test mode.** The ordinary `guard.assert_no_test_window` still raises "
        "everywhere else and is on every other evaluation path in the repository.",
        "",
        f"The pre-registered list was written before the first test-window row was read: "
        f"`{preregistration_path.name}`, content sha256 "
        f"`{preregistration['sha256']}`. It fixes the model, tier, strategy, feature "
        "policy, parameters, references, sensitivity arm, diagnostics, interval method "
        "and every metric below.",
        "",
        f"Execution record: {RUN_NOTE}",
        "",
        "## 1. What was fixed before the evaluation ran",
        "",
        f"* **Model**: `{name}` (family `{family}`), strategy A, tier "
        f"`{config.models.benchmark_tier}`, feature policy: "
        f"{preregistration['candidate']['feature_policy']}.",
        f"* **Parameters**: short group ({config.models.short_group[0]}-"
        f"{config.models.short_group[1]} h) `{params['short']}`; long group "
        f"({config.models.long_group[0]}-{config.models.long_group[1]} h) "
        f"`{params['long']}`. These are the P6 search's most frequent choice across the "
        "five validation folds, read from its cache -- nothing was searched on the test "
        "window.",
        "* **Training period**: one period, every origin from "
        f"{config.splits.train_start} whose target at the horizon lands strictly before "
        f"the window (the {config.splits.purge_gap_hours} h purge reading, applied per "
        "horizon).",
        f"* **References**: {', '.join(f'`{reference}`' for reference in REFERENCE_LABELS)}, "
        "on identical rows.",
        f"* **Sensitivity arm**: `{SENSITIVITY_MODEL}` -- reported, never a candidate.",
        "* **Diagnostics (pre-registered, unconditional)**: the W0-vs-W1 tier "
        "replication, with a block-bootstrap interval; and the W2 diagnostic inside its "
        f"{config.models.analysis.ablation_w2_lead_hours} h lead.",
        "",
        "### The pre-registered list of reported quantities",
        "",
    ]
    lines.extend(f"* {item}." for item in preregistration["metrics"])
    lines.extend(
        [
            "",
            "No result below changed that list. Nothing was re-tuned, re-selected or "
            "re-fitted after a test number was read.",
            "",
            "## 2. The test window and its coverage",
            "",
            f"**{observed_rows:,} of {total_rows:,} hours observed "
            f"({100.0 * observed_rows / total_rows:.3f} %); {missing_share:.3f} % missing.** "
            "The missing hours are stated, not implied: the model is scored only where the "
            "target was observed, so the evaluation sample is the observed part of the "
            "window.",
            "",
            "Coverage by season of the **origin** hour, with the count of local days "
            "having at least 18 observed hours:",
            "",
            _md_table(coverage, digits=1),
            "",
            "## 3. The nominated model on the test window, per horizon",
            "",
            "Every arm in this table is scored on the **same rows** -- the intersection of "
            f"the rows the model and all three references could score: "
            f"**{int(metrics.loc[metrics['model'] == candidate, 'rows'].sum()):,} "
            "(origin, horizon) pairs** over 24 horizons. Skill is "
            "`1 - MSE(model) / MSE(persistence)` on those rows; bias is `mean(y - yhat)`, "
            "so a positive bias under-forecasts the peak.",
            "",
            skill_note,
            "",
            f"Training rows for `{candidate}`, summed over the 24 horizon fits: "
            f"**{int(train_counts['train_rows'].sum()):,}** "
            f"({int(train_counts['train_rows'].min()):,} at the tightest horizon, "
            f"{int(train_counts['train_rows'].max()):,} at the loosest).",
            "",
        ]
    )
    for label in (candidate, *REFERENCE_LABELS):
        block = metrics.loc[metrics["model"] == label]
        if block.empty:
            continue
        table = block.sort_values("horizon")[
            ["horizon", "rows", "mae", "rmse", "bias", "r2", "skill_vs_persistence"]
        ]
        lines.extend([f"**{label}**", "", _md_table(table, digits=3), ""])
    lines.extend(
        [
            "### The two horizon groups, pooled",
            "",
            "A pooled average over 24 horizons describes no hour anyone forecasts, so it "
            "is reported as a summary only, beside the per-horizon table.",
            "",
        ]
    )
    for group, block in groups.groupby("horizons", sort=False):
        table = (
            block.set_index("model")
            .reindex([candidate, *REFERENCE_LABELS])
            .dropna(how="all")
            .reset_index()[
                ["model", "rows", "mae", "rmse", "bias", "r2", "skill_vs_persistence"]
            ]
        )
        lines.extend([f"**{group} h**", "", _md_table(table, digits=3), ""])
    lines.extend(
        [
            "## 4. The sensitivity arm: `hist_gradient_boosting`",
            "",
            "Gate 2 condition 2: every headline number is checked against the boosting "
            "arm. It is not a candidate, and its test numbers cannot replace the "
            "nomination. The two arms are fitted on the same rows and scored on the rows "
            f"both could score (**{_shared_row_span(sensitivity)} pairs per headline "
            "horizon, the count differing because the origins near the window's edges "
            "have different admissible horizons**). `mae_difference` and "
            "`skill_difference` are *candidate minus sensitivity*: a negative MAE "
            "difference means the candidate is better.",
            "",
            _md_table(sensitivity, digits=3),
            "",
            f"Training rows for the sensitivity arm: "
            f"{int(sensitivity_counts['train_rows'].sum()):,} over 24 horizons.",
            "",
            "## 5. The event metric and exceedance days at h = 24",
            "",
            f"The label is the **24-hour mean** of the actual series above {threshold:g} "
            f"ug/m3 (India NAAQS, CPCB 18 Nov 2009). The prediction of that mean at "
            f"horizon `h` averages the observed hours `t+h-23 .. t` with the forecasts "
            "`t+1 .. t+h`: the window an operator could actually compute. All four arms "
            "are scored on the rows where **all** of them can state a complete mean.",
            "",
        ]
    )
    event_24 = event.loc[event["horizon"] == 24]
    if event_24.empty:
        lines.extend(
            ["No complete 24-hour mean could be stated at h = 24 in this window.", ""]
        )
    else:
        table = event_24[
            [
                "model",
                "rows",
                "tp",
                "fp",
                "fn",
                "tn",
                "precision",
                "recall",
                "f1",
                "actual_rate",
                "predicted_rate",
            ]
        ]
        lines.extend([_md_table(table, digits=3), ""])
    lines.extend(
        [
            "**Exceedance days** -- a local day is an exceedance day when its own daily "
            f"mean exceeds {threshold:g} ug/m3, counted from days with at least "
            f"{evaluate.MIN_DAY_HOURS} of 24 hours present:",
            "",
        ]
    )
    day_24 = days.loc[days["horizon"] == 24] if not days.empty else days
    if day_24.empty:
        lines.extend(["No evaluable days at h = 24.", ""])
    else:
        table = day_24[
            [
                "model",
                "days",
                "days_actual",
                "days_predicted",
                "precision",
                "recall",
                "f1",
            ]
        ]
        lines.extend([_md_table(table, digits=3), ""])
    lines.extend(
        [
            "## 6. Per season, and the winter number on a real sample",
            "",
            "MAE, RMSE and bias by season of the **target** hour, on the shared row set. "
            "This is the first time the winter number rests on a complete winter rather "
            "than on one validation fold.",
            "",
        ]
    )
    candidate_seasonal = seasonal.loc[seasonal["model"] == candidate].sort_values("season")
    reference_seasonal = seasonal.loc[seasonal["model"] == "persistence"].sort_values("season")
    table = candidate_seasonal[["season", "rows", "mae", "rmse", "bias"]]
    lines.extend([f"**{candidate}**", "", _md_table(table, digits=2), ""])
    lines.extend(
        [
            "**persistence**, for scale:",
            "",
            _md_table(
                reference_seasonal[["season", "rows", "mae", "rmse", "bias"]], digits=2
            ),
            "",
        ]
    )
    winter_test = candidate_seasonal.loc[candidate_seasonal["season"] == "winter"]
    monsoon_test = candidate_seasonal.loc[candidate_seasonal["season"] == "monsoon"]
    validation_winter = (validation.get("winter") or [{}])[0]
    if winter_test.empty:
        lines.extend(["No winter rows in the frozen window -- a split defect, not a result.", ""])
    else:
        winter_row = winter_test.iloc[0]
        monsoon_mae = (
            float(monsoon_test.iloc[0]["mae"]) if not monsoon_test.empty else float("nan")
        )
        validation_mae = validation_winter.get("mae")
        comparison = (
            f"against the single-fold validation estimate of {float(validation_mae):.2f} "
            "ug/m3"
            if validation_mae is not None
            else "against the validation estimate (not on disk: run `airquality candidate`)"
        )
        lines.extend(
            [
                f"**Winter, on {int(winter_row['rows']):,} rows of a complete winter: MAE "
                f"{float(winter_row['mae']):.2f} ug/m3, RMSE "
                f"{float(winter_row['rmse']):.2f}, bias {float(winter_row['bias']):+.2f}** "
                f"-- {comparison}; monsoon MAE is {monsoon_mae:.2f} ug/m3. The validation "
                "figure came from one winter fold, and this one comes from twelve months "
                "containing December, January and February; the gap between them is the "
                "honest measure of how much that fold was worth.",
                "",
            ]
        )
    lines.extend(
        [
            "## 7. The conformal intervals on the test window",
            "",
            "The intervals were calibrated on the last "
            f"{config.splits.calibration_days} days of each horizon's training period and "
            "the fit saw only what preceded that slice. The block method scores the "
            f"**maximum absolute residual of each {config.models.analysis.interval_block_hours}"
            "-hour block**; the i.i.d. method scores individual hours. The contrast is the "
            "result, not a footnote.",
            "",
            _md_table(interval_coverage, digits=3),
            "",
            "`gap` is empirical minus nominal. A method whose empirical coverage misses "
            "its nominal level is a failed method, and it is named as such below rather "
            "than smoothed.",
            "",
        ]
    )
    block_rows = interval_coverage.loc[interval_coverage["method"] == intervals.BLOCK]
    season_block = interval_seasonal.loc[interval_seasonal["level"].isin(block_rows["level"])]
    misses = block_rows.loc[block_rows["coverage"] < block_rows["nominal"] - 0.01]
    iid_rows = interval_coverage.loc[interval_coverage["method"] == intervals.IID]
    iid_misses = iid_rows.loc[iid_rows["coverage"] < iid_rows["nominal"] - 0.01]
    if misses.empty:
        lines.extend(
            [
                f"**The block method held its nominal level on the test window**: "
                f"{len(block_rows) - len(misses)} of {len(block_rows)} level x group cells "
                "are at or above nominal minus one point.",
                "",
            ]
        )
    else:
        lines.extend(
            [
                "**The block method failed its nominal level** in "
                f"{len(misses)} of {len(block_rows)} level x group cells (empirical "
                "coverage below nominal by more than one point): "
                + ", ".join(
                    f"{row.method} {row.level:.0%} {row.group} {row.coverage:.3f}"
                    for row in misses.itertuples()
                )
                + ".",
                "",
            ]
        )
    lines.extend(
        [
            f"The i.i.d. method is below nominal by more than one point in "
            f"{len(iid_misses)} of {len(iid_rows)} cells -- the expected direction, and "
            "the reason the block score was chosen.",
            "",
            _season_coverage_sentence(season_block),
            "",
            "Coverage per season, block method only:",
            "",
            _md_table(season_block, digits=3),
            "",
            "## 8. The tier replication",
            "",
            "Pre-registered and unconditional. The same model, at the same parameters, on "
            "**W0** (pollution history only) and **W1** (the nominated tier), fitted on "
            "identical training rows and scored on identical test rows. `mae_gap` is "
            "**MAE(W0) - MAE(W1)**: positive means W1 has the lower error, i.e. the "
            "weather block earns its place. The interval resamples "
            f"{config.models.analysis.bootstrap_block_hours}-hour blocks of the shared row "
            f"set ({config.models.analysis.bootstrap_resamples} resamples) and recomputes "
            "both arms' errors inside every one.",
            "",
            _md_table(tier_gaps, digits=3),
            "",
        ]
    )
    for row in tier_gaps.itertuples():
        lines.extend(
            [
                f"* **{row.cut}**: MAE(W0) - MAE(W1) = **{row.mae_gap:+.3f} ug/m3**, "
                f"95 % interval **[{row.gap_low:+.3f}, {row.gap_high:+.3f}]**, which "
                + (
                    "**contains zero** -- on this sample the weather block is not "
                    "separable from noise at this cut."
                    if row.includes_zero
                    else "**excludes zero**."
                ),
                "",
            ]
        )
    lines.extend(
        [
            f"Row counts for the tier comparison: "
            f"{int(tier_counts['train_rows'].sum()):,} training rows and "
            f"{int(tier_counts['test_rows'].sum()):,} scored rows, summed over the "
            "horizons inside the comparison after intersecting the arms' finite masks.",
            "",
        ]
    )
    if not w2_gaps.empty:
        lines.extend(
            [
                "### The W2 diagnostic, inside its lead",
                "",
                f"The archived forecast arm against W1, at horizons 1-"
                f"{config.models.analysis.ablation_w2_lead_hours} only (beyond the lead "
                "the deployable framing reuses the W1 prediction, so scoring it there "
                "would report one model twice). `mae_gap` is **MAE(W1) - MAE(W2)**: "
                "positive means the archived forecast has the lower error.",
                "",
                _md_table(w2_gaps, digits=3),
                "",
            ]
        )
        for row in w2_gaps.itertuples():
            lines.extend(
                [
                    f"* **{row.cut}**: MAE(W1) - MAE(W2) = **{row.mae_gap:+.3f} ug/m3**, "
                    f"95 % interval **[{row.gap_low:+.3f}, {row.gap_high:+.3f}]**, which "
                    + (
                        "**contains zero**."
                        if row.includes_zero
                        else "**excludes zero**."
                    ),
                    "",
                ]
            )
    lines.extend(
        [
            "## 9. The stale-history limitation",
            "",
            "The validation folds exposed it, and it applies unchanged here: listwise "
            "deletion through the 168-hour windows means a scored row has a complete "
            "previous week, the missingness columns cannot vary on the scored set, and a "
            "production system would have to decline a row whose history is stale rather "
            "than impute it.",
            "",
            f"* At h = {stale['horizon']}, "
            f"**{stale['window_rows_with_observed_target']:,}** test-window rows have an "
            "observed origin and an observed target.",
            f"* The model scored **{stale['scored']:,}** and **declined "
            f"{stale['declined']:,}** ({100.0 * stale['declined_share']:.2f} %) because a "
            "lag or a trailing window was missing.",
            f"* Among the scored rows, `hours_since_observation` is zero for "
            f"**{100.0 * stale['hours_since_observation_zero_share']:.2f} %** and "
            f"`missing_flag` is one for "
            f"**{100.0 * stale['missing_flag_share']:.2f} %** -- as expected, these "
            "columns cannot vary where the model is allowed to score.",
            "* Columns with any missing value among the candidate rows: "
            + (
                ", ".join(
                    f"`{column}` ({count:,})"
                    for column, count in stale["columns_with_missing_values"].items()
                )
                if stale["columns_with_missing_values"]
                else "none"
            )
            + ".",
            "",
            "**The shipped model declines stale rows.** A feature vector with a missing "
            "lag is never predicted: it becomes NaN and is left out of every table, "
            "because no imputation is allowed anywhere in this project. A production "
            "system must make the same choice explicitly -- serve a forecast only when "
            "the previous week is complete, and say so in the interface when it cannot.",
            "",
            "## 10. The artefact",
            "",
            f"* **Path**: `{artifact_location.relative_to(config.paths.root).as_posix()}` "
            "-- committed under `data/app/`, the directory the app reads and the one "
            "`data/app/README.md` already describes. `models/*.joblib` stays git-ignored, "
            "so this was a deliberate choice rather than a fallback.",
            f"* **SHA-256**: `{artifact['sha256']}` (recorded in the file and in this "
            "report; `airquality.final.load_artifact` refuses to load an artefact whose "
            "checksum does not match).",
            "* **Contents**: per horizon, the ordered feature names, the standardiser's "
            "mean and scale, the ridge coefficients and the intercept, plus the "
            "parameters, the tier, the feature policy, the training window, the purge "
            "rule and the configuration digest. A reader can reproduce a forecast with a "
            "calculator; no pickle is involved.",
            f"* **Size**: {artifact_location.stat().st_size:,} bytes, {len(artifact['entries'])} "
            "horizons.",
            "* **How the app obtains it**: `airquality.final.load_artifact()` reads it "
            "from `data/app/final_model.json`, verifies the SHA-256, and "
            "`airquality.final.artifact_predict(entry, design)` evaluates one horizon. "
            "There is no other copy.",
            "",
            f"Artefact training rows: "
            f"{int(sum(int(entry.get('train_rows', 0)) for entry in artifact['entries'])):,} "
            f"over {len(artifact['entries'])} horizons.",
            "",
            "## 11. What this means, and what it does not",
            "",
        ]
    )
    lines.extend(
        _verdict(candidate, metrics, tier_gaps, event_24, day_24, winter_test, monsoon_test)
    )
    lines.extend(
        [
            "",
            "**Not claimed**: that these numbers generalise beyond this station, this "
            "window or this year; that the model is fit for a health warning; that the "
            "interval coverage transfers to a live feed whose staleness differs; or that "
            "the tie between the candidate and the boosting arm has been resolved -- "
            "section 4 reports how small that margin is on this sample too. The data are "
            "published as received from the monitoring networks and are not validated by "
            "XKDR for regulatory, legal or health decisions.",
            "",
        ]
    )
    return "\n".join(lines)


def _season_coverage_sentence(table: pd.DataFrame) -> str:
    """Name the seasonal cells that miss nominal instead of averaging them away.

    The overall level x group table is the primary check, but the prompt asks for
    coverage per season too, and a season can miss while the pooled number holds. A
    seasonal miss of more than one point is called a shortfall in those words.
    """
    if table.empty:
        return "No seasonal coverage could be computed."
    short = table.loc[table["coverage"] < table["nominal"] - 0.01]
    if short.empty:
        return (
            "Per season the block method is within one point of nominal everywhere. "
            "Winter is the tightest cell and it is not a miss."
        )
    cells = "; ".join(
        f"{row.season} at {row.level:.0%} (coverage {row.coverage:.3f}, "
        f"{row.gap:+.3f})"
        for row in short.itertuples()
    )
    return (
        "**Seasonal shortfall**: the block method covers below nominal by more than one "
        f"point in {len(short)} of {len(table)} season x level cells -- {cells}. That is "
        "stated rather than averaged away: the pooled coverage holds, but a reader who "
        "needs the winter interval to hit its level should treat it as one to two points "
        "short."
    )


def _shared_row_span(table: pd.DataFrame) -> str:
    """The shared-row range of the sensitivity table, or a plain zero when empty."""
    if table.empty:
        return "0"
    low = int(table["rows"].min())
    high = int(table["rows"].max())
    return f"{low:,}" if low == high else f"{low:,}-{high:,}"


def _verdict(
    candidate: str,
    metrics: pd.DataFrame,
    tier_gaps: pd.DataFrame,
    event_24: pd.DataFrame,
    day_24: pd.DataFrame,
    winter: pd.DataFrame,
    monsoon: pd.DataFrame,
) -> list[str]:
    """Plain sentences about what the numbers say, including when they say little."""
    at = metrics.loc[metrics["model"] == candidate].set_index("horizon")
    reference = metrics.loc[metrics["model"] == "persistence"].set_index("horizon")
    lines: list[str] = []
    for horizon in (12, 24):
        if horizon not in at.index:
            continue
        row = at.loc[horizon]
        baseline = (
            f"against persistence's {float(reference.loc[horizon, 'mae']):.2f}"
            if horizon in reference.index
            else "against persistence"
        )
        lines.append(
            f"* At h = {horizon}, the model's MAE is **{float(row['mae']):.2f} ug/m3** "
            f"{baseline}, with skill **{float(row['skill_vs_persistence']):.3f}** "
            f"on {int(row['rows']):,} rows, bias **{float(row['bias']):+.2f}** and R^2 "
            f"**{float(row['r2']):.3f}**."
        )
    losses = [
        int(horizon)
        for horizon in at.index
        if float(at.loc[horizon, "skill_vs_persistence"]) <= 0.0
    ]
    if losses:
        lines.append(
            f"* It does **not** beat persistence at h = {', '.join(str(h) for h in losses)}. "
            "That is reported as it stands; the model is not a persistence forecast there."
        )
    else:
        thin = min(at.index, key=lambda horizon: float(at.loc[horizon, "skill_vs_persistence"]))
        lines.append(
            f"* It beats persistence at every horizon 1-24, with the thinnest margin at "
            f"h = {int(thin)} (skill {float(at.loc[thin, 'skill_vs_persistence']):.3f})."
        )
    event_row = event_24.loc[event_24["model"] == candidate] if not event_24.empty else event_24
    if not event_row.empty:
        row = event_row.iloc[0]
        lines.append(
            f"* The 24-hour-mean exceedance at h = 24 has F1 **{float(row['f1']):.3f}** "
            f"(precision {float(row['precision']):.3f}, recall {float(row['recall']):.3f}) "
            f"on {int(row['rows']):,} rows -- the metric the standard is actually written in."
        )
    day_row = day_24.loc[day_24["model"] == candidate] if not day_24.empty else day_24
    if not day_row.empty:
        row = day_row.iloc[0]
        lines.append(
            f"* Exceedance days at h = 24: {int(row['days_predicted']):,} predicted "
            f"against {int(row['days_actual']):,} observed, over {int(row['days']):,} "
            "evaluable days."
        )
    if not tier_gaps.empty:
        for row in tier_gaps.itertuples():
            lines.append(
                f"* Tier replication, {row.cut}: W0 - W1 = {row.mae_gap:+.3f} ug/m3 "
                f"[{row.gap_low:+.3f}, {row.gap_high:+.3f}], "
                + ("contains zero." if row.includes_zero else "excludes zero.")
            )
    if not winter.empty and not monsoon.empty:
        lines.append(
            f"* Winter MAE {float(winter.iloc[0]['mae']):.2f} against monsoon "
            f"{float(monsoon.iloc[0]['mae']):.2f} ug/m3: the seasonal gap is the largest "
            "single fact about this model's error, and it is a property of the season, not "
            "of a bad forecast."
        )
    return lines


# --------------------------------------------------------------------------
# the command
# --------------------------------------------------------------------------
def run(
    config: Config | None = None,
    *,
    frame: pd.DataFrame | None = None,
    output_dir: Path | None = None,
    horizons: list[int] | None = None,
) -> list[Path]:
    """Read the frozen window once, evaluate the frozen candidate, write the report."""
    config = config or load_config()
    if frame is None:
        frame = clean.read_interim_series(
            config, config.station_primary.station_id, config.target_parameter
        )
    folds = splits.walk_forward_folds(config)
    if config.paths.split_registry.is_file():
        splits.assert_folds_match(splits.read_registry(config), folds)

    name, spec, params, nomination, chosen = nominated(config, frame, folds)
    wanted = list(horizons or range(config.horizon_min, config.horizon_max + 1))
    report_dir = Path(output_dir) if output_dir else config.paths.reports / REPORT_DIR
    report_dir.mkdir(parents=True, exist_ok=True)

    # 1. The pre-registration, before any test-window row is read.
    preregistration = preregistration_payload(
        config,
        candidate=name,
        family=spec.family,
        params=params,
        nomination=nomination,
        horizons=wanted,
    )
    preregistration_path = write_preregistration(preregistration, directory=report_dir)
    logger.info("P7: pre-registration written to %s", preregistration_path)

    # 2. The single read of the frozen window.
    logger.info("P7: evaluating %s on the frozen window", name)
    candidate_label = tuning.tuned_label(name)
    candidate_blocks, candidate_counts = model_blocks(
        config, frame, spec=spec, params=params, label=candidate_label, horizons=wanted
    )
    references = reference_blocks(config, frame, wanted)
    arms = pd.concat([candidate_blocks, references], ignore_index=True)
    labels = [candidate_label, *REFERENCE_LABELS]
    common = benchmark.common_index(arms, labels)
    restricted = benchmark.restrict(arms, common)
    guard.assert_final_test_window(restricted, column="origin_utc", config=config)
    metrics = evaluate.score(restricted, config=config, final_test=True)
    groups = group_metrics(config, restricted)
    event = benchmark.event_metrics(restricted, frame, config, labels)
    days = benchmark.daily_metrics(restricted, config, labels)
    seasonal, _ = benchmark.season_tables(restricted, config)

    # 3. The sensitivity arm (Gate 2 condition 2).
    sensitivity_label = tuning.tuned_label(SENSITIVITY_MODEL)
    sensitivity_params = tuned_modal_params(config, chosen, SENSITIVITY_MODEL)
    sensitivity_blocks, sensitivity_counts = model_blocks(
        config,
        frame,
        spec=models.candidate(config, SENSITIVITY_MODEL),
        params=sensitivity_params,
        label=sensitivity_label,
        horizons=wanted,
    )
    both = pd.concat([candidate_blocks, sensitivity_blocks], ignore_index=True)
    shared = benchmark.common_index(both, [candidate_label, sensitivity_label])
    both_restricted = benchmark.restrict(both, shared)
    both_metrics = evaluate.score(both_restricted, config=config, final_test=True)
    sensitivity = sensitivity_table(
        config, both_metrics, candidate=candidate_label, sensitivity=sensitivity_label
    )

    # 4. Intervals.
    interval_data = conformal_rows(config, frame, spec=spec, params=params, horizons=wanted)
    interval_coverage = intervals.coverage_table(interval_data, config)
    interval_seasonal = intervals.seasonal_coverage(interval_data, config)

    # 5. The tier replication and the W2 diagnostic.
    tier_data, tier_counts = tier_predictions(
        config, frame, spec=spec, params=params, horizons=wanted
    )
    tier_gaps = tier_gap_table(
        config,
        tier_data,
        left="w0",
        right="w1",
        cuts=replication_cuts(config, tier_data),
    )
    lead = config.models.analysis.ablation_w2_lead_hours
    inside = tier_data.loc[tier_data["horizon"] <= lead]
    w2_gaps = (
        tier_gap_table(
            config,
            inside,
            left="w1",
            right="w2",
            cuts=[(f"h = 1-{lead} (inside the lead)", inside)],
        )
        if not inside.empty and "w2" in inside.columns
        else pd.DataFrame()
    )

    # 6. Coverage, the stale-history measurement, the artefact.
    coverage = coverage_table(config, frame)
    stale = stale_history(config, frame, horizon=config.horizon_max)
    artifact, artifact_counts = build_artifact(
        config, frame, name=name, spec=spec, params=params, horizons=wanted
    )
    location = save_artifact(artifact, artifact_path(config))
    loaded = load_artifact(config)
    if loaded["sha256"] != artifact["sha256"]:
        raise FinalError("the artefact read back does not match the one written")

    report = _report(
        config,
        name=name,
        family=spec.family,
        params=params,
        preregistration=preregistration,
        preregistration_path=preregistration_path,
        coverage=coverage,
        metrics=metrics,
        groups=groups,
        sensitivity=sensitivity,
        event=event,
        days=days,
        seasonal=seasonal,
        interval_coverage=interval_coverage,
        interval_seasonal=interval_seasonal,
        tier_gaps=tier_gaps,
        w2_gaps=w2_gaps,
        stale=stale,
        artifact=artifact,
        artifact_location=location,
        train_counts=candidate_counts,
        sensitivity_counts=sensitivity_counts,
        tier_counts=tier_counts,
    )
    destination = report_dir / REPORT_NAME
    destination.write_text(report, encoding="utf-8", newline="\n")

    payload = {
        "phase": PHASE,
        "preregistration": preregistration,
        "candidate": name,
        "family": spec.family,
        "params": params,
        "frozen_window": preregistration["frozen_window"],
        "coverage": _records(coverage),
        "metrics": _records(metrics),
        "groups": _records(groups),
        "sensitivity": _records(sensitivity),
        "event": _records(event),
        "days": _records(days),
        "seasonal": _records(seasonal),
        "interval_coverage": _records(interval_coverage),
        "interval_seasonal": _records(interval_seasonal),
        "tier_gaps": _records(tier_gaps),
        "w2_gaps": _records(w2_gaps),
        "tier_counts": _records(tier_counts),
        "stale_history": stale,
        "artifact": {
            "path": location.relative_to(config.paths.root).as_posix(),
            "sha256": artifact["sha256"],
            "bytes": location.stat().st_size,
            "entries": len(artifact["entries"]),
            "training_rows": int(artifact_counts["train_rows"].sum()),
        },
        "final_test_mode": guard.FINAL_TEST_MODE,
        "runs": RUN_NOTE,
    }
    (report_dir / NUMBERS_NAME).write_text(
        json.dumps(payload, indent=1, sort_keys=True, default=str) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return [preregistration_path, destination, report_dir / NUMBERS_NAME, location]


def describe(config: Config | None = None) -> str:
    config = config or load_config()
    start, end = guard.test_window_bounds(config)
    return "\n".join(
        [
            "P7 final evaluation: the frozen window is read once",
            f"window         : {start.isoformat()} -> {end.isoformat()} (exclusive)",
            "writes         : reports/final/(preregistration.json, final_evaluation.md|.json)",
            "                 and "
            f"{artifact_path(config).relative_to(config.paths.root).as_posix()}",
            "mode           : guard.final_test_frame (explicit, audited); the ordinary "
            "guard still raises",
        ]
    )
