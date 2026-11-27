"""The P5 candidate models and the three horizon strategies.

One row set, one rule
---------------------
A metric is only a comparison when the model and its reference are scored on the
same rows, so every learned candidate is handed **exactly the same rows** at the
same (fold, horizon, tier): the rows whose every feature column is finite. That is
listwise deletion of a missing history -- nothing is imputed, and the missingness
indicators (`missing_flag`, `hours_since_observation`, `obs_share_*`) are in the
block so the model is told what was absent. :func:`design` refuses a matrix that
still contains NaN or inf, which is what the P4 ridge smoke test was really
proving.

The three strategies
--------------------
**A -- direct, one model per horizon.** 24 independent fits per fold. The horizon is
not an input, so each fit can learn that horizon's own error structure: persistence
peaks at h = 16 and recovers by h = 24 because the diurnal cycle carries the signal
further than the last value does. The standard approach, and the one P6 can tune
per horizon.

**B -- pooled, one model over every horizon.** A single fit whose inputs include the
horizon and the target hour's local time of day. Cheapest at inference (one model),
but it has to express 24 different structures with one function.

**C -- recursive.** One h = 1 model rolled forward: at step ``k`` the model is asked
about time ``t + k - 1``, and its own earlier predictions stand in for the
observations it does not have. Errors compound, and after the first step the inputs
are predictions rather than measurements.

**C is only deployable on W0.** At step ``k`` it would need the weather at
``t + k - 1``; at the origin ``t`` that value is *future reanalysis* -- W3, the
oracle. The archived forecasts (W2) reach only h <= 5 h for GFS, so they cannot
carry a roll-forward to 24 h either. The recursive arm therefore runs on pollution
history alone, and :func:`recursive_predictions` refuses any other tier instead of
quietly reading the future.

Nothing here is tuned. Every hyper-parameter is a fixed value in
``configs/config.yaml``; P6 owns tuning, and a number that was searched against
these validation folds would not be a benchmark candidate.
"""

from __future__ import annotations

import logging
from typing import Any

import numpy as np
import pandas as pd

from airquality import features
from airquality.config import BenchmarkSpec, Config, ModelSpec, load_config

PHASE = "P5"

logger = logging.getLogger(__name__)

STRATEGY_DIRECT = "A"
STRATEGY_POOLED = "B"
STRATEGY_RECURSIVE = "C"
STRATEGY_IDS = (STRATEGY_DIRECT, STRATEGY_POOLED, STRATEGY_RECURSIVE)

#: The recursive arm is a pollution-history arm: its inputs at step k > 1 do not
#: exist at the origin, and the only tiers that could supply them are W2 inside a
#: 5-hour lead or W3, which is the oracle.
RECURSIVE_TIER = "W0"

#: The pooled arm's extra inputs. The horizon is what makes one model cover 24
#: different horizons; the target hour's time of day is what lets it know whether
#: the hour it is predicting is the evening peak or the small hours.
POOLED_COLUMNS = ("horizon", "target_hour_sin", "target_hour_cos")

BENCHMARK_PREDICTION_COLUMNS = (
    *(
        "origin_utc",
        "target_utc",
        "horizon",
        "model",
        "y_origin",
        "y",
        "yhat",
    ),
    "fold",
    "strategy",
    "tier",
)


class ModelError(ValueError):
    """A candidate or strategy was asked for something this project refuses."""


def empty_predictions() -> pd.DataFrame:
    """An empty prediction frame with the benchmark's dtypes."""
    return pd.DataFrame(
        {
            "origin_utc": pd.Series(dtype="datetime64[us, UTC]"),
            "target_utc": pd.Series(dtype="datetime64[us, UTC]"),
            "horizon": pd.Series(dtype="int16"),
            "model": pd.Series(dtype="str"),
            "y_origin": pd.Series(dtype="float64"),
            "y": pd.Series(dtype="float64"),
            "yhat": pd.Series(dtype="float64"),
            "fold": pd.Series(dtype="int16"),
            "strategy": pd.Series(dtype="str"),
            "tier": pd.Series(dtype="str"),
        }
    )


# --------------------------------------------------------------------------
# candidates
# --------------------------------------------------------------------------
def candidate(config: Config, name: str) -> ModelSpec:
    """The configured candidate called ``name``."""
    for spec in config.models.candidates:
        if spec.name == name:
            return spec
    raise ModelError(
        f"no candidate {name!r} in configs/config.yaml; have "
        f"{[spec.name for spec in config.models.candidates]}"
    )


def build_estimator(spec: ModelSpec, params: dict[str, Any] | None = None) -> Any:
    """A fresh, unfitted estimator for one candidate.

    ``params`` overrides ``spec.params``; the P6 search uses that to fit one grid
    point without rewriting the spec. A grid point that omits a parameter is not
    allowed to fall back to a scikit-learn default silently: ``models.tuning.grid``
    states every parameter that matters, and the parser refuses an empty entry.

    scikit-learn is imported here rather than at module import: it costs about a
    second, and the forecast and evaluation commands never need it. It is already a
    project dependency, so this introduces nothing new.
    """
    from sklearn.ensemble import ExtraTreesRegressor, HistGradientBoostingRegressor
    from sklearn.linear_model import ElasticNet, Ridge
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    chosen = dict(spec.params if params is None else params)
    match spec.family:
        case "ridge":
            # Standardised inside the pipeline: the block mixes ug/m3 lags with
            # binary flags, so an unscaled ridge would be dominated by whichever
            # column happens to have the largest units.
            return make_pipeline(StandardScaler(), Ridge(**chosen))
        case "elasticnet":
            return make_pipeline(StandardScaler(), ElasticNet(**chosen))
        case "hist_gradient_boosting":
            return HistGradientBoostingRegressor(**chosen)
        case "extra_trees":
            # n_jobs=-1: 8 GB, no GPU, and trees are the only fit here that is wide
            # enough to matter on wall-clock time.
            return ExtraTreesRegressor(n_jobs=-1, **chosen)
        case other:
            raise ModelError(
                f"unknown model family {other!r} for candidate {spec.name!r}"
            )


# --------------------------------------------------------------------------
# the design matrix: finite rows, one rule for every learned model
# --------------------------------------------------------------------------
def finite_mask(rows: pd.DataFrame, columns: list[str] | tuple[str, ...]) -> np.ndarray:
    """Rows whose every feature column is finite (not NaN, not inf)."""
    values = rows.loc[:, list(columns)].to_numpy(dtype="float64")
    return np.isfinite(values).all(axis=1)


def design(
    rows: pd.DataFrame,
    columns: list[str] | tuple[str, ...],
    *,
    dtype: str = "float64",
) -> np.ndarray:
    """The design matrix for ``rows``, refusing anything that is not finite.

    A NaN reaching a model is either a bug in the builder or an imputation
    disguised as a fallback; both are worse than a loud failure here.
    """
    values = rows.loc[:, list(columns)].to_numpy(dtype=dtype)
    if values.size and not np.isfinite(values).all():
        offending = [
            name
            for name in columns
            if not np.isfinite(
                pd.to_numeric(rows[name], errors="coerce").to_numpy(dtype="float64")
            ).all()
        ]
        raise ModelError(
            "the design matrix is not finite: "
            f"{sorted(set(offending))[:5]}. Rows with a missing history must be "
            "dropped by the caller (listwise), never imputed."
        )
    return values


def prediction_frame(
    rows: pd.DataFrame,
    yhat: np.ndarray,
    *,
    horizon: int | np.ndarray,
    model: str,
    strategy: str,
    tier: str,
    fold: int,
) -> pd.DataFrame:
    """One long prediction block in the project's schema, with its provenance."""
    values = np.asarray(horizon)
    return pd.DataFrame(
        {
            "origin_utc": pd.DatetimeIndex(rows[features.AIR_COLUMN]),
            "target_utc": pd.DatetimeIndex(rows[features.TARGET_TIME_COLUMN]),
            "horizon": np.asarray(values, dtype="int16"),
            "model": model,
            # ``y_origin`` is the persistence value this arm is measured against: the
            # newest observation the model was allowed to see. For a learned arm that
            # is ``lag_1`` -- the value one hour before the origin, because that is
            # the freshest feature in its design. The baseline arms use the origin
            # hour's own value instead (see airquality.baselines.predictions), so a
            # learned arm's skill and the tables' persistence row are two different
            # baselines: docs/evaluation_report.md section 2.1 says so explicitly.
            "y_origin": rows["lag_1"].to_numpy(dtype="float64"),
            "y": rows[features.TARGET_COLUMN].to_numpy(dtype="float64"),
            "yhat": np.asarray(yhat, dtype="float64"),
            "fold": np.int16(fold),
            "strategy": strategy,
            "tier": tier,
        },
        columns=list(BENCHMARK_PREDICTION_COLUMNS),
    )


def _fitted(
    estimator: Any,
    train: pd.DataFrame,
    columns: list[str] | tuple[str, ...],
    *,
    what: str = "model",
) -> Any:
    """Fit on the finite training rows, or say which arm had nothing to fit."""
    finite = finite_mask(train, columns)
    usable = train.loc[finite]
    if usable.empty:
        raise ModelError(
            f"{what}: no training row has a complete feature vector "
            f"({int(len(train))} candidate rows, all with a missing history)"
        )
    estimator.fit(
        design(usable, columns),
        usable[features.TARGET_COLUMN].to_numpy(dtype="float64"),
    )
    return estimator


def _predict(
    estimator: Any, rows: pd.DataFrame, columns: list[str] | tuple[str, ...]
) -> np.ndarray:
    """Predict on the finite rows of ``rows``; NaN everywhere else.

    NaN is left for a row whose history is incomplete rather than filled, so the
    row counts in the report say how many rows each model actually scored.
    """
    yhat = np.full(len(rows), np.nan, dtype="float64")
    if rows.empty:
        return yhat
    finite = finite_mask(rows, columns)
    if finite.any():
        yhat[finite] = estimator.predict(design(rows.loc[finite], columns))
    return yhat


# --------------------------------------------------------------------------
# strategy A -- direct
# --------------------------------------------------------------------------
def direct_predictions(
    train: pd.DataFrame,
    valid: pd.DataFrame,
    *,
    spec: ModelSpec,
    columns: list[str] | tuple[str, ...],
    horizon: int,
    tier: str,
    fold: int,
    params: dict[str, Any] | None = None,
) -> pd.DataFrame:
    """One model per horizon (strategy A).

    ``params`` overrides the candidate's configured parameters, which is how the P6
    search fits one grid point and how the tuned and untuned arms are fitted on the
    same rows.
    """
    estimator = _fitted(
        build_estimator(spec, params), train, columns, what=f"{spec.name} at h={horizon}"
    )
    return prediction_frame(
        valid,
        _predict(estimator, valid, columns),
        horizon=horizon,
        model=spec.name,
        strategy=STRATEGY_DIRECT,
        tier=tier,
        fold=fold,
    )


# --------------------------------------------------------------------------
# strategy B -- pooled
# --------------------------------------------------------------------------
def pooled_block(rows: pd.DataFrame, config: Config, *, horizon: int) -> pd.DataFrame:
    """A feature block plus the horizon and the target hour's local time of day."""
    local = pd.DatetimeIndex(rows[features.TARGET_TIME_COLUMN]).tz_convert(
        config.local_timezone
    )
    radians = 2.0 * np.pi * local.hour.to_numpy() / 24.0
    return rows.assign(
        horizon=np.float64(horizon),
        target_hour_sin=np.sin(radians),
        target_hour_cos=np.cos(radians),
    )


def pooled_predictions(
    train_blocks: list[pd.DataFrame],
    valid_blocks: list[pd.DataFrame],
    *,
    spec: ModelSpec,
    columns: list[str] | tuple[str, ...],
    horizons: list[int],
    tier: str,
    fold: int,
) -> pd.DataFrame:
    """One model over every horizon (strategy B).

    ``train_blocks`` and ``valid_blocks`` are already :func:`pooled_block`-decorated,
    one per horizon. The design is built as float32: 24 horizons x ~55,000 rows is
    1.3 million rows, which is 400 MB in float64 and half that here, on a machine
    with 8 GB and no GPU. Linear models and trees both accept it.
    """
    train = pd.concat(train_blocks, ignore_index=True)
    valid = pd.concat(valid_blocks, ignore_index=True)
    estimator = _fitted(
        build_estimator(spec), train, columns, what=f"{spec.name} (pooled)"
    )
    yhat = np.full(len(valid), np.nan, dtype="float64")
    if not valid.empty:
        finite = finite_mask(valid, columns)
        if finite.any():
            yhat[finite] = estimator.predict(
                design(valid.loc[finite], columns, dtype="float32")
            )
    del train
    return prediction_frame(
        valid,
        yhat,
        horizon=valid["horizon"].to_numpy(),
        model=spec.name,
        strategy=STRATEGY_POOLED,
        tier=tier,
        fold=fold,
    )


# --------------------------------------------------------------------------
# strategy C -- recursive
# --------------------------------------------------------------------------
def _air_columns(plan: features.FeaturePlan) -> list[str]:
    """The columns the recursive builder has to recompute from its hybrid series."""
    names = [f"lag_{lag}" for lag in plan.lags]
    names += [f"roll_mean_{window}" for window in plan.windows]
    names += [f"roll_std_{window}" for window in plan.windows if window >= 3]
    names += [f"obs_share_{window}" for window in plan.windows]
    names += ["missing_flag", "hours_since_observation"]
    return names


def hybrid_design(
    base: pd.DataFrame,
    values: np.ndarray,
    positions: np.ndarray,
    predictions: np.ndarray,
    *,
    step: int,
    plan: features.FeaturePlan,
    max_horizon: int,
) -> pd.DataFrame:
    """The W0 design matrix as the model sees time ``t + step - 1``.

    ``H[:, c]`` holds the hybrid value at ``t + step - 1 - c``: the observed series
    at or before ``t``, and this run's own prediction for the hours after it. The
    layout is the same one the P4 builder uses, so ``lag_j`` is exactly column ``j``
    and a trailing window of ``w`` hours is ``H[:, :w]``. At ``step = 1`` nothing has
    been predicted yet and the result must equal the builder's own row -- which a
    test asserts, because the whole strategy rests on it.

    ``predictions[:, m - 1]`` is the forecast for ``t + m``.
    """
    count = len(positions)
    span = max(max(plan.lags), max(plan.windows))
    width = step + span
    hybrid = np.full((count, width), np.nan, dtype="float64")

    # Observed part: column c >= step is the value at t - (c - step + 1).
    back = np.arange(width - step) + 1
    index = positions[:, None] - back[None, :]
    inside = index >= 0
    clipped = np.clip(index, 0, len(values) - 1)
    hybrid[:, step:] = np.where(inside, values[clipped], np.nan)

    # Hybrid part: column step - 1 is the origin itself; columns to its left are
    # this run's own predictions, nearest first.
    hybrid[:, step - 1] = values[positions]
    for distance in range(1, step):
        hybrid[:, step - 1 - distance] = predictions[:, distance - 1]

    observed = np.zeros((count, width), dtype=bool)
    observed[:, step - 1 :] = ~np.isnan(hybrid[:, step - 1 :])

    design_rows: dict[str, np.ndarray] = {}
    for lag in plan.lags:
        design_rows[f"lag_{lag}"] = hybrid[:, lag]
    for window in plan.windows:
        block = hybrid[:, :window]
        available = ~np.isnan(block)
        # Two different counts, and mixing them up inflates every trailing mean: a
        # predicted hour is *available* (it goes into the mean and the standard
        # deviation) but it is not *measured* (it does not go into obs_share).
        present = available.sum(axis=1)
        measured = observed[:, :window].sum(axis=1)
        total = np.where(available, block, 0.0).sum(axis=1)
        mean = np.divide(
            total,
            present,
            out=np.full(count, np.nan),
            where=present > 0,
        )
        design_rows[f"roll_mean_{window}"] = mean
        if window >= 3:
            squared = np.where(available, block * block, 0.0).sum(axis=1)
            variance = np.divide(
                squared - present * mean * mean,
                present - 1,
                out=np.full(count, np.nan),
                where=present >= 2,
            )
            design_rows[f"roll_std_{window}"] = np.sqrt(np.clip(variance, 0.0, None))
        # A predicted hour is not an observed one: it does not count towards the
        # share of the window that was really measured.
        design_rows[f"obs_share_{window}"] = measured / float(window)

    design_rows["missing_flag"] = np.isnan(hybrid[:, 0]).astype("float64")
    # Hours since the last observation at or before t + step - 1: the hours after t
    # are predictions, so the nearest observation is the one the origin already had.
    base_hours = base["hours_since_observation"].to_numpy(dtype="float64")[positions]
    design_rows["hours_since_observation"] = base_hours + (step - 1)

    # Calendar and the other non-air columns come from the builder's own row at
    # t + step - 1: they are a function of the clock, not of the data.
    shifted = base.iloc[positions + step - 1]
    air = set(_air_columns(plan))
    for name in plan.feature_columns:
        if name not in air:
            design_rows[name] = shifted[name].to_numpy(dtype="float64")

    assert_step_bounds(step, max_horizon)
    return pd.DataFrame(design_rows, columns=list(plan.feature_columns))


def assert_step_bounds(step: int, max_horizon: int) -> None:
    """A roll-forward step is one of the horizons the project forecasts."""
    if not 1 <= step <= max_horizon:
        raise ModelError(f"recursive step {step} is outside 1..{max_horizon}")


def recursive_predictions(
    frame: pd.DataFrame,
    *,
    spec: ModelSpec,
    config: Config,
    base: pd.DataFrame,
    train_window: tuple[pd.Timestamp, pd.Timestamp],
    val_window: tuple[pd.Timestamp, pd.Timestamp],
    horizons: list[int],
    tier: str,
    fold: int,
) -> pd.DataFrame:
    """One h = 1 model, rolled forward to every horizon (strategy C).

    ``base`` is the *unfiltered* ``build_features(horizon=1, tier=W0)`` frame, one
    row per hour of the cleaned grid: the roll-forward needs the builder's row for
    ``t + k - 1``, which the usable-only matrix would have dropped wherever the
    following hour was missing.

    Validation origins are restricted to those whose **longest** target is still
    inside the fold's validation block, because one roll-forward produces all 24
    horizons at once and a fold's forecast may not leave its block.
    """
    if tier != RECURSIVE_TIER:
        raise ModelError(
            f"strategy C is only deployable on {RECURSIVE_TIER}: at step k > 1 it "
            f"would need the weather at t + k - 1, which at the origin is future "
            f"reanalysis (W3, the oracle) or a forecast beyond its lead. Got tier "
            f"{tier!r}."
        )
    plan = features.feature_plan(config, tier=RECURSIVE_TIER, horizon=1)
    columns = list(plan.feature_columns)
    stamps = pd.DatetimeIndex(frame[features.AIR_COLUMN]).tz_convert("UTC")
    values = features.origin_series(frame, config).to_numpy(dtype="float64")
    targets = features.target_series(frame, config).to_numpy(dtype="float64")

    train_from, train_to = train_window
    val_from, val_to = val_window
    longest = max(horizons)
    train_rows = base.loc[
        (pd.DatetimeIndex(base[features.AIR_COLUMN]) >= train_from)
        & (pd.DatetimeIndex(base[features.AIR_COLUMN]) < train_to)
        & (base[features.TARGET_COLUMN].notna())
    ]
    estimator = _fitted(
        build_estimator(spec), train_rows, columns, what=f"{spec.name} (recursive)"
    )

    inside_block = np.asarray(
        (stamps >= val_from)
        & (stamps < val_to - pd.Timedelta(hours=longest))
        & base[features.TARGET_COLUMN].notna().to_numpy()
    )
    positions = np.flatnonzero(inside_block)
    # The builder's row at t + k - 1 has to exist for every step, so the last hours
    # of the record cannot be roll-forward origins.
    positions = positions[positions + longest < len(values)]
    origin_times = stamps[positions]

    forecast = np.full((len(positions), longest), np.nan, dtype="float64")
    for step in horizons:
        matrix = hybrid_design(
            base,
            values,
            positions,
            forecast,
            step=step,
            plan=plan,
            max_horizon=longest,
        )
        finite = finite_mask(matrix, columns)
        if finite.any():
            forecast[finite, step - 1] = estimator.predict(
                design(matrix.loc[finite], columns)
            )

    rows: list[pd.DataFrame] = []
    for horizon in horizons:
        offset = positions + horizon
        y = np.full(len(positions), np.nan, dtype="float64")
        y[offset < len(values)] = targets[offset[offset < len(values)]]
        rows.append(
            pd.DataFrame(
                {
                    "origin_utc": origin_times,
                    "target_utc": origin_times + pd.Timedelta(hours=horizon),
                    "horizon": np.int16(horizon),
                    "model": spec.name,
                    "y_origin": values[positions],
                    "y": y,
                    "yhat": forecast[:, horizon - 1],
                    "fold": np.int16(fold),
                    "strategy": STRATEGY_RECURSIVE,
                    "tier": tier,
                },
                columns=list(BENCHMARK_PREDICTION_COLUMNS),
            )
        )
    # One roll-forward produces every horizon at once, so the origins were restricted
    # to those whose *longest* target is still inside the fold's validation block.
    return pd.concat(rows, ignore_index=True)


# --------------------------------------------------------------------------
# the log1p arm
# --------------------------------------------------------------------------
def smearing_factor(residuals: np.ndarray) -> float:
    """Duan's smearing estimator: ``mean(exp(residual))`` on the **training** fold.

    ``exp()`` of a log-scale prediction estimates a conditional median, so
    ``expm1(log_prediction) * smearing`` is the corresponding conditional mean --
    the quantity the project's ug/m3 error is about. Estimated on training residuals
    only: using validation residuals would be fitting the correction to the rows
    being scored, which is the quiet version of a leak.
    """
    finite = residuals[np.isfinite(residuals)]
    if not finite.size:
        raise ModelError("the smearing factor needs at least one finite residual")
    return float(np.mean(np.exp(finite)))


def fit_predict_log1p(
    estimator: Any,
    train: pd.DataFrame,
    valid: pd.DataFrame,
    columns: list[str] | tuple[str, ...],
) -> tuple[np.ndarray, float]:
    """Fit on ``log1p(y)`` and return ``(ug/m3 predictions, smearing factor)``.

    The training residuals are computed on the rows the fit was given, so the
    correction is a property of the training fold and travels with the model.

    With ``z = log1p(y)``, the fit predicts ``mu = E[z | x]`` and
    ``y + 1 = exp(z)``, so the mean-scale prediction is
    ``exp(mu) * mean(exp(residual)) - 1``. Writing ``expm1(mu) * factor`` instead
    would be the same expression only when the factor is 1 -- i.e. exactly when the
    correction is not needed -- and would under-predict the mean whenever it is.
    """
    finite = finite_mask(train, columns)
    usable = train.loc[finite]
    if usable.empty:
        raise ModelError("no training row is usable for the log1p arm")
    x_train = design(usable, columns)
    y_train = usable[features.TARGET_COLUMN].to_numpy(dtype="float64")
    if bool((y_train < 0).any()):
        raise ModelError("log1p needs a non-negative target")
    log_target = np.log1p(y_train)
    estimator.fit(x_train, log_target)
    residual = log_target - np.asarray(estimator.predict(x_train), dtype="float64")
    factor = smearing_factor(residual)

    yhat = np.full(len(valid), np.nan, dtype="float64")
    if not valid.empty:
        finite_valid = finite_mask(valid, columns)
        if finite_valid.any():
            log_prediction = np.asarray(
                estimator.predict(design(valid.loc[finite_valid], columns)),
                dtype="float64",
            )
            yhat[finite_valid] = np.exp(log_prediction) * factor - 1.0
    return yhat, factor


def log1p_predictions(
    train: pd.DataFrame,
    valid: pd.DataFrame,
    *,
    spec: ModelSpec,
    columns: list[str] | tuple[str, ...],
    horizon: int,
    tier: str,
    fold: int,
) -> tuple[pd.DataFrame, float]:
    """One log1p arm for strategy A: predictions in ug/m3, corrected for re-bias."""
    yhat, factor = fit_predict_log1p(build_estimator(spec), train, valid, columns)
    frame = prediction_frame(
        valid,
        yhat,
        horizon=horizon,
        model=f"{spec.name}/log1p",
        strategy=STRATEGY_DIRECT,
        tier=tier,
        fold=fold,
    )
    return frame, factor


# --------------------------------------------------------------------------
# what the config asks for
# --------------------------------------------------------------------------
def requested_strategies(spec: BenchmarkSpec) -> tuple[str, ...]:
    """The configured strategies, validated once instead of at every call site."""
    unknown = sorted(set(spec.strategies) - set(STRATEGY_IDS))
    if unknown:
        raise ModelError(
            f"unknown strategies {unknown}; the P5 strategies are "
            f"{list(STRATEGY_IDS)} (direct, pooled, recursive)"
        )
    return spec.strategies


def describe(config: Config | None = None) -> str:
    """Render the candidate list for the CLI."""
    config = config or load_config()
    lines = [
        f"tier           : {config.models.benchmark_tier} "
        f"(reference {config.models.reference_tier})",
        f"strategies     : {list(config.models.strategies)}",
        f"horizon groups : short {list(config.models.short_group)} "
        f"long {list(config.models.long_group)}",
    ]
    for spec in config.models.candidates:
        lines.append(f"  {spec.name:<24} {spec.family:<24} {spec.params}")
    if config.models.log1p_candidates:
        lines.append(f"log1p arm      : {list(config.models.log1p_candidates)}")
    return "\n".join(lines)
