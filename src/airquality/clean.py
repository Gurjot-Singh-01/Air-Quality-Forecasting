"""Cleaning: one honest representation of the raw layer.

What "clean" means here
-----------------------
P3 exists to make the data honest, not to make it tidy. Every rule below is a
claim about the world -- that this value is censored, that this hour was never
measured, that this reading sat inside a stuck run -- and the honest form of that
claim is a **flag on a row**. Nothing is deleted, capped, interpolated or
forward-filled. A reader who can see the flags can disagree with a rule and still
use the data; a reader who sees only a tidied series cannot.

So each cleaned file carries, besides the value:

``is_missing``
    True where the hour exists on the grid but was never reported.
``is_sentinel``
    Instrument-ceiling value (>= ``qc.sentinel_min``). Kept unchanged.
``is_stuck``
    Inside a run of at least ``qc.stuck_run_min_hours`` identical consecutive
    values. Kept unchanged.
``is_out_of_range``
    Negative (value set to NaN and counted, never floored to zero) or above
    ``qc.plausible_max``. Counted in the report.
``is_imputed``
    Always False. It exists so that "no imputation" is a fact a reader can check
    rather than a promise, and so any future filling has somewhere to show itself.

Two representation decisions worth knowing
------------------------------------------
**The UTC hour grid is offset by 30 minutes.** XKDR publishes a naive IST
wall-clock stamp (``collected_at``), so the first Shadipur reading -- 2015-03-23
17:00 IST -- becomes 2015-03-23 **11:30 UTC**. India has no DST in this record,
but the conversion uses the localisation API anyway (``io.to_utc``), and the grid
is built on the local clock and converted once, so the grid is exactly the set of
hours the sensor could have reported: 8,760 in 2015, 8,784 in 2016.

That offset is the project's real join hazard: a weather hour is at **:00** UTC, so
no air hour ever matches a weather hour on the exact instant. Matching the raw
naive clock labels against the weather clock is the tempting wrong fix and yields
the wrong hour. :func:`map_air_to_weather_hour` is the one documented mapping (the
whole UTC hour containing the air hour's midpoint), and P4 must use it for every
weather join rather than re-inventing one.

**Grid completion is per local calendar year**, matching the raw audit's
``hours_expected`` exactly. That makes "coverage is unchanged by cleaning" a
checkable equality rather than an opinion: cleaning changes the representation of
coverage, not its value.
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

from airquality import io
from airquality.config import Config, load_config

PHASE = "P3"

logger = logging.getLogger(__name__)

REQUIRED_RAW_COLUMNS = ("station_id", "parameter_name", "unit", "collected_at", "value")

#: Column order of a cleaned air file. Fixed so the Parquet bytes are stable.
AIR_COLUMNS = (
    "station_id",
    "parameter",
    "unit",
    "timestamp_utc",
    "value",
    "is_missing",
    "is_sentinel",
    "is_stuck",
    "is_out_of_range",
    "is_imputed",
)

#: Column order of a cleaned weather file. The instrument flags do not apply: a
#: weather variable is model output, not a sensor that can saturate or stick.
WEATHER_COLUMNS = ("series", "timestamp_utc", "is_missing")

MANIFEST_NAME = "manifest.json"


@dataclass(frozen=True)
class CleanStats:
    """Everything the cleaning step did to one file, counted rather than described."""

    station_id: str
    parameter: str
    year: int
    rows_in: int
    grid_hours: int
    observed_hours: int
    missing_hours: int
    duplicate_groups: int
    duplicate_rows_removed: int
    conflict_groups: int
    conflict_rows_removed: int
    negative_values: int
    out_of_range_above: int
    sentinel_rows: int
    stuck_rows: int
    longest_stuck_run: int
    files: int


# --------------------------------------------------------------------------
# grid and timezone
# --------------------------------------------------------------------------
def hours_in_local_year(year: int) -> int:
    """Number of hours in a local calendar year (366 x 24 in a leap year)."""
    return (pd.Timestamp(f"{year}-12-31") - pd.Timestamp(f"{year}-01-01")).days * 24 + 24


def hourly_grid(year: int, timezone: str) -> pd.DatetimeIndex:
    """A complete hourly grid for one local calendar year, in aware UTC.

    Built on the local clock and converted once, so the grid holds exactly the
    instants a station could have stamped: IST hours land on :30 UTC. Using a UTC
    year instead would shift the grid half an hour and silently exclude the first
    local hour of the year.
    """
    start = pd.Timestamp(f"{year}-01-01 00:00").tz_localize(ZoneInfo(timezone))
    index = pd.date_range(start, periods=hours_in_local_year(year), freq="h")
    return index.tz_convert("UTC")


def map_air_to_weather_hour(timestamps: pd.Series) -> pd.Series:
    """Map air-hour stamps to the whole UTC hour that contains the hour's midpoint.

    The air grid sits on :30 UTC, the weather grid on :00 UTC, so the two can never
    share an instant. An IST hour labelled 17:00 covers 11:30-12:30 UTC; its
    midpoint is 12:00 UTC, so it belongs with the weather hour stamped 12:00. That
    is ``ceil`` to the hour for a :30 offset, and it is a documented alignment
    decision, not a rounding convenience: matching 17:00 IST to 11:00 UTC would be
    half an hour early, and matching the raw labels to the weather clock (the naive
    join) would be five and a half hours wrong.
    """
    if not isinstance(timestamps.dtype, pd.DatetimeTZDtype):
        raise ValueError("map_air_to_weather_hour expects aware UTC timestamps")
    return timestamps.dt.tz_convert("UTC").dt.ceil("h")


def utc_year_grid(year: int) -> pd.DatetimeIndex:
    """A complete hourly grid for one UTC calendar year (for the weather layer)."""
    start = pd.Timestamp(f"{year}-01-01 00:00", tz="UTC")
    return pd.date_range(start, periods=hours_in_local_year(year), freq="h")


# --------------------------------------------------------------------------
# the QC measures (pure; the tests pin them against hand-computed answers)
# --------------------------------------------------------------------------
def stuck_mask(values: pd.Series, min_hours: int) -> tuple[pd.Series, int]:
    """Flag every value inside a run of ``min_hours`` or more identical values.

    A **missing value breaks a run**: two runs of the same value either side of a
    gap are not one run, because we do not know what the sensor reported while it
    was silent. Joining them across the hole would overstate the evidence.

    Returns the mask and the longest run length in the series.
    """
    array = values.to_numpy(dtype="float64")
    size = array.shape[0]
    if size == 0:
        return pd.Series(dtype=bool, index=values.index), 0
    change = np.ones(size, dtype=bool)
    if size > 1:
        nan_now = np.isnan(array[1:])
        nan_before = np.isnan(array[:-1])
        change[1:] = (array[1:] != array[:-1]) | nan_now | nan_before
    group = np.cumsum(change)
    lengths = pd.Series(group, index=values.index).groupby(group).transform("size")
    mask = (lengths >= min_hours) & values.notna()
    longest = int(lengths.max()) if size else 0
    return mask, longest


def duplicate_report(timestamps: pd.Series, values: pd.Series) -> tuple[pd.Series, dict[str, int]]:
    """Return a keep-mask (first in timestamp order) and the duplicate counts.

    Same timestamp, same value: one row is kept and the extra counted. Same
    timestamp, **different** values: the first in timestamp order is kept and the
    conflict is counted separately, because averaging two disagreeing readings or
    picking the larger one would invent a measurement nobody made.
    """
    stamps = timestamps.reset_index(drop=True)
    numbers = values.reset_index(drop=True)

    duplicated = stamps.duplicated(keep="first").to_numpy()
    keep = pd.Series(~duplicated, index=timestamps.index)

    groups = 0
    conflicts = 0
    same_value_groups = 0
    conflict_rows = 0
    for _, block in numbers.groupby(stamps.to_numpy(), sort=False):
        if len(block) < 2:
            continue
        groups += 1
        if block.nunique(dropna=True) <= 1:
            same_value_groups += 1
        else:
            conflicts += 1
            conflict_rows += len(block) - 1
    return keep, {
        "duplicate_groups": groups,
        "same_value_groups": same_value_groups,
        "conflict_groups": conflicts,
        "rows_removed": int(duplicated.sum()),
        "conflict_rows_removed": conflict_rows,
    }


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


# --------------------------------------------------------------------------
# the public cleaning function
# --------------------------------------------------------------------------
def _clean_frame(
    frame: pd.DataFrame, *, config: Config, year: int | None
) -> tuple[pd.DataFrame, CleanStats]:
    """Clean one station-parameter-year frame and return it with its counts."""
    absent = [name for name in REQUIRED_RAW_COLUMNS if name not in frame.columns]
    if absent:
        raise ValueError(f"raw frame is missing the columns {absent}")
    if frame.empty:
        raise ValueError("refusing to clean an empty frame: an empty year has no grid")

    local_stamps = pd.to_datetime(frame["collected_at"])
    years = sorted(int(value) for value in local_stamps.dt.year.unique())
    if len(years) != 1:
        raise ValueError(
            f"clean_hourly works on one calendar year at a time, got years {years}"
        )
    resolved_year = years[0]
    if year is not None and int(year) != resolved_year:
        raise ValueError(f"asked to clean year {year} but the frame holds {resolved_year}")

    stamps = io.to_utc(frame, "collected_at", source_timezone=config.local_timezone)
    stamps = stamps.dt.tz_convert("UTC").dt.as_unit("us")
    values = pd.to_numeric(frame["value"], errors="coerce").astype("float64")

    work = pd.DataFrame(
        {
            "timestamp_utc": stamps.reset_index(drop=True),
            "value": values.reset_index(drop=True),
        }
    )
    work = work.sort_values("timestamp_utc", kind="mergesort").reset_index(drop=True)
    stamp_series = pd.Series(pd.DatetimeIndex(work["timestamp_utc"]).tz_convert("UTC"))
    keep, duplicates = duplicate_report(stamp_series, work["value"])
    work = work.loc[keep.to_numpy()].reset_index(drop=True)

    # Out of range: negative readings are a measurement failure, not a low value.
    # The cell is emptied (NaN) and counted -- never floored to zero, which would
    # turn "unknown" into "cleanest air of the day".
    raw_values = work["value"].to_numpy(dtype="float64")
    negative = raw_values < 0
    too_high = raw_values > config.qc.plausible_max
    out_of_range = pd.Series(negative | too_high, index=work.index)
    work.loc[negative, "value"] = np.nan

    grid = hourly_grid(resolved_year, config.local_timezone)
    observed = pd.Series(True, index=pd.DatetimeIndex(work["timestamp_utc"]))
    values_on_grid = pd.Series(
        work["value"].to_numpy(), index=pd.DatetimeIndex(work["timestamp_utc"])
    )
    value_grid = values_on_grid.reindex(grid)
    present = observed.reindex(grid, fill_value=False).astype(bool)
    out_of_range_grid = out_of_range.set_axis(
        pd.DatetimeIndex(work["timestamp_utc"])
    ).reindex(grid, fill_value=False).astype(bool)
    sentinel_grid = (value_grid >= config.qc.sentinel_min).fillna(False)
    stuck_grid, longest_run = stuck_mask(value_grid, config.qc.stuck_run_min_hours)

    station_ids = sorted({str(value) for value in frame["station_id"].unique()})
    parameters = sorted({str(value) for value in frame["parameter_name"].unique()})
    units = sorted({str(value) for value in frame["unit"].dropna().unique()})
    if len(station_ids) != 1 or len(parameters) != 1:
        raise ValueError(
            f"one cleaned file must hold one series, got stations {station_ids} "
            f"and parameters {parameters}"
        )

    cleaned = pd.DataFrame(
        {
            "station_id": pd.Series([station_ids[0]] * len(grid), dtype="str"),
            "parameter": pd.Series([parameters[0]] * len(grid), dtype="str"),
            "unit": pd.Series([units[0] if units else ""] * len(grid), dtype="str"),
            "timestamp_utc": pd.DatetimeIndex(grid),
            "value": value_grid.to_numpy(dtype="float32"),
            "is_missing": ~present.to_numpy(),
            "is_sentinel": sentinel_grid.to_numpy(dtype=bool),
            "is_stuck": stuck_grid.to_numpy(dtype=bool),
            "is_out_of_range": out_of_range_grid.to_numpy(dtype=bool),
            "is_imputed": np.zeros(len(grid), dtype=bool),
        },
        columns=list(AIR_COLUMNS),
    )

    stats = CleanStats(
        station_id=station_ids[0],
        parameter=parameters[0],
        year=resolved_year,
        rows_in=int(len(frame)),
        grid_hours=int(len(grid)),
        observed_hours=int(present.sum()),
        missing_hours=int((~present).sum()),
        duplicate_groups=duplicates["duplicate_groups"],
        duplicate_rows_removed=int(duplicates["rows_removed"]),
        conflict_groups=duplicates["conflict_groups"],
        conflict_rows_removed=int(duplicates["conflict_rows_removed"]),
        negative_values=int(negative.sum()),
        out_of_range_above=int(too_high.sum()),
        sentinel_rows=int(cleaned["is_sentinel"].sum()),
        stuck_rows=int(cleaned["is_stuck"].sum()),
        longest_stuck_run=int(longest_run),
        files=0,
    )
    return cleaned, stats


def clean_hourly(
    frame: pd.DataFrame, *, config: Config | None = None, year: int | None = None
) -> pd.DataFrame:
    """Return a continuous hourly frame with explicit missingness.

    One station, one parameter, one calendar year -- the grain of a raw file. The
    result has a complete local-year grid in aware UTC, the value unchanged except
    where a negative reading was emptied and counted, and one flag per rule that
    fired. Nothing is filled: a missing hour is NaN with ``is_missing=True``.
    """
    config = config or load_config()
    cleaned, _ = _clean_frame(frame, config=config, year=year)
    return cleaned


# --------------------------------------------------------------------------
# the pipeline
# --------------------------------------------------------------------------
def _raw_years(directory: Path) -> list[int]:
    years = []
    for child in sorted(directory.iterdir()) if directory.is_dir() else []:
        if child.is_dir() and child.name.isdigit():
            years.append(int(child.name))
    return years


def clean_air_series(config: Config, station_id: str, parameter: str, year: int) -> dict[str, Any]:
    """Clean and write one (station, parameter, year) air file. Returns its manifest entry."""
    raw_dir = config.paths.raw / "xkdr" / station_id / parameter / str(year)
    files = sorted(raw_dir.glob("*.parquet"))
    if not files:
        raise FileNotFoundError(f"no raw files for {station_id}/{parameter}/{year}")
    raw = pd.concat([io.read_parquet(path) for path in files], ignore_index=True)
    cleaned, stats = _clean_frame(raw, config=config, year=year)
    destination = config.paths.interim / "air" / station_id / parameter / f"{year}.parquet"
    io.write_parquet(cleaned, destination, overwrite=True)
    entry = asdict(stats)
    entry.update(
        {
            "layer": "air",
            "path": destination.relative_to(config.paths.root).as_posix(),
            "source_files": [
                path.relative_to(config.paths.root).as_posix() for path in files
            ],
            "files": len(files),
            "rows_out": int(len(cleaned)),
            "sha256": _sha256(destination),
        }
    )
    return entry


def clean_weather_series(config: Config, series: str, year: int) -> dict[str, Any]:
    """Clean and write one weather year. Weather is model output, so no instrument flags."""
    source = config.paths.raw / "openmeteo" / series / f"{year}.parquet"
    if not source.is_file():
        raise FileNotFoundError(f"no raw weather file for {series}/{year}")
    frame = io.read_parquet(source)
    if not isinstance(frame["time"].dtype, pd.DatetimeTZDtype):
        raise ValueError("raw weather timestamps must already be aware UTC")
    variables = [name for name in frame.columns if name != "time"]
    stamps = frame["time"].dt.tz_convert("UTC").dt.as_unit("us")
    if stamps.duplicated().any():
        raise ValueError(f"{series}/{year} has duplicate timestamps")

    grid = utc_year_grid(year)
    work = frame.set_axis(pd.DatetimeIndex(stamps)).drop(columns=["time"])
    present = pd.Series(True, index=work.index)
    aligned = work.reindex(grid)
    present = present.reindex(grid, fill_value=False).astype(bool)

    cleaned = pd.DataFrame({"series": pd.Series([series] * len(grid), dtype="str")})
    cleaned["timestamp_utc"] = pd.DatetimeIndex(grid)
    for name in variables:
        cleaned[name] = aligned[name].to_numpy(dtype="float32")
    cleaned["is_missing"] = ~present.to_numpy()
    cleaned = cleaned.loc[:, list(WEATHER_COLUMNS) + variables]

    destination = config.paths.interim / "weather" / series / f"{year}.parquet"
    io.write_parquet(cleaned, destination, overwrite=True)
    return {
        "layer": "weather",
        "series": series,
        "year": year,
        "path": destination.relative_to(config.paths.root).as_posix(),
        "source_files": [source.relative_to(config.paths.root).as_posix()],
        "rows_in": int(len(frame)),
        "rows_out": int(len(cleaned)),
        "grid_hours": int(len(grid)),
        "observed_hours": int(present.sum()),
        "missing_hours": int((~present).sum()),
        "variables": variables,
        "sha256": _sha256(destination),
    }


def run(config: Config | None = None, *, quiet: bool = False) -> Path:
    """Clean every collected series into ``data/interim`` and write its manifest.

    Idempotent by construction: no timestamps are stored in the manifest, the
    column order and dtypes are fixed, and the parquet writer is deterministic, so
    a second run produces byte-identical files (the test pins this).
    """
    config = config or load_config()
    root = config.paths.raw
    entries: list[dict[str, Any]] = []

    for station_id in config.station_ids:
        station_dir = root / "xkdr" / station_id
        if not station_dir.is_dir():
            continue
        for parameter_dir in sorted(path for path in station_dir.iterdir() if path.is_dir()):
            for year in _raw_years(parameter_dir):
                entry = clean_air_series(config, station_id, parameter_dir.name, year)
                entries.append(entry)
                if not quiet:
                    logger.info(
                        "air %s/%s/%s: %d rows in, %d grid hours, %d missing, "
                        "%d sentinel, %d stuck",
                        station_id,
                        parameter_dir.name,
                        year,
                        entry["rows_in"],
                        entry["grid_hours"],
                        entry["missing_hours"],
                        entry["sentinel_rows"],
                        entry["stuck_rows"],
                    )

    weather_dir = root / "openmeteo"
    if weather_dir.is_dir():
        for series_dir in sorted(path for path in weather_dir.iterdir() if path.is_dir()):
            for source in sorted(series_dir.glob("*.parquet")):
                if not source.stem.isdigit():
                    continue
                entry = clean_weather_series(config, series_dir.name, int(source.stem))
                entries.append(entry)
                if not quiet:
                    logger.info(
                        "weather %s/%s: %d rows, %d grid hours",
                        series_dir.name,
                        source.stem,
                        entry["rows_in"],
                        entry["grid_hours"],
                    )

    manifest = {
        "note": (
            "Interim layer built by `python -m airquality clean`. Raw data is not "
            "modified; every flag is a claim on a row, and no value was imputed."
        ),
        "files": sorted(entries, key=lambda item: (item["layer"], item["path"])),
        "totals": {
            "files": len(entries),
            "air_rows": sum(e["rows_out"] for e in entries if e["layer"] == "air"),
            "weather_rows": sum(e["rows_out"] for e in entries if e["layer"] == "weather"),
            "sentinel_rows": sum(e.get("sentinel_rows", 0) for e in entries),
            "stuck_rows": sum(e.get("stuck_rows", 0) for e in entries),
            "negative_values": sum(e.get("negative_values", 0) for e in entries),
            "out_of_range_above": sum(e.get("out_of_range_above", 0) for e in entries),
            "duplicate_rows_removed": sum(
                e.get("duplicate_rows_removed", 0) for e in entries
            ),
        },
    }
    destination = config.paths.interim / MANIFEST_NAME
    destination.parent.mkdir(parents=True, exist_ok=True)
    with open(destination, "w", encoding="utf-8") as handle:
        json.dump(manifest, handle, indent=1, sort_keys=True)
        handle.write("\n")
    return destination


def read_manifest(config: Config | None = None) -> dict[str, Any]:
    """Read the interim manifest, raising if the cleaning step has not run."""
    config = config or load_config()
    path = config.paths.interim / MANIFEST_NAME
    if not path.is_file():
        raise FileNotFoundError(
            f"{path} does not exist: run `python -m airquality clean` first"
        )
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def read_interim_series(
    config: Config, station_id: str, parameter: str, *, columns: list[str] | None = None
) -> pd.DataFrame:
    """Read every cleaned year of one series into a single frame."""
    directory = config.paths.interim / "air" / station_id / parameter
    files = sorted(directory.glob("*.parquet"))
    if not files:
        raise FileNotFoundError(
            f"no interim files for {station_id}/{parameter}: run `airquality clean`"
        )
    return pd.concat(
        [io.read_parquet(path, columns=columns) for path in files], ignore_index=True
    )


def read_interim_weather(
    config: Config, series: str, *, columns: list[str] | None = None
) -> pd.DataFrame:
    """Read every cleaned year of one weather series into a single frame."""
    directory = config.paths.interim / "weather" / series
    files = sorted(directory.glob("*.parquet"))
    if not files:
        raise FileNotFoundError(
            f"no interim files for weather/{series}: run `airquality clean`"
        )
    return pd.concat(
        [io.read_parquet(path, columns=columns) for path in files], ignore_index=True
    )
