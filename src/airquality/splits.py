"""Chronological splits, with the purge gap honoured per horizon.

The rule this module implements
-------------------------------
The validation report measured the damage the configured dates do on their own:
``train_end`` is 2023-08-31 and ``test_start`` is 2023-09-01, so the configured
purge gap is **zero hours** even though ``purge_gap_hours`` is 192. 22 observed
origins on the final training day had a target inside the frozen window, which is
275 contaminated (origin, horizon) pairs.

So a training row is admissible only if

    origin + horizon < the boundary it must not cross

which for the final training slice means ``origin + h < test_start``. That is
:func:`last_admissible_origin`, defined once, per horizon, so the feature builder
and the evaluator cannot drift apart. The condition is *strict*: an origin whose
target lands exactly on the boundary is excluded, which is why the helper subtracts
one grid hour as well as the horizon.

The same reading applies between walk-forward folds: a fold's training origins end
``purge_gap_hours`` before its validation period begins (192 h = 168 h of lag +
24 h of horizon), so no training row's target can land in that fold's validation
period.

Why the registry lives at a committed path
------------------------------------------
A frozen split that sits in ``data/processed/`` (git-ignored) is not frozen: it can
drift between P4 and P7 and nobody would notice. ``paths.split_registry`` therefore
points at ``data/splits/splits.json``, which is committed, and the file carries a
SHA-256 of its own content so a rebuild that produces a different split is visible
as a changed file rather than as a puzzling number in P7.
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from airquality import guard
from airquality.config import Config, load_config

PHASE = "P4"

logger = logging.getLogger(__name__)

REGISTRY_VERSION = 1
CHECKSUM_KEY = "sha256"
HOUR = pd.Timedelta(hours=1)


class SplitError(ValueError):
    """The configured dates cannot produce a purged chronological split."""


# --------------------------------------------------------------------------
# the purge clamp -- one definition, used by both the builder and the report
# --------------------------------------------------------------------------
def last_admissible_origin(
    config: Config, horizon: int, *, before: pd.Timestamp | None = None
) -> pd.Timestamp:
    """The last origin whose target at ``horizon`` is strictly before ``before``.

    ``before`` defaults to the frozen test window's first instant (18:30 UTC on
    31 August, from :func:`airquality.guard.test_window_bounds`). Origins and
    targets sit on the same hourly grid, so the last admissible origin is
    ``before - horizon - 1 h``: subtracting only the horizon would put the target
    exactly on the boundary, which the rule forbids.
    """
    if horizon < 1:
        raise SplitError(f"horizon must be at least 1, got {horizon}")
    boundary = before if before is not None else guard.test_window_bounds(config)[0]
    return pd.Timestamp(boundary) - pd.Timedelta(hours=horizon) - HOUR


def admissible_origins(
    origins: pd.DatetimeIndex,
    config: Config,
    horizon: int,
    *,
    before: pd.Timestamp | None = None,
) -> np.ndarray:
    """Boolean mask: which origins may predict ``horizon`` hours ahead.

    The condition is ``origin + horizon < before`` -- written out rather than
    compared against :func:`last_admissible_origin` so that a reader can check it
    against the prompt's sentence directly.
    """
    boundary = before if before is not None else guard.test_window_bounds(config)[0]
    return np.asarray(pd.DatetimeIndex(origins) + pd.Timedelta(hours=horizon) < boundary)


# --------------------------------------------------------------------------
# folds
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class Fold:
    """One walk-forward step: a training window and the validation block after it."""

    index: int
    train_start: pd.Timestamp
    train_end: pd.Timestamp  # exclusive: val_start - purge_gap_hours
    val_start: pd.Timestamp
    val_end: pd.Timestamp  # exclusive
    purge_gap_hours: int

    @property
    def name(self) -> str:
        return f"fold_{self.index}"

    def training_window(self) -> tuple[pd.Timestamp, pd.Timestamp]:
        """``(start, end_exclusive)`` for the origins of the training matrix."""
        return self.train_start, self.train_end

    def validation_window(self) -> tuple[pd.Timestamp, pd.Timestamp]:
        """``(start, end_exclusive)`` for both the origins and targets of a fold."""
        return self.val_start, self.val_end


def _month_start_utc(year: int, month: int, config: Config) -> pd.Timestamp:
    """First instant of a local calendar month, in aware UTC."""
    zone = ZoneInfo(config.local_timezone)
    naive = pd.Timestamp(year=year, month=month, day=1)
    return naive.tz_localize(zone).tz_convert("UTC")


def walk_forward_folds(config: Config | None = None) -> tuple[Fold, ...]:
    """Five chronological folds, each with three validation months.

    The last fold's validation block ends with the month containing ``train_end``,
    so the folds tile the final ``n_folds * val_months_per_fold`` months of the
    training period. Every fold's training set ends ``purge_gap_hours`` before its
    validation block begins; that gap is what makes the fold's training targets
    unable to reach into its validation period.
    """
    config = config or load_config()
    spec = config.splits
    end_month = pd.Period(pd.Timestamp(spec.train_end), freq="M")
    block = spec.val_months_per_fold
    span = spec.n_folds * block
    train_start = pd.Timestamp(spec.train_start).tz_localize(
        ZoneInfo(config.local_timezone)
    ).tz_convert("UTC")

    folds: list[Fold] = []
    for index in range(1, spec.n_folds + 1):
        first = end_month - span + (index - 1) * block + 1
        last = first + block - 1
        val_start = _month_start_utc(first.year, first.month, config)
        val_end = _month_start_utc(
            (last + 1).year, (last + 1).month, config
        )
        train_end = val_start - pd.Timedelta(hours=spec.purge_gap_hours)
        if train_start >= train_end:
            raise SplitError(
                f"fold {index}: a {spec.purge_gap_hours} h purge gap would leave no "
                f"training data ({train_start.isoformat()} >= {train_end.isoformat()}). "
                "Use fewer folds, shorter validation blocks, or a later train_start."
            )
        folds.append(
            Fold(
                index=index,
                train_start=train_start,
                train_end=train_end,
                val_start=val_start,
                val_end=val_end,
                purge_gap_hours=spec.purge_gap_hours,
            )
        )
    return tuple(folds)


def assert_purged(fold: Fold, config: Config | None = None) -> None:
    """Raise if a fold's training set could see into its own validation period.

    Two claims, both structural: the training window ends at least
    ``purge_gap_hours`` before validation begins, and no training origin's target
    at any horizon inside ``horizons.min..max`` reaches the validation start.
    """
    config = config or load_config()
    gap = fold.val_start - fold.train_end
    if gap < pd.Timedelta(hours=fold.purge_gap_hours):
        raise SplitError(
            f"{fold.name}: training ends {gap} before validation, less than the "
            f"{fold.purge_gap_hours} h purge gap"
        )
    last_origin = last_admissible_origin(config, config.horizon_max, before=fold.val_start)
    if fold.train_end > last_origin:
        raise SplitError(
            f"{fold.name}: training ends {fold.train_end.isoformat()}, after the last "
            f"origin admissible for h={config.horizon_max} ({last_origin.isoformat()})"
        )


def window_mask(stamps: pd.DatetimeIndex, window: tuple[pd.Timestamp, pd.Timestamp]) -> np.ndarray:
    """Rows of ``stamps`` inside ``[start, end)``."""
    start, end = window
    series = pd.DatetimeIndex(stamps)
    return np.asarray((series >= start) & (series < end))


# --------------------------------------------------------------------------
# the registry
# --------------------------------------------------------------------------
def _iso(stamp: pd.Timestamp | None) -> str | None:
    return None if stamp is None else pd.Timestamp(stamp).isoformat()


def split_definition(config: Config | None = None) -> dict[str, Any]:
    """The frozen split, without row counts: pure, and identical on every rebuild."""
    config = config or load_config()
    start, end = guard.test_window_bounds(config)
    folds = walk_forward_folds(config)
    for fold in folds:
        assert_purged(fold, config)

    last_origins = {
        str(horizon): _iso(last_admissible_origin(config, horizon, before=start))
        for horizon in range(config.horizon_min, config.horizon_max + 1)
    }
    return {
        "version": REGISTRY_VERSION,
        "note": (
            "Frozen chronological split. Rebuild with `python -m airquality splits`; "
            "the file is byte-stable and its sha256 covers every other key here."
        ),
        "timezone": config.local_timezone,
        "config": {
            "train_start": str(config.splits.train_start),
            "train_end": str(config.splits.train_end),
            "test_start": str(config.splits.test_start),
            "test_end": str(config.splits.test_end),
            "purge_gap_hours": config.splits.purge_gap_hours,
            "n_folds": config.splits.n_folds,
            "val_months_per_fold": config.splits.val_months_per_fold,
            "max_lag_hours": config.max_lag_hours,
            "max_horizon": config.horizon_max,
        },
        "test_window": {"start_utc": _iso(start), "end_utc": _iso(end)},
        "purge": {
            "rule": (
                "an origin o is admissible for horizon h only if o + h is strictly "
                "before the period it predicts into"
            ),
            "last_admissible_origin_utc": last_origins,
        },
        "folds": [
            {
                "fold": fold.index,
                "train_start_utc": _iso(fold.train_start),
                "train_end_utc": _iso(fold.train_end),
                "val_start_utc": _iso(fold.val_start),
                "val_end_utc": _iso(fold.val_end),
                "purge_gap_hours": fold.purge_gap_hours,
                "rows": {},
            }
            for fold in folds
        ],
    }


def registry_checksum(payload: dict[str, Any]) -> str:
    """SHA-256 of the registry's canonical JSON, excluding the checksum itself."""
    body = {key: value for key, value in payload.items() if key != CHECKSUM_KEY}
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def with_checksum(payload: dict[str, Any]) -> dict[str, Any]:
    """Return ``payload`` with its checksum added (the checksum never covers itself)."""
    stamped = dict(payload)
    stamped[CHECKSUM_KEY] = registry_checksum(payload)
    return stamped


def row_counts(
    config: Config | None = None, *, station_id: str | None = None
) -> list[dict[str, Any]]:
    """Measured row counts for every fold, from the cleaned layer.

    Counted at the strictest horizon (``config.horizon_max``), the one every tier
    table will quote: origins with an observed reading, pairs whose target is also
    observed, and pairs that additionally have the full 168-hour history the
    longest configured lag needs. These are the numbers P3's EDA published
    (67,136 / 63,958 / 59,960 for the whole training period at h = 24), so a
    mismatch here is a builder bug, not a data change.
    """
    from airquality import clean, features

    config = config or load_config()
    station = station_id or config.station_primary.station_id
    frame = clean.read_interim_series(config, station, config.target_parameter)
    horizon = config.horizon_max
    rows: list[dict[str, Any]] = []
    for fold in walk_forward_folds(config):
        train = features.row_counts(
            frame, horizon, config=config, window=fold.training_window()
        )
        val = features.row_counts(frame, horizon, config=config, window=fold.validation_window())
        rows.append(
            {
                "fold": fold.index,
                "horizon": horizon,
                "train_origins": train["origins"],
                "train_pairs": train["pairs"],
                "train_full_history": train["full_history"],
                "val_origins": val["origins"],
                "val_pairs": val["pairs"],
                "val_full_history": val["full_history"],
            }
        )
    return rows


def build_splits(config: Config | None = None) -> dict[str, Any]:
    """The complete registry payload: definition, measured row counts, checksum."""
    config = config or load_config()
    payload = split_definition(config)
    counts = {str(row["fold"]): row for row in row_counts(config)}
    folds = []
    for entry in payload["folds"]:
        updated = dict(entry)
        measured = counts.get(str(entry["fold"]), {})
        updated["rows"] = {
            key: measured[key]
            for key in (
                "horizon",
                "train_origins",
                "train_pairs",
                "train_full_history",
                "val_origins",
                "val_pairs",
                "val_full_history",
            )
            if key in measured
        }
        folds.append(updated)
    payload["folds"] = folds
    return with_checksum(payload)


def write_registry(config: Config | None = None, *, path: Path | None = None) -> Path:
    """Write the frozen registry and return its path. Byte-stable by construction."""
    config = config or load_config()
    destination = Path(path) if path is not None else config.paths.split_registry
    payload = build_splits(config)
    destination.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, indent=1, sort_keys=True, ensure_ascii=True) + "\n"
    destination.write_text(text, encoding="utf-8", newline="\n")
    return destination


def read_registry(config: Config | None = None, *, path: Path | None = None) -> dict[str, Any]:
    """Read the frozen registry, verifying its checksum."""
    config = config or load_config()
    source = Path(path) if path is not None else config.paths.split_registry
    if not source.is_file():
        raise FileNotFoundError(f"{source} does not exist: run `python -m airquality splits`")
    payload = json.loads(source.read_text(encoding="utf-8"))
    expected = payload.get(CHECKSUM_KEY)
    actual = registry_checksum(payload)
    if expected != actual:
        raise SplitError(
            f"{source} has been modified: recorded sha256 {expected}, recomputed {actual}"
        )
    return payload


def folds_from_registry(payload: dict[str, Any]) -> tuple[Fold, ...]:
    """Reconstruct :class:`Fold` objects from a registry payload (for the evaluator)."""
    return tuple(
        Fold(
            index=int(entry["fold"]),
            train_start=pd.Timestamp(entry["train_start_utc"]),
            train_end=pd.Timestamp(entry["train_end_utc"]),
            val_start=pd.Timestamp(entry["val_start_utc"]),
            val_end=pd.Timestamp(entry["val_end_utc"]),
            purge_gap_hours=int(entry["purge_gap_hours"]),
        )
        for entry in payload["folds"]
    )


def assert_folds_match(payload: dict[str, Any], folds: tuple[Fold, ...]) -> None:
    """Raise if the folds rebuilt from the config are not the frozen ones.

    This is what makes the registry load-bearing rather than decorative: the
    evaluation reads its folds from the config, and this check refuses to score
    anything if those folds have drifted from the committed file since P4.
    """
    recorded = folds_from_registry(payload)
    if recorded != folds:
        raise SplitError(
            "the walk-forward folds rebuilt from configs/config.yaml do not match the "
            f"frozen registry (recorded {len(recorded)} folds, rebuilt {len(folds)}). "
            "Either the config moved or the registry was not rebuilt deliberately."
        )


def describe(config: Config | None = None) -> str:
    """Render the folds for the CLI."""
    payload = build_splits(config)
    lines = [
        f"split registry : {payload[CHECKSUM_KEY]}",
        f"test window    : {payload['test_window']['start_utc']} -> "
        f"{payload['test_window']['end_utc']} (exclusive)",
        f"purge rule     : {payload['purge']['rule']}",
        "",
        "fold  train start (UTC)          train end (UTC)            "
        "val start (UTC)            val end (UTC)              gap  rows",
    ]
    for entry in payload["folds"]:
        rows = entry.get("rows", {})
        lines.append(
            f"{entry['fold']:>4}  {entry['train_start_utc']}  {entry['train_end_utc']}  "
            f"{entry['val_start_utc']}  {entry['val_end_utc']}  "
            f"{entry['purge_gap_hours']:>3}h  "
            f"{rows.get('train_pairs', 0):>5} / {rows.get('val_pairs', 0):>4}"
        )
    return "\n".join(lines)


def run(config: Config | None = None, *, quiet: bool = False) -> Path:
    """Write the registry and log the folds. The one entry point the CLI calls."""
    config = config or load_config()
    destination = write_registry(config)
    if not quiet:
        logger.info("wrote %s", destination)
    return destination


__all__ = [
    "Fold",
    "SplitError",
    "admissible_origins",
    "assert_folds_match",
    "assert_purged",
    "build_splits",
    "describe",
    "folds_from_registry",
    "last_admissible_origin",
    "read_registry",
    "registry_checksum",
    "row_counts",
    "run",
    "split_definition",
    "walk_forward_folds",
    "window_mask",
    "with_checksum",
    "write_registry",
]

# ``asdict`` is imported for callers that want a raw dataclass view of a fold.
_ = asdict
