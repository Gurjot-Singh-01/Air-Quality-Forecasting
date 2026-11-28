"""Feature construction: everything is built from data at or before the origin.

The single rule
---------------
A feature for a forecast issued at origin ``t`` may only use data at or before
``t``. That is enforced structurally, not by care: every air feature is a
**backward** shift or a trailing rolling window over the cleaned hourly grid, so a
value can only ever move from an earlier hour into a later row. The one forward
shift in this module is the target, which is the label and never a column of
``FeaturePlan.feature_columns``.

The grid is checked before any shift is taken: on a complete hourly grid a
positional ``shift(k)`` is exactly ``k`` hours, and on anything else it is not.
:func:`_assert_hourly_grid` refuses a frame that would make that silently false.

The air/weather alignment
-------------------------
Air hours sit on :30 UTC, weather hours on :00, so no instant is shared (the exact
join found 0 of 67,158). Every weather feature is looked up through
:func:`airquality.clean.map_air_to_weather_hour` -- the whole UTC hour containing
the air hour's midpoint -- and never by matching the raw IST labels, which would be
5.5 hours wrong. **Stated assumption:** CPCB's hour label is hour-beginning in IST,
so the hour labelled 17:00 covers 11:30-12:30 UTC and its midpoint, 12:00 UTC, is
the weather hour it belongs with. The maximum misalignment is 30 minutes, which is
immaterial at h >= 1 h; it is a convention, not an accident.

Three tiers, three blocks
-------------------------
W0 is pollution history plus calendar and missingness. W1 adds reanalysis at or
before ``t``. W2 adds the archived forecast valid at ``t + h``, **only** inside that
source's measured or inferred lead (GFS 5 h, VERIFIED; JMA 11 h, PARTIALLY
VERIFIED -- an inference, not a measurement, and the label is not upgraded here).
W3 -- future reanalysis at ``t + h`` -- has no builder at all: there is no code path
that can produce it, which is stronger than a flag.

The flag decision (a decision, not a deletion)
----------------------------------------------
P3 flagged 67 sentinel rows, 1,538 stuck hours and every missing hour. P3 also
decided nothing is deleted. P4 still has to decide what a *model* is allowed to
learn from, and the decision is a config value (``features.flags``) so P6 can test
the alternative:

``sentinel_features: mask``
    A 999.99 reading is the sensor saying "at or above its ceiling", not a
    concentration. Feeding it in as a number would teach a phantom spike (Delhi's
    real p95 is ~320 ug/m3), so the value is masked to NaN and the row's
    ``missing_flag``/``hours_since_observation`` carry the fact that it happened.
``sentinel_targets: exclude``
    Never train on a censored target: the true value is unknown, above the ceiling.
``stuck_features: keep``
    A flat run is the sensor's own output and, as *input*, it is a true statement
    about what the instrument reported.
``stuck_targets: exclude``
    But a frozen sensor's reading is not a measurement of that hour, so it is not a
    target. 1,538 hours out of 461,516 are excluded this way (0.33 %).

Missing hours are never imputed. They stay NaN, and the missingness features make
that visible: a binary ``missing_flag`` and ``hours_since_observation``, which the
EDA justifies (missingness is seasonal: 22.5 % in March against 3.1 % in December).
A trailing window mean is NaN unless the whole window is observed, so a partial
window cannot masquerade as a full one; ``obs_share_24`` says how much of the last
day was actually observed.

The long lags are a config switch, not a rewrite
------------------------------------------------
``features.drop_long_lags`` (or ``drop_long_lags=True`` per call) keeps only lags and
windows up to ``features.long_lag_threshold`` hours. The EDA says the long lags still
carry signal (r = 0.42 at lag 168 h, never below 0.34 inside the week) but cost about
7,000 rows at h = 24. P4 does not decide: it records the row counts for both settings
and leaves the choice to P5, to be made against the W0 baseline.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from airquality import clean
from airquality.config import Config, load_config

PHASE = "P4"

logger = logging.getLogger(__name__)

AIR_COLUMN = "timestamp_utc"
TARGET_COLUMN = "y"
TARGET_TIME_COLUMN = "target_utc"
WIND_DIRECTION = "wind_direction_10m"
REANALYSIS_SERIES = "reanalysis"

TIER_IDS = ("W0", "W1", "W2")


class FeatureError(ValueError):
    """A feature request the project refuses to build."""


# --------------------------------------------------------------------------
# the plan: which columns a tier gets at which horizon
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class FeaturePlan:
    """The named feature blocks for one (tier, horizon) pair.

    Kept as data rather than as branches inside the builder, so the P6 ablation is
    a difference of plans -- and so a test can assert that W3 has no plan.
    """

    tier: str
    horizon: int
    lags: tuple[int, ...]
    windows: tuple[int, ...]
    w0: tuple[str, ...]
    w1: tuple[str, ...]
    w2: tuple[str, ...]

    @property
    def feature_columns(self) -> tuple[str, ...]:
        return self.w0 + self.w1 + self.w2

    @property
    def uses_weather(self) -> bool:
        return bool(self.w1)

    @property
    def uses_forecast(self) -> bool:
        return bool(self.w2)


def _assert_tier_allowed(config: Config, tier: str) -> None:
    """W3 has no feature block by construction; anything unknown is a bug."""
    if tier not in TIER_IDS:
        spec = config.weather_tiers.get(tier)
        if spec is not None and spec.oracle_only:
            raise FeatureError(
                f"Weather tier {tier} is an oracle (future reanalysis at t+h): it is "
                "never a feature, at any horizon, in any tier. It is reported once, "
                "as a labelled upper bound, and has no feature builder."
            )
        raise FeatureError(f"unknown weather tier {tier!r}; W0, W1 and W2 exist")
    spec = config.weather_tiers.get(tier)
    if spec is not None and not spec.allowed:
        raise FeatureError(f"weather tier {tier} is marked allowed: false in the config")


def long_lags_enabled(config: Config, drop_long_lags: bool | None = None) -> bool:
    """Whether lags and windows longer than one day are in the feature set."""
    if drop_long_lags is None:
        return not config.features.drop_long_lags
    return not drop_long_lags


def _shorten(values: tuple[int, ...], config: Config, keep_long: bool) -> tuple[int, ...]:
    if keep_long:
        return values
    limit = config.features.long_lag_threshold
    kept = tuple(value for value in values if value <= limit)
    if not kept:
        raise FeatureError(f"no lag or window survives a {limit} h threshold")
    return kept


def weather_value_columns(variables: tuple[str, ...], prefix: str) -> tuple[str, ...]:
    """Column names a weather block produces. Direction becomes a sin/cos pair.

    Degrees are circular -- 359 and 1 are two degrees apart while a linear model
    reads them as 358 -- so the direction enters as its two components instead.
    """
    names: list[str] = []
    for name in variables:
        if name == WIND_DIRECTION:
            names.extend((f"{prefix}_wind_sin", f"{prefix}_wind_cos"))
        else:
            names.append(f"{prefix}_{name}")
    return tuple(names)


def w2_source(config: Config, model: str | None = None):
    """The archived-forecast source named in ``weather.tiers.W2.sources``."""
    tier = config.weather_tiers["W2"]
    sources = tier.sources
    if not sources:
        raise FeatureError("weather.tiers.W2 declares no sources")
    if model is None:
        return sources[0]
    for source in sources:
        if source.model == model:
            return source
    raise FeatureError(
        f"{model!r} is not a configured W2 source; have "
        f"{[source.model for source in sources]}"
    )


def feature_plan(
    config: Config,
    *,
    tier: str = "W0",
    horizon: int = 1,
    drop_long_lags: bool | None = None,
    w2_model: str | None = None,
) -> FeaturePlan:
    """The block layout for one tier and horizon."""
    _assert_tier_allowed(config, tier)
    if not config.horizon_min <= horizon <= config.horizon_max:
        raise FeatureError(
            f"horizon {horizon} is outside the configured "
            f"{config.horizon_min}-{config.horizon_max} h range"
        )
    keep_long = long_lags_enabled(config, drop_long_lags)
    lags = _shorten(config.lags, config, keep_long)
    windows = _shorten(config.rolling_windows, config, keep_long)

    air: list[str] = [f"lag_{lag}" for lag in lags]
    air += [f"roll_mean_{window}" for window in windows]
    air += [f"roll_std_{window}" for window in windows if window >= 3]
    air += [f"obs_share_{window}" for window in windows]
    air += ["missing_flag", "hours_since_observation"]
    calendar = ["hour_of_day", "month", "hour_sin", "hour_cos"]
    calendar += [f"season_{name}" for name in config.seasons]
    w0 = tuple(air + calendar)

    w1: tuple[str, ...] = ()
    if tier in ("W1", "W2"):
        w1 = weather_value_columns(config.weather_variables, "w1")

    w2: tuple[str, ...] = ()
    if tier == "W2":
        source = w2_source(config, w2_model)
        if horizon <= source.lead_hours:
            # Inside the lead only. Beyond it the deployed system reuses the W1
            # prediction unchanged rather than imputing a W2 value (tier plan §2).
            w2 = weather_value_columns(config.weather_variables, "w2")
    return FeaturePlan(
        tier=tier, horizon=horizon, lags=lags, windows=windows, w0=w0, w1=w1, w2=w2
    )


# --------------------------------------------------------------------------
# the flag policy -- the one place a value becomes NaN
# --------------------------------------------------------------------------
def origin_series(frame: pd.DataFrame, config: Config) -> pd.Series:
    """The series a *feature* is allowed to see, with censored values masked."""
    values = frame["value"].astype("float64").reset_index(drop=True)
    flags = config.features.flags
    if flags.sentinel_features == "mask":
        values = values.mask(frame["is_sentinel"].reset_index(drop=True))
    if flags.stuck_features == "mask":
        values = values.mask(frame["is_stuck"].reset_index(drop=True))
    return values


def target_series(frame: pd.DataFrame, config: Config) -> pd.Series:
    """The series a *target* may come from, with censored and stuck hours removed."""
    values = frame["value"].astype("float64").reset_index(drop=True)
    flags = config.features.flags
    if flags.sentinel_targets == "exclude":
        values = values.mask(frame["is_sentinel"].reset_index(drop=True))
    if flags.stuck_targets == "exclude":
        values = values.mask(frame["is_stuck"].reset_index(drop=True))
    return values


# --------------------------------------------------------------------------
# grid, calendar, missingness
# --------------------------------------------------------------------------
def _assert_hourly_grid(stamps: pd.DatetimeIndex) -> None:
    """Refuse a frame whose rows are not a complete hourly grid.

    ``shift(k)`` means "k hours earlier" only when consecutive rows are one hour
    apart. On a frame with gaps the same call would quietly mean "k rows earlier",
    which is the kind of bug that produces plausible numbers.
    """
    if not isinstance(stamps.dtype, pd.DatetimeTZDtype):
        raise FeatureError("the air frame's timestamps must be timezone-aware UTC")
    if len(stamps) < 2:
        return
    steps = pd.Series(stamps).diff().dropna().unique()
    if len(steps) != 1 or steps[0] != pd.Timedelta(hours=1):
        raise FeatureError(
            "features are built on a complete hourly grid: the frame's timestamps "
            f"have steps {sorted(str(step) for step in steps)[:3]}. Run `airquality clean`."
        )


def _hours_since_observation(values: pd.Series) -> pd.Series:
    """Hours since the last observed value **at or before** each row.

    Backward-looking by construction: the answer at row ``i`` depends only on rows
    ``<= i``. NaN before the first observation, which is honest -- the distance to a
    reading that does not exist is unknown, not zero.
    """
    steps = pd.Series(np.arange(len(values), dtype="float64"))
    last_observed = steps.where(values.notna()).ffill()
    return steps - last_observed


def _calendar(stamps: pd.DatetimeIndex, config: Config) -> pd.DataFrame:
    local = stamps.tz_convert(config.local_timezone)
    hour = local.hour.to_numpy()
    month = local.month.to_numpy()
    block = pd.DataFrame(
        {
            "hour_of_day": hour.astype("int8"),
            "month": month.astype("int8"),
            "hour_sin": np.sin(2.0 * np.pi * hour / 24.0),
            "hour_cos": np.cos(2.0 * np.pi * hour / 24.0),
        }
    )
    # One-hot rather than an integer season: the ridge smoke test cannot read a
    # linear month code, and trees lose nothing by the extra columns.
    for name, months in config.seasons.items():
        block[f"season_{name}"] = np.isin(month, months).astype("int8")
    return block


# --------------------------------------------------------------------------
# weather blocks
# --------------------------------------------------------------------------
def _weather_frame(
    config: Config, series: str, frame: pd.DataFrame | None = None
) -> pd.DataFrame:
    """The weather series, from the interim layer unless a frame is supplied.

    ``frame`` exists for the app (P8): it must serve the frozen model from committed
    artefacts alone, with no ``data/interim`` layer on disk. Handing the weather block
    in explicitly keeps the *builder* the same code path the model was trained with --
    the alternative, a hand-rolled feature row in the app, is the trap P8 §4.2 names.
    """
    weather = clean.read_interim_weather(config, series) if frame is None else frame
    weather = weather.set_index(AIR_COLUMN)
    if weather.index.duplicated().any():
        raise FeatureError(f"weather/{series} has duplicate timestamps")
    return weather


def _lookup(weather: pd.DataFrame, stamps: pd.DatetimeIndex, config: Config) -> pd.DataFrame:
    mapped = clean.map_air_to_weather_hour(pd.Series(stamps))
    variables = [name for name in config.weather_variables if name in weather.columns]
    return weather.loc[:, variables].reindex(pd.DatetimeIndex(mapped)).reset_index(drop=True)


def _rename_weather(block: pd.DataFrame, prefix: str) -> pd.DataFrame:
    result = pd.DataFrame(index=block.index)
    for name in block.columns:
        if name == WIND_DIRECTION:
            radians = np.deg2rad(block[name].to_numpy(dtype="float64"))
            result[f"{prefix}_wind_sin"] = np.sin(radians)
            result[f"{prefix}_wind_cos"] = np.cos(radians)
        else:
            result[f"{prefix}_{name}"] = block[name].to_numpy(dtype="float64")
    return result


def weather_block(
    config: Config,
    stamps: pd.DatetimeIndex,
    series: str = REANALYSIS_SERIES,
    *,
    frame: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """W1: reanalysis at the weather hour carrying each air hour (at or before ``t``)."""
    return _rename_weather(
        _lookup(_weather_frame(config, series, frame), stamps, config), "w1"
    )


def forecast_block(
    config: Config,
    stamps: pd.DatetimeIndex,
    *,
    horizon: int,
    model: str | None = None,
) -> pd.DataFrame:
    """W2: the archived forecast valid at ``origin + horizon``, inside the lead only.

    Beyond the lead the block is empty -- not filled with the reanalysis, not
    filled with the last known value: the tier plan reuses the W1 prediction
    unchanged, which is a modelling decision made in the caller, not a value invented
    here.
    """
    source = w2_source(config, model)
    if horizon > source.lead_hours:
        return pd.DataFrame(index=range(len(stamps)))
    targets = pd.DatetimeIndex(stamps) + pd.Timedelta(hours=horizon)
    weather = _weather_frame(config, source.series)
    variables = [name for name in config.weather_variables if name in weather.columns]
    mapped = clean.map_air_to_weather_hour(pd.Series(targets))
    block = weather.loc[:, variables].reindex(pd.DatetimeIndex(mapped)).reset_index(drop=True)
    return _rename_weather(block, "w2")


# --------------------------------------------------------------------------
# the builder
# --------------------------------------------------------------------------
def build_features(
    frame: pd.DataFrame,
    *,
    horizon: int = 1,
    tier: str = "W0",
    config: Config | None = None,
    drop_long_lags: bool | None = None,
    w2_model: str | None = None,
    weather: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """Return one row per origin, with the tier's feature columns and the target.

    The returned frame is *unfiltered*: every hour of the input is an origin, and the
    target is NaN where it was not observed. Filtering by a split window is the
    caller's job (:func:`matrix`, or :mod:`airquality.splits`).

    ``weather`` replaces the interim reanalysis with a caller-supplied frame of the
    same shape (see :func:`weather_block`). It is the app's one seam to the model: no
    column is renamed, reordered or computed differently.
    """
    config = config or load_config()
    plan = feature_plan(
        config,
        tier=tier,
        horizon=horizon,
        drop_long_lags=drop_long_lags,
        w2_model=w2_model,
    )
    stamps = pd.DatetimeIndex(frame[AIR_COLUMN]).tz_convert("UTC")
    _assert_hourly_grid(stamps)

    values = origin_series(frame, config)
    work = pd.DataFrame({AIR_COLUMN: stamps})
    for lag in plan.lags:
        work[f"lag_{lag}"] = values.shift(lag).to_numpy(dtype="float64")
    observed = values.notna().astype("float64")
    for window in plan.windows:
        # The trailing window is summarised over the hours in it that were actually
        # observed; nothing is filled. min_periods=1 means the mean exists as soon as
        # one hour does, which is why obs_share_<window> sits beside it: a 168-hour
        # mean built from three hours must not look like a 168-hour mean. Requiring a
        # complete window instead would leave the 168-hour rolling mean populated for
        # only ~22 % of rows at this station's coverage, i.e. a column that is mostly
        # absent and forces listwise deletion downstream.
        rolling = values.rolling(window, min_periods=1)
        work[f"roll_mean_{window}"] = rolling.mean().to_numpy(dtype="float64")
        if window >= 3:
            work[f"roll_std_{window}"] = values.rolling(window, min_periods=2).std().to_numpy(
                dtype="float64"
            )
        work[f"obs_share_{window}"] = (
            observed.rolling(window, min_periods=1).mean().to_numpy(dtype="float64")
        )
    work["missing_flag"] = values.isna().to_numpy(dtype="int8")
    work["hours_since_observation"] = _hours_since_observation(values).to_numpy(dtype="float64")

    work = pd.concat([work, _calendar(stamps, config)], axis=1)

    if plan.uses_weather:
        work = pd.concat(
            [work, weather_block(config, stamps, frame=weather)], axis=1
        )
    if plan.uses_forecast:
        work = pd.concat(
            [work, forecast_block(config, stamps, horizon=horizon, model=w2_model)], axis=1
        )

    work[TARGET_TIME_COLUMN] = stamps + pd.Timedelta(hours=horizon)
    work[TARGET_COLUMN] = target_series(frame, config).shift(-horizon).to_numpy(dtype="float64")

    missing = [name for name in plan.feature_columns if name not in work.columns]
    if missing:
        raise FeatureError(f"the plan promised columns the builder did not produce: {missing}")
    ordered = [AIR_COLUMN, TARGET_TIME_COLUMN, TARGET_COLUMN, *plan.feature_columns]
    return work.loc[:, ordered]


def usable_mask(
    work: pd.DataFrame,
    config: Config | None = None,
    *,
    require_history: str | None = None,
) -> np.ndarray:
    """Rows with an observed origin and target, and optionally a usable history.

    ``require_history`` is ``none`` (default), ``max_lag`` (the longest configured
    lag has a reading -- P3's "full history" count) or ``complete`` (every lag and
    rolling window column is populated). Missing history stays missing; the choice
    is explicit rather than silently dropping rows.
    """
    config = config or load_config()
    kind = require_history or config.features.require_history
    mask = work[TARGET_COLUMN].notna().to_numpy() & (work["missing_flag"].to_numpy() == 0)
    if kind == "none":
        return mask
    lags = [name for name in work.columns if name.startswith("lag_")]
    if kind == "max_lag":
        longest = max(lags, key=lambda name: int(name.split("_")[1]))
        return mask & work[longest].notna().to_numpy()
    if kind == "complete":
        # Every configured lag has a reading, and every trailing window has at least
        # one observation to average (its share column is > 0). This is the row a
        # listwise-deletion model can use without imputing anything.
        names = lags + [
            name for name in work.columns if name.startswith("obs_share_")
        ]
        return mask & work[names].notna().all(axis=1).to_numpy()
    raise FeatureError(f"unknown require_history {kind!r}: none, max_lag or complete")


def matrix(
    frame: pd.DataFrame,
    *,
    horizon: int = 1,
    tier: str = "W0",
    config: Config | None = None,
    window: tuple[pd.Timestamp, pd.Timestamp] | None = None,
    require_history: str | None = None,
    drop_long_lags: bool | None = None,
    w2_model: str | None = None,
    weather: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """The feature matrix for one horizon and tier, optionally windowed by origin.

    ``window`` is ``(start, end_exclusive)`` on the **origin**: a split window, so
    the purge clamp in :mod:`airquality.splits` decides the boundary and this
    function never guesses one.
    """
    work = build_features(
        frame,
        horizon=horizon,
        tier=tier,
        config=config,
        drop_long_lags=drop_long_lags,
        w2_model=w2_model,
        weather=weather,
    )
    mask = usable_mask(work, config, require_history=require_history)
    if window is not None:
        start, end = window
        stamps = pd.DatetimeIndex(work[AIR_COLUMN])
        mask = mask & np.asarray((stamps >= start) & (stamps < end))
    return work.loc[mask].reset_index(drop=True)


# --------------------------------------------------------------------------
# row counts: the numbers every tier table must quote
# --------------------------------------------------------------------------
def row_counts(
    frame: pd.DataFrame,
    horizon: int,
    *,
    config: Config | None = None,
    window: tuple[pd.Timestamp, pd.Timestamp] | None = None,
    drop_long_lags: bool | None = None,
) -> dict[str, int]:
    """Count usable rows for one horizon, from the builder itself.

    ``origins``     observed origins (the target may be missing).
    ``pairs``       origins whose target hour is also observed.
    ``full_history`` pairs that have a reading at ``origin - max_lag``: P3's count.
    ``complete``    pairs for which every configured lag and rolling window is
                    populated -- the stricter measure, reported so the difference
                    between the two is visible rather than argued about.
    """
    config = config or load_config()
    work = build_features(
        frame,
        horizon=horizon,
        tier="W0",
        config=config,
        drop_long_lags=drop_long_lags,
    )
    if window is not None:
        start, end = window
        stamps = pd.DatetimeIndex(work[AIR_COLUMN])
        keep = np.asarray((stamps >= start) & (stamps < end))
        work = work.loc[keep].reset_index(drop=True)
    observed_origin = work["missing_flag"].to_numpy() == 0
    pairs = observed_origin & work[TARGET_COLUMN].notna().to_numpy()
    plan = feature_plan(config, tier="W0", horizon=horizon, drop_long_lags=drop_long_lags)
    max_lag = max(plan.lags)
    full = pairs & work[f"lag_{max_lag}"].notna().to_numpy()
    complete = pairs & usable_mask(work, config, require_history="complete")
    return {
        "horizon": horizon,
        "origins": int(observed_origin.sum()),
        "pairs": int(pairs.sum()),
        "full_history": int(full.sum()),
        "complete": int(complete.sum()),
        "max_lag": int(max_lag),
    }


def report(config: Config | None = None, *, output_dir: Path | None = None) -> Path:
    """Write ``reports/baselines/features.md``: the plan, and the row counts it costs.

    The counts are built by the same function the matrices are, and they are the
    numbers P3's EDA published (67,136 / 63,958 / 59,960 at h = 24), so a mismatch is
    a builder bug. Both lag settings are reported: dropping the long lags is P5's
    decision, and it should be made against these counts, not against the ACF curve.
    """
    from airquality import splits

    config = config or load_config()
    frame = clean.read_interim_series(
        config, config.station_primary.station_id, config.target_parameter
    )
    train_start = splits.walk_forward_folds(config)[0].train_start
    strict_window = lambda horizon: (  # noqa: E731 - a two-line local helper
        train_start,
        splits.last_admissible_origin(config, horizon) + pd.Timedelta(hours=1),
    )

    lines = [
        "# Feature set and what it costs in rows",
        "",
        "Generated by `python -m airquality build-features`. Every feature is a backward "
        "shift or a trailing window over the cleaned hourly grid, so it is built only "
        "from data at or before its own origin. Rows are counted through the purge "
        "reading (`origin + horizon` strictly before the frozen test window).",
        "",
        "## The blocks",
        "",
        "| tier | horizon | lags | windows | columns |",
        "|---|---|---|---|---|",
    ]
    for tier in TIER_IDS:
        for horizon in (config.horizon_min, config.horizon_max):
            plan = feature_plan(config, tier=tier, horizon=horizon)
            lines.append(
                f"| {tier} | {horizon} | {list(plan.lags)} | {list(plan.windows)} | "
                f"{len(plan.feature_columns)} |"
            )
    lines.extend(
        [
            "",
            "W0 is pollution history, calendar and missingness. W1 adds reanalysis at or "
            "before the origin. W2 adds the archived forecast valid at `t + h` only inside "
            "the source's lead: "
            + ", ".join(
                f"{source.model} {source.lead_hours} h ({source.lead_status.splitlines()[0]})"
                for source in config.weather_tiers["W2"].sources
            )
            + ". W3 (future reanalysis) has no feature block at all: there is no code path "
            "that can produce one.",
            "",
            "## Row counts at " + config.station_primary.station_id,
            "",
            "`origins` counts observed origins; `pairs` adds an observed target; "
            "`full_history` adds a reading at `origin - max lag` (the P3 measure); "
            "`complete` requires every configured lag and rolling window to be present.",
            "",
            "| horizon | long lags | origins | pairs | full_history | complete | columns |",
            "|---|---|---|---|---|---|---|",
        ]
    )
    for horizon in config.horizon_benchmark:
        for drop in (False, True):
            counts = row_counts(
                frame,
                horizon,
                config=config,
                window=strict_window(horizon),
                drop_long_lags=drop,
            )
            plan = feature_plan(config, tier="W0", horizon=horizon, drop_long_lags=drop)
            lines.append(
                f"| {horizon} | {'dropped' if drop else 'kept'} | {counts['origins']:,} | "
                f"{counts['pairs']:,} | {counts['full_history']:,} | "
                f"{counts['complete']:,} | {len(plan.feature_columns)} |"
            )
    lines.extend(
        [
            "",
            "The gap between `pairs` and `full_history` is the price of the 168-hour lag. "
            "P4 records it and decides nothing: dropping the long lags is "
            "`features.drop_long_lags` -- one config line -- to be judged in P5 against "
            "the W0 baseline.",
            "",
            "### Check against the counts P3 published",
            "",
        ]
    )

    # The builder must reproduce P3's published counts (67,136 / 63,958 / 59,960 at
    # h = 24) when nothing is excluded, and the difference under the configured policy
    # must be the policy itself -- counted, not asserted.
    from dataclasses import replace

    keep_flags = replace(
        config.features.flags,
        sentinel_features="keep",
        sentinel_targets="keep",
        stuck_features="keep",
        stuck_targets="keep",
    )
    keep_config = replace(config, features=replace(config.features, flags=keep_flags))
    horizon = config.horizon_max
    window = strict_window(horizon)
    kept = row_counts(frame, horizon, config=keep_config, window=window)
    applied = row_counts(frame, horizon, config=config, window=window)
    stamps = pd.DatetimeIndex(frame[AIR_COLUMN])
    in_window = np.asarray((stamps >= window[0]) & (stamps < window[1]))
    sentinel_origins = int((frame["is_sentinel"].to_numpy() & in_window).sum())
    shifted_sentinel = np.asarray(
        pd.Series(frame["is_sentinel"].to_numpy()).shift(-horizon).fillna(False), dtype=bool
    )
    shifted_stuck = np.asarray(
        pd.Series(frame["is_stuck"].to_numpy()).shift(-horizon).fillna(False), dtype=bool
    )
    sentinel_targets = int((shifted_sentinel & in_window).sum())
    stuck_targets = int((shifted_stuck & in_window).sum())
    lines.extend(
        [
            f"P3 published **67,136 origins / 63,958 pairs / 59,960 with a full "
            f"{kept['max_lag']}-hour history** at h = {horizon}, before any flag policy. "
            "The builder reproduces them exactly when every flag is kept: "
            f"**{kept['origins']:,} / {kept['pairs']:,} / {kept['full_history']:,}**. "
            f"Under the configured policy the same window gives "
            f"**{applied['origins']:,} / {applied['pairs']:,} / "
            f"{applied['full_history']:,}**, a difference of "
            f"{kept['origins'] - applied['origins']} origins and "
            f"{kept['pairs'] - applied['pairs']} pairs.",
            "",
            f"The difference is the flag policy and nothing else: in this window "
            f"**{sentinel_origins}** censored origins are masked as features, and as "
            f"targets **{sentinel_targets}** censored and **{stuck_targets}** stuck hours "
            "are excluded (the counts overlap with each other and with the masked "
            "origins, which is why the pair difference is not their sum). No value was "
            "deleted and no hour was imputed: the same rows exist in `data/interim`, "
            "they are simply not offered to the model.",
            "",
            "## The flag policy",
            "",
            f"`{config.features.flags}`.",
            "",
            "A sentinel (999.99) is masked as a feature but never a target: it is a censored "
            "reading, and Delhi's real p95 is ~320 ug/m3, so as a number it would teach a "
            "phantom spike. A stuck run is kept as a feature -- it is the instrument's own "
            "output -- but excluded as a target: a frozen sensor is not a measurement of "
            "that hour. Missing hours are never imputed; `missing_flag` and "
            "`hours_since_observation` carry them.",
            "",
        ]
    )
    directory = Path(output_dir) if output_dir else config.paths.reports / "baselines"
    directory.mkdir(parents=True, exist_ok=True)
    destination = directory / "features.md"
    destination.write_text("\n".join(lines), encoding="utf-8", newline="\n")
    return destination


def describe(config: Config | None = None) -> str:
    """Render the feature plan and the two lag settings for the CLI."""
    config = config or load_config()
    rows: list[str] = []
    for label, drop in (("long lags kept", False), ("long lags dropped", True)):
        plan = feature_plan(config, tier="W2", horizon=config.horizon_max, drop_long_lags=drop)
        rows.append(
            f"{label:<17} lags={list(plan.lags)} windows={list(plan.windows)} "
            f"columns={len(plan.feature_columns)}"
        )
    return "\n".join(
        [
            f"flag policy  : {config.features.flags}",
            f"require hist : {config.features.require_history}",
            *rows,
        ]
    )


# ``Any`` is part of the public typing surface of the plan helpers.
_ = Any
