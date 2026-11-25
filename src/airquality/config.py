"""Typed, validated access to ``configs/config.yaml``.

Every tunable number in this project lives in the YAML file. This module is the
only place that reads it, so there is exactly one source of truth and no magic
number can drift into the model code.

Design notes
------------
* Loading is **strict**. A missing top-level section, an absolute path, or a
  path that escapes the project root raises :class:`ConfigError` instead of
  silently falling back to something we invented.
* Paths are returned already resolved against the project root, so callers
  never need to know where the repository lives. The YAML itself must stay
  relative.
* :func:`validate_config` returns a list of problems rather than raising, so the
  CLI can print all of them at once.
* ``.env`` is loaded **once, at import time**, by :func:`load_env_file`. Every
  module then sees the same environment whether it was started from the CLI, from
  Streamlit or from a test.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "configs" / "config.yaml"
ENV_FILE = PROJECT_ROOT / ".env"


def load_env_file(path: str | Path | None = None) -> bool:
    """Load a ``.env`` file into ``os.environ`` and report whether it was found.

    Called once at import time so the owner's key in ``.env`` is actually used by
    ``io.api_key()``. ``override=False`` is deliberate: a variable set in the
    shell or by CI must win over the file, so a stale local ``.env`` can never
    silently replace a deployment's real configuration.

    The path defaults to ``<project root>/.env``. A **missing file is not an
    error**: a fresh clone and CI have no ``.env``, and the package must still
    import there. Tests pass a file inside ``tmp_path`` so they never touch the
    owner's real ``.env``.
    """
    target = Path(path) if path is not None else ENV_FILE
    if not target.is_file():
        return False
    return bool(load_dotenv(target, override=False))


load_env_file()

REQUIRED_TOP_LEVEL_KEYS = (
    "project",
    "paths",
    "station",
    "target",
    "horizons",
    "lags",
    "rolling_windows",
    "splits",
    "qc",
    "features",
    "thresholds",
    "seasons",
    "weather",
    "data",
    "api",
)

#: The tolerance below which a "purge gap" would let a training row see the
#: target window of a test row. Kept as a named constant, not a literal.
HOURS_PER_DAY = 24


class ConfigError(ValueError):
    """The configuration is missing a key, has a wrong type, or contradicts itself."""


# --------------------------------------------------------------------------
# small, strict readers
# --------------------------------------------------------------------------
def _get(mapping: Any, key: str, where: str) -> Any:
    if not isinstance(mapping, dict):
        raise ConfigError(f"{where} must be a mapping, got {type(mapping).__name__}")
    if key not in mapping:
        raise ConfigError(f"missing key {where}.{key}")
    return mapping[key]


def _as_int(value: Any, where: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{where} must be an integer, got {value!r}")
    return value


def _as_float(value: Any, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{where} must be a number, got {value!r}")
    return float(value)


def _as_bool(value: Any, where: str) -> bool:
    if not isinstance(value, bool):
        raise ConfigError(f"{where} must be true/false, got {value!r}")
    return value


def _as_date(value: Any, where: str) -> date:
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value)
        except ValueError as exc:
            raise ConfigError(f"{where} must be YYYY-MM-DD, got {value!r}") from exc
    raise ConfigError(f"{where} must be a date, got {value!r}")


def _as_int_tuple(value: Any, where: str) -> tuple[int, ...]:
    if not isinstance(value, list) or not value:
        raise ConfigError(f"{where} must be a non-empty list")
    return tuple(_as_int(item, f"{where}[{index}]") for index, item in enumerate(value))


def _relative_dir(value: Any, where: str) -> Path:
    """Return an absolute path inside the project root, from a relative string."""
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{where} must be a non-empty relative path")
    candidate = Path(value)
    if candidate.is_absolute() or candidate.drive:
        raise ConfigError(f"{where} must be relative to the project root, got {value!r}")
    resolved = (PROJECT_ROOT / candidate).resolve()
    if resolved != PROJECT_ROOT and PROJECT_ROOT not in resolved.parents:
        raise ConfigError(f"{where} escapes the project root: {value!r}")
    return resolved


# --------------------------------------------------------------------------
# typed views
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class Station:
    station_id: str
    name: str
    city: str
    state: str
    latitude: float | None
    longitude: float | None


@dataclass(frozen=True)
class Paths:
    root: Path
    raw: Path
    interim: Path
    processed: Path
    app: Path
    models: Path
    reports: Path
    figures: Path
    split_registry: Path


@dataclass(frozen=True)
class SplitSpec:
    train_start: date
    train_end: date
    test_start: date
    test_end: date
    purge_gap_hours: int
    n_folds: int
    val_months_per_fold: int
    calibration_days: int


@dataclass(frozen=True)
class QC:
    """The P3 quality-control thresholds. Every one of them flags; none deletes."""

    sentinel_min: float
    plausible_max: float
    stuck_run_min_hours: int
    jump_max_per_hour: float


@dataclass(frozen=True)
class FlagPolicy:
    """What P4 does with P3's flags. Every value is a decision, made in the config."""

    sentinel_features: str
    sentinel_targets: str
    stuck_features: str
    stuck_targets: str


@dataclass(frozen=True)
class FeatureSpec:
    """How the feature matrix is built (P4).

    ``drop_long_lags`` is the one-line switch P5 tests: it keeps only lags and
    windows up to ``long_lag_threshold`` hours. ``require_history`` says which rows
    the matrix demands a usable history for (``none``, ``max_lag``, ``complete``).
    """

    drop_long_lags: bool
    long_lag_threshold: int
    require_history: str
    flags: FlagPolicy


@dataclass(frozen=True)
class Thresholds:
    naaqs_pm25_24h: float
    naaqs_pm25_annual: float
    rolling_window_hours: int


@dataclass(frozen=True)
class WeatherSource:
    """One archived-forecast series and the lead inside which it is a real forecast.

    ``lead_hours`` is the effective lead measured (GFS) or inferred (JMA) in
    ``reports/audit/weather_tiers*.md``. ``lead_status`` carries the evidence label
    verbatim so no code path can quietly upgrade "PARTIALLY VERIFIED".
    """

    model: str
    series: str
    lead_hours: int
    lead_status: str


@dataclass(frozen=True)
class WeatherTier:
    tier_id: str
    description: str
    allowed: bool
    models: tuple[str, ...]
    window_start: date | None
    window_end: date | None
    oracle_only: bool
    sources: tuple[WeatherSource, ...] = ()


@dataclass(frozen=True)
class Config:
    """Resolved, immutable view of ``configs/config.yaml``."""

    source_path: Path
    raw: dict[str, Any]
    paths: Paths
    station_primary: Station
    station_backups: tuple[Station, ...]
    station_cross_city: tuple[Station, ...]
    target_parameter: str
    target_unit: str
    local_timezone: str
    storage_timezone: str
    frequency: str
    horizon_min: int
    horizon_max: int
    horizon_benchmark: tuple[int, ...]
    lags: tuple[int, ...]
    rolling_windows: tuple[int, ...]
    splits: SplitSpec
    qc: QC
    features: FeatureSpec
    thresholds: Thresholds
    seasons: dict[str, tuple[int, ...]]
    weather_tiers: dict[str, WeatherTier]
    weather_variables: tuple[str, ...]
    weather_grid: tuple[float, float]
    xkdr_base_url: str
    xkdr_max_rows: int
    xkdr_chunk_days: int
    openaq_base_url: str
    api: dict[str, Any]
    app_title: str
    app_stale_after_days: int

    # -- helpers ---------------------------------------------------------
    def resolve(self, relative: str | Path) -> Path:
        """Resolve a path from the YAML against the project root."""
        return _relative_dir(str(relative), "path")

    @property
    def station_ids(self) -> tuple[str, ...]:
        return tuple(
            station.station_id
            for station in (self.station_primary, *self.station_backups, *self.station_cross_city)
        )

    @property
    def max_lag_hours(self) -> int:
        return max(self.lags)


# --------------------------------------------------------------------------
# parsing
# --------------------------------------------------------------------------
def _parse_station(payload: Any, where: str) -> Station:
    coordinates: list[float | None] = []
    for key in ("latitude", "longitude"):
        value = payload.get(key) if isinstance(payload, dict) else None
        coordinates.append(None if value is None else _as_float(value, f"{where}.{key}"))
    return Station(
        station_id=str(_get(payload, "id", where)),
        name=str(_get(payload, "name", where)),
        city=str(_get(payload, "city", where)),
        state=str(payload.get("state", "")),
        latitude=coordinates[0],
        longitude=coordinates[1],
    )


def _parse_tiers(payload: Any) -> dict[str, WeatherTier]:
    if not isinstance(payload, dict) or not payload:
        raise ConfigError("weather.tiers must be a non-empty mapping")
    tiers: dict[str, WeatherTier] = {}
    for tier_id, body in payload.items():
        where = f"weather.tiers.{tier_id}"
        model = body.get("model")
        models = (str(model),) if model else ()
        sources_payload = body.get("sources", [])
        if not isinstance(sources_payload, list):
            raise ConfigError(f"{where}.sources must be a list")
        sources = tuple(
            WeatherSource(
                model=str(_get(item, "model", f"{where}.sources[{index}]")),
                series=str(_get(item, "series", f"{where}.sources[{index}]")),
                lead_hours=_as_int(
                    _get(item, "lead_hours", f"{where}.sources[{index}]"),
                    f"{where}.sources[{index}].lead_hours",
                ),
                lead_status=str(item.get("lead_status", "UNLABELLED")),
            )
            for index, item in enumerate(sources_payload)
        )
        start_value = body.get("window_start")
        end_value = body.get("window_end")
        window_start = (
            None if start_value is None else _as_date(start_value, f"{where}.window_start")
        )
        window_end = None if end_value is None else _as_date(end_value, f"{where}.window_end")
        tiers[str(tier_id)] = WeatherTier(
            tier_id=str(tier_id),
            description=str(body.get("description", "")),
            allowed=_as_bool(body.get("allowed", True), f"{where}.allowed"),
            models=models,
            window_start=window_start,
            window_end=window_end,
            oracle_only=_as_bool(body.get("oracle_only", False), f"{where}.oracle_only"),
            sources=sources,
        )
    return tiers


def load_config(path: str | Path | None = None) -> Config:
    """Load and type-check the configuration. Raises :class:`ConfigError`."""
    source = Path(path) if path is not None else DEFAULT_CONFIG_PATH
    source = source if source.is_absolute() else (PROJECT_ROOT / source)
    if not source.is_file():
        raise ConfigError(f"config file not found: {source}")

    with source.open("r", encoding="utf-8") as handle:
        payload = yaml.safe_load(handle)
    if not isinstance(payload, dict):
        raise ConfigError(f"{source} does not contain a YAML mapping")

    for key in REQUIRED_TOP_LEVEL_KEYS:
        if key not in payload:
            raise ConfigError(f"missing top-level key: {key}")

    path_payload = payload["paths"]
    paths = Paths(
        root=PROJECT_ROOT,
        raw=_relative_dir(_get(path_payload, "raw", "paths"), "paths.raw"),
        interim=_relative_dir(_get(path_payload, "interim", "paths"), "paths.interim"),
        processed=_relative_dir(_get(path_payload, "processed", "paths"), "paths.processed"),
        app=_relative_dir(_get(path_payload, "app", "paths"), "paths.app"),
        models=_relative_dir(_get(path_payload, "models", "paths"), "paths.models"),
        reports=_relative_dir(_get(path_payload, "reports", "paths"), "paths.reports"),
        figures=_relative_dir(_get(path_payload, "figures", "paths"), "paths.figures"),
        split_registry=_relative_dir(
            _get(path_payload, "split_registry", "paths"), "paths.split_registry"
        ),
    )

    station_payload = payload["station"]
    backups = station_payload.get("backups", [])
    cross_city = station_payload.get("cross_city", [])
    if not isinstance(backups, list) or not isinstance(cross_city, list):
        raise ConfigError("station.backups and station.cross_city must be lists")

    target = payload["target"]
    horizons = payload["horizons"]
    splits_payload = payload["splits"]
    walk_forward = splits_payload.get("walk_forward", {})
    calibration = splits_payload.get("calibration", {})
    thresholds = payload["thresholds"]
    qc_payload = payload["qc"]
    features_payload = payload["features"]
    flags_payload = _get(features_payload, "flags", "features")

    seasons_payload = payload["seasons"]
    if not isinstance(seasons_payload, dict) or not seasons_payload:
        raise ConfigError("seasons must be a non-empty mapping")
    seasons = {
        str(name): _as_int_tuple(months, f"seasons.{name}")
        for name, months in seasons_payload.items()
    }

    weather = payload["weather"]
    grid = _get(weather, "grid", "weather")
    data_payload = payload["data"]
    xkdr = _get(data_payload, "xkdr", "data")
    openaq = data_payload.get("openaq", {})
    app_payload = payload.get("app", {})

    return Config(
        source_path=source,
        raw=payload,
        paths=paths,
        station_primary=_parse_station(
            _get(station_payload, "primary", "station"), "station.primary"
        ),
        station_backups=tuple(
            _parse_station(item, f"station.backups[{index}]")
            for index, item in enumerate(backups)
        ),
        station_cross_city=tuple(
            _parse_station(item, f"station.cross_city[{index}]")
            for index, item in enumerate(cross_city)
        ),
        target_parameter=str(_get(target, "parameter", "target")),
        target_unit=str(_get(target, "unit", "target")),
        local_timezone=str(_get(target, "local_timezone", "target")),
        storage_timezone=str(_get(target, "storage_timezone", "target")),
        frequency=str(_get(target, "frequency", "target")),
        horizon_min=_as_int(_get(horizons, "min", "horizons"), "horizons.min"),
        horizon_max=_as_int(_get(horizons, "max", "horizons"), "horizons.max"),
        horizon_benchmark=_as_int_tuple(
            _get(horizons, "benchmark", "horizons"), "horizons.benchmark"
        ),
        lags=_as_int_tuple(payload["lags"], "lags"),
        rolling_windows=_as_int_tuple(payload["rolling_windows"], "rolling_windows"),
        splits=SplitSpec(
            train_start=_as_date(
                _get(splits_payload, "train_start", "splits"), "splits.train_start"
            ),
            train_end=_as_date(_get(splits_payload, "train_end", "splits"), "splits.train_end"),
            test_start=_as_date(_get(splits_payload, "test_start", "splits"), "splits.test_start"),
            test_end=_as_date(_get(splits_payload, "test_end", "splits"), "splits.test_end"),
            purge_gap_hours=_as_int(
                _get(splits_payload, "purge_gap_hours", "splits"), "splits.purge_gap_hours"
            ),
            n_folds=_as_int(walk_forward.get("n_folds", 5), "splits.walk_forward.n_folds"),
            val_months_per_fold=_as_int(
                walk_forward.get("val_months_per_fold", 3),
                "splits.walk_forward.val_months_per_fold",
            ),
            calibration_days=_as_int(
                calibration.get("window_days", 90), "splits.calibration.window_days"
            ),
        ),
        qc=QC(
            sentinel_min=_as_float(
                _get(qc_payload, "sentinel_min", "qc"), "qc.sentinel_min"
            ),
            plausible_max=_as_float(
                _get(qc_payload, "plausible_max", "qc"), "qc.plausible_max"
            ),
            stuck_run_min_hours=_as_int(
                _get(qc_payload, "stuck_run_min_hours", "qc"), "qc.stuck_run_min_hours"
            ),
            jump_max_per_hour=_as_float(
                _get(qc_payload, "jump_max_per_hour", "qc"), "qc.jump_max_per_hour"
            ),
        ),
        features=FeatureSpec(
            drop_long_lags=_as_bool(
                _get(features_payload, "drop_long_lags", "features"),
                "features.drop_long_lags",
            ),
            long_lag_threshold=_as_int(
                _get(features_payload, "long_lag_threshold", "features"),
                "features.long_lag_threshold",
            ),
            require_history=str(
                _get(features_payload, "require_history", "features")
            ),
            flags=FlagPolicy(
                sentinel_features=str(
                    _get(flags_payload, "sentinel_features", "features.flags")
                ),
                sentinel_targets=str(
                    _get(flags_payload, "sentinel_targets", "features.flags")
                ),
                stuck_features=str(_get(flags_payload, "stuck_features", "features.flags")),
                stuck_targets=str(_get(flags_payload, "stuck_targets", "features.flags")),
            ),
        ),
        thresholds=Thresholds(
            naaqs_pm25_24h=_as_float(
                _get(thresholds, "naaqs_pm25_24h", "thresholds"), "thresholds.naaqs_pm25_24h"
            ),
            naaqs_pm25_annual=_as_float(
                thresholds.get("naaqs_pm25_annual", 0.0), "thresholds.naaqs_pm25_annual"
            ),
            rolling_window_hours=_as_int(
                _get(thresholds, "rolling_window_hours", "thresholds"),
                "thresholds.rolling_window_hours",
            ),
        ),
        seasons=seasons,
        weather_tiers=_parse_tiers(_get(weather, "tiers", "weather")),
        weather_variables=tuple(
            str(name)
            for name in _get(weather, "variables", "weather")
            if isinstance(name, str) and name
        ),
        weather_grid=(
            _as_float(_get(grid, "latitude", "weather.grid"), "weather.grid.latitude"),
            _as_float(_get(grid, "longitude", "weather.grid"), "weather.grid.longitude"),
        ),
        xkdr_base_url=str(_get(xkdr, "base_url", "data.xkdr")).rstrip("/"),
        xkdr_max_rows=_as_int(
            _get(xkdr, "max_rows_per_query", "data.xkdr"), "data.xkdr.max_rows_per_query"
        ),
        xkdr_chunk_days=_as_int(
            _get(xkdr, "request_chunk_days", "data.xkdr"), "data.xkdr.request_chunk_days"
        ),
        openaq_base_url=str(openaq.get("base_url", "https://api.openaq.org/v3")).rstrip("/"),
        api=dict(_get(payload, "api", "config")),
        app_title=str(app_payload.get("title", "Air Quality Forecasting")),
        app_stale_after_days=_as_int(
            app_payload.get("stale_after_days", 30), "app.stale_after_days"
        ),
    )


# --------------------------------------------------------------------------
# consistency checks
# --------------------------------------------------------------------------
def validate_config(config: Config) -> list[str]:
    """Return every internal inconsistency found, as human-readable messages."""
    problems: list[str] = []
    splits = config.splits
    thresholds = config.thresholds

    if splits.train_start >= splits.train_end:
        problems.append(
            f"splits.train_start ({splits.train_start}) must be before "
            f"splits.train_end ({splits.train_end})"
        )
    if splits.test_start > splits.test_end:
        problems.append(
            f"splits.test_start ({splits.test_start}) must not be after "
            f"splits.test_end ({splits.test_end})"
        )
    if splits.test_start <= splits.train_end:
        problems.append(
            "the test window must not overlap the training window: "
            f"train ends {splits.train_end} but test starts {splits.test_start}"
        )

    required_gap = config.max_lag_hours + config.horizon_max
    if splits.purge_gap_hours < required_gap:
        problems.append(
            f"splits.purge_gap_hours ({splits.purge_gap_hours}) must be at least "
            f"max(lags) + max(horizon) = {config.max_lag_hours} + {config.horizon_max} "
            f"= {required_gap}"
        )

    if thresholds.rolling_window_hours != HOURS_PER_DAY:
        problems.append(
            "thresholds.rolling_window_hours must be 24: the NAAQS PM2.5 standard is a "
            f"24-hour average, not a {thresholds.rolling_window_hours}-hour one"
        )
    if thresholds.naaqs_pm25_24h <= 0:
        problems.append("thresholds.naaqs_pm25_24h must be positive")

    if config.horizon_min < 1:
        problems.append("horizons.min must be at least 1")
    if config.horizon_max < config.horizon_min:
        problems.append("horizons.max must be at least horizons.min")
    if config.horizon_benchmark and max(config.horizon_benchmark) > config.horizon_max:
        problems.append(
            f"horizons.benchmark contains {max(config.horizon_benchmark)}, "
            f"above horizons.max ({config.horizon_max})"
        )
    if config.horizon_benchmark and min(config.horizon_benchmark) < config.horizon_min:
        problems.append(
            f"horizons.benchmark contains {min(config.horizon_benchmark)}, "
            f"below horizons.min ({config.horizon_min})"
        )

    if any(lag < 1 for lag in config.lags):
        problems.append("every value in lags must be >= 1")
    if any(window < 1 for window in config.rolling_windows):
        problems.append("every value in rolling_windows must be >= 1")

    duplicates = {sid for sid in config.station_ids if config.station_ids.count(sid) > 1}
    if duplicates:
        problems.append(
            f"duplicate station ids across primary/backups/cross_city: {sorted(duplicates)}"
        )

    tiers = config.weather_tiers
    for required in ("W0", "W1", "W2", "W3"):
        if required not in tiers:
            problems.append(f"weather.tiers is missing {required}")

    w3 = tiers.get("W3")
    if w3 is not None and (w3.allowed or not w3.oracle_only):
        problems.append(
            "W3 (future observed weather) is an oracle: it must set allowed: false and "
            "oracle_only: true so it can never be selected as a model feature tier"
        )

    w2 = tiers.get("W2")
    if w2 is not None:
        if not w2.models:
            problems.append(
                "weather.tiers.W2 must name an explicit model: the API default "
                "(best_match) is byte-identical to the reanalysis and would leak the answer"
            )
        if any(model in {"best_match", "previous_runs", "previous-runs"} for model in w2.models):
            problems.append("weather.tiers.W2 must not use best_match or previous-runs")
        if w2.window_start is None or w2.window_end is None:
            problems.append("weather.tiers.W2 needs window_start and window_end")
        elif w2.window_start > w2.window_end:
            problems.append("weather.tiers.W2 window_start must be before window_end")

    for name, months in config.seasons.items():
        if any(month < 1 or month > 12 for month in months):
            problems.append(f"seasons.{name} contains a month outside 1..12: {months}")

    qc = config.qc
    if qc.sentinel_min <= 0:
        problems.append("qc.sentinel_min must be positive")
    if qc.plausible_max <= qc.sentinel_min:
        problems.append(
            "qc.plausible_max must be above qc.sentinel_min: a censored ceiling value "
            "is not the same finding as an implausible one"
        )
    if qc.stuck_run_min_hours < 2:
        problems.append("qc.stuck_run_min_hours must be at least 2 to describe a run")
    if qc.jump_max_per_hour <= 0:
        problems.append("qc.jump_max_per_hour must be positive")

    flags = config.features.flags
    for name, value, allowed in (
        ("sentinel_features", flags.sentinel_features, {"mask", "keep"}),
        ("stuck_features", flags.stuck_features, {"mask", "keep"}),
        ("sentinel_targets", flags.sentinel_targets, {"exclude", "keep"}),
        ("stuck_targets", flags.stuck_targets, {"exclude", "keep"}),
    ):
        if value not in allowed:
            problems.append(
                f"features.flags.{name} is {value!r}; use one of {sorted(allowed)}"
            )
    if config.features.require_history not in {"none", "max_lag", "complete"}:
        problems.append(
            "features.require_history must be 'none', 'max_lag' or 'complete': a row "
            "is either kept with a missing history or dropped by a stated rule"
        )
    if config.features.long_lag_threshold < 1:
        problems.append("features.long_lag_threshold must be at least 1 h")

    for tier in config.weather_tiers.values():
        for source in tier.sources:
            if source.lead_hours < 0:
                problems.append(
                    f"weather.tiers.{tier.tier_id} source {source.model}: lead_hours "
                    "must not be negative"
                )

    if not config.weather_variables:
        problems.append("weather.variables must not be empty")
    if config.app_stale_after_days < 1:
        problems.append("app.stale_after_days must be at least 1")

    return problems


def assert_valid_config(config: Config) -> None:
    """Raise :class:`ConfigError` if the configuration contradicts itself."""
    problems = validate_config(config)
    if problems:
        joined = "\n".join(f"  - {problem}" for problem in problems)
        raise ConfigError(f"configuration is inconsistent:\n{joined}")


def summary(config: Config) -> str:
    """Render the resolved configuration for ``python -m airquality config``."""
    tiers = ", ".join(
        f"{tier.tier_id}{'' if tier.allowed else ' (forbidden)'}"
        for tier in config.weather_tiers.values()
    )
    station = config.station_primary
    lines = [
        f"config file      : {config.source_path}",
        f"project root     : {config.paths.root}",
        f"station          : {station.station_id} ({station.name}), "
        f"{station.latitude}, {station.longitude}",
        f"target           : {config.target_parameter} [{config.target_unit}], "
        f"{config.frequency} stored in {config.storage_timezone}, "
        f"shown in {config.local_timezone}",
        f"horizons         : {config.horizon_min}-{config.horizon_max} h, "
        f"benchmark {list(config.horizon_benchmark)}",
        f"lags             : {list(config.lags)}",
        f"rolling windows  : {list(config.rolling_windows)}",
        f"train window     : {config.splits.train_start} -> {config.splits.train_end}",
        f"test window      : {config.splits.test_start} -> {config.splits.test_end}",
        f"purge gap        : {config.splits.purge_gap_hours} h "
        f"(max lag {config.max_lag_hours} + horizon {config.horizon_max})",
        f"features         : long lags {'dropped' if config.features.drop_long_lags else 'kept'}, "
        f"require_history={config.features.require_history}",
        f"exceedance       : {config.thresholds.rolling_window_hours}-h mean > "
        f"{config.thresholds.naaqs_pm25_24h} {config.target_unit}",
        f"weather tiers    : {tiers}",
        f"weather grid     : {config.weather_grid}",
        "paths:",
    ]
    lines.extend(
        f"  {name:<14}: {getattr(config.paths, name)}"
        for name in (
            "raw",
            "interim",
            "processed",
            "app",
            "models",
            "reports",
            "figures",
            "split_registry",
        )
    )
    return "\n".join(lines)
