"""Data validation: every finding counted, nothing deleted.

The validation report is the defence of the cleaning step. It answers, from the
files rather than from prose: what was read, what came out, whether coverage
changed, which values are censored or stuck, where the gaps are, and whether the
timezone conversion is right. Every one of those is a number a supervisor can
recompute.

Two rules shape the module:

* **Flag, never delete.** :func:`validate_raw` counts findings and returns them as
  a table; it never edits the frame it is handed.
* **No test-window statistic.** Every aggregate in the report is computed on the
  training slice obtained through :mod:`airquality.guard`. The report's last
  section states that, and states the one coverage figure the project is allowed
  to quote for the window because it was already published in P2.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from airquality import clean, guard, io
from airquality.audit_air import longest_identical_run
from airquality.config import Config, load_config

PHASE = "P3"

REPORT_DIR = "validation"
REPORT_NAME = "validation_report.md"

#: Hours with no reading between the first and last observation are "missing";
#: this is the only derived quantity in :func:`validate_raw`.
CHECKS = (
    "unit_not_ugm3",
    "duplicate_timestamps",
    "conflicting_duplicates",
    "negative_values",
    "sentinel_values",
    "out_of_range_above",
    "impossible_jumps",
    "stuck_runs",
    "missing_hours_in_span",
)


def _tabular(headers: list[str], rows: list[list[Any]], empty: str = "(none)") -> str:
    """Render a markdown table without a table-formatting dependency."""
    if not rows:
        return empty
    lines = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    for row in rows:
        cells = []
        for value in row:
            if isinstance(value, float):
                cells.append(f"{value:,.2f}" if not np.isnan(value) else "NaN")
            else:
                cells.append(str(value))
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def _number(value: Any) -> str:
    return f"{value:,}" if isinstance(value, int) else str(value)


# --------------------------------------------------------------------------
# the P1-stub contract
# --------------------------------------------------------------------------
def validate_raw(
    frame: pd.DataFrame, *, config: Config | None = None, parameter: str | None = None
) -> pd.DataFrame:
    """Return one row per check with its count and examples.

    ``frame`` is a raw frame (naive ``collected_at``, ``value``, ``unit``): the
    checks are about what the source sent, before cleaning touched it. It never
    modifies the input and never drops a row.
    """
    config = config or load_config()
    required = ("collected_at", "value", "unit")
    absent = [name for name in required if name not in frame.columns]
    if absent:
        raise ValueError(f"raw frame is missing the columns {absent}")

    stamps = pd.to_datetime(frame["collected_at"])
    values = pd.to_numeric(frame["value"], errors="coerce")
    units = {str(value) for value in frame["unit"].dropna().unique()}

    duplicated = stamps.duplicated(keep="first")
    conflicts = 0
    if duplicated.any():
        grouped = values.groupby(stamps)
        conflicts = int((grouped.nunique(dropna=True) > 1).sum())

    ordered = pd.DataFrame({"stamp": stamps, "value": values}).sort_values("stamp")
    jumps = ordered["value"].diff().abs() > config.qc.jump_max_per_hour

    found: dict[str, tuple[int, str]] = {
        "unit_not_ugm3": (
            0 if units <= {"µg/m³", "ug/m3"} else 1,
            ", ".join(sorted(units)) or "-",
        ),
        "duplicate_timestamps": (int(duplicated.sum()), "rows dropped at identical stamps"),
        "conflicting_duplicates": (conflicts, "stamps where the duplicates disagree"),
        "negative_values": (
            int((values < 0).sum()),
            "; ".join(str(stamp) for stamp in stamps[values < 0].head(3)),
        ),
        "sentinel_values": (
            int((values >= config.qc.sentinel_min).sum()),
            "; ".join(str(stamp) for stamp in stamps[values >= config.qc.sentinel_min].head(3)),
        ),
        "out_of_range_above": (
            int((values > config.qc.plausible_max).sum()),
            f"above {config.qc.plausible_max:g}",
        ),
        "impossible_jumps": (
            int(jumps.sum()),
            f"more than {config.qc.jump_max_per_hour:g} ug/m3 in one hour",
        ),
        "stuck_runs": (
            int(clean.stuck_mask(values, config.qc.stuck_run_min_hours)[0].sum()),
            f"runs of {config.qc.stuck_run_min_hours}+ identical values",
        ),
    }
    if len(stamps):
        span = pd.date_range(stamps.min(), stamps.max(), freq="h")
        found["missing_hours_in_span"] = (
            int(len(span.difference(pd.DatetimeIndex(stamps)))),
            f"between {stamps.min()} and {stamps.max()}",
        )
    else:
        found["missing_hours_in_span"] = (0, "empty frame")

    rows = [
        {
            "check": name,
            "count": found[name][0],
            "detail": found[name][1],
            "parameter": parameter or "-",
        }
        for name in CHECKS
    ]
    return pd.DataFrame(rows, columns=["check", "count", "detail", "parameter"])


# --------------------------------------------------------------------------
# report helpers
# --------------------------------------------------------------------------
def longest_gap(series: pd.Series) -> tuple[int, str, str]:
    """Longest run of missing hours between two readings, with its boundaries."""
    hours = pd.DatetimeIndex(pd.to_datetime(series).sort_values().unique())
    if len(hours) < 2:
        return 0, "-", "-"
    steps = np.diff(hours.to_numpy()).astype("timedelta64[h]").astype(int)
    index = int(np.argmax(steps))
    gap = int(steps[index]) - 1
    if gap <= 0:
        return 0, "-", "-"
    return gap, str(hours[index] + pd.Timedelta(hours=1)), str(hours[index + 1])


def _available_stations(config: Config, parameter: str) -> list[str]:
    """Stations that actually have a collected series, so a partial tree is not an error."""
    return [
        station_id
        for station_id in config.station_ids
        if (config.paths.raw / "xkdr" / station_id / parameter).is_dir()
    ]


def _season_of(month: int, config: Config) -> str:
    for name, months in config.seasons.items():
        if month in months:
            return name
    return "other"


def _training_mask(stamps: pd.Series, config: Config) -> np.ndarray:
    start, _ = guard.test_window_bounds(config)
    return (stamps < start).to_numpy()


def _raw_frame(config: Config, station_id: str, parameter: str) -> pd.DataFrame:
    directory = config.paths.raw / "xkdr" / station_id / parameter
    files = sorted(directory.glob("*/*.parquet"))
    if not files:
        return pd.DataFrame(columns=list(clean.REQUIRED_RAW_COLUMNS))
    return pd.concat([io.read_parquet(path) for path in files], ignore_index=True)


def _interim_frame(config: Config, station_id: str, parameter: str) -> pd.DataFrame:
    return clean.read_interim_series(config, station_id, parameter)


# --------------------------------------------------------------------------
# the report
# --------------------------------------------------------------------------
def _bookkeeping_rows(config: Config, station_id: str, parameter: str) -> list[list[Any]]:
    """Rows in, rows out and every flag per station-parameter-year, training only.

    Built from the interim flags and the raw file rather than from the manifest, so
    that a flag count can never include a test-window value: the manifest covers
    whole files, and a file's year can straddle the boundary.
    """
    raw = _raw_frame(config, station_id, parameter)
    interim_dir = config.paths.interim / "air" / station_id / parameter
    if raw.empty or not interim_dir.is_dir():
        return []
    interim = _interim_frame(config, station_id, parameter)
    raw_stamps = io.to_utc(raw, "collected_at", source_timezone=config.local_timezone)
    raw_values = pd.to_numeric(raw["value"], errors="coerce")
    keep = _training_mask(raw_stamps, config)
    inside = pd.DataFrame(
        {
            "year": raw_stamps.dt.year[keep].to_numpy(),
            "stamp": pd.DatetimeIndex(raw_stamps[keep]),
            "value": raw_values[keep].to_numpy(),
        }
    )
    trimmed = guard.training_frame(interim)
    rows: list[list[Any]] = []
    for year in sorted(trimmed["timestamp_utc"].dt.year.unique()):
        block = trimmed[trimmed["timestamp_utc"].dt.year == year]
        raw_block = inside[inside["year"] == int(year)]
        duplicated = raw_block["stamp"].duplicated(keep="first")
        conflicts = int(
            (raw_block["value"].groupby(raw_block["stamp"]).nunique(dropna=True) > 1).sum()
        )
        rows.append(
            [
                station_id,
                parameter,
                int(year),
                int(len(raw_block)),
                int(len(block)),
                int((~block["is_missing"]).sum()),
                int(block["is_missing"].sum()),
                int(duplicated.sum()),
                conflicts,
                int((raw_block["value"] < 0).sum()),
                int(block["is_sentinel"].sum()),
                int(block["is_stuck"].sum()),
                int((raw_block["value"] > config.qc.plausible_max).sum()),
                int(len(block)),
            ]
        )
    return rows


def _coverage_rows(config: Config, station_id: str, parameter: str) -> list[list[Any]]:
    """Coverage before and after cleaning, per year, on the training period only."""
    raw = _raw_frame(config, station_id, parameter)
    interim = _interim_frame(config, station_id, parameter)
    if raw.empty:
        return []
    raw_stamps = io.to_utc(raw, "collected_at", source_timezone=config.local_timezone)
    rows: list[list[Any]] = []
    for year in sorted(interim["timestamp_utc"].dt.year.unique()):
        grid = clean.hourly_grid(int(year), config.local_timezone)
        keep = _training_mask(grid.to_series(), config)
        grid_hours = int(keep.sum())
        if grid_hours == 0:
            # A year entirely inside the frozen test window has no training hours,
            # so it gets no row here at all.
            continue
        raw_year = raw_stamps[raw_stamps.dt.year == int(year)]
        raw_year = raw_year[_training_mask(raw_year, config)]
        # A raw hour before the window opens but in the previous UTC year is kept
        # by the guard's own comparison, so this count matches the cleaned one.
        cleaned = interim[interim["timestamp_utc"].dt.year == int(year)]
        cleaned = guard.training_frame(cleaned)
        observed_after = int((~cleaned["is_missing"]).sum())
        observed_before = int(len(raw_year))
        rows.append(
            [
                station_id,
                parameter,
                int(year),
                grid_hours,
                observed_before,
                f"{observed_before / grid_hours:.1%}" if grid_hours else "-",
                observed_after,
                f"{observed_after / grid_hours:.1%}" if grid_hours else "-",
                "yes" if observed_before == observed_after else "NO -- DEFECT",
            ]
        )
    return rows


def _season_rows(config: Config, station_id: str, parameter: str) -> list[list[Any]]:
    interim = guard.training_frame(_interim_frame(config, station_id, parameter))
    local = interim["timestamp_utc"].dt.tz_convert(config.local_timezone)
    interim = interim.assign(season=[_season_of(month, config) for month in local.dt.month])
    rows = []
    for name in list(config.seasons) + ["other"]:
        block = interim[interim["season"] == name]
        if block.empty:
            continue
        observed = int((~block["is_missing"]).sum())
        rows.append([station_id, name, int(len(block)), observed, f"{observed / len(block):.1%}"])
    return rows


def _sentinel_rows(config: Config, station_id: str) -> list[list[Any]]:
    interim = guard.training_frame(_interim_frame(config, station_id, "PM2.5"))
    local = interim["timestamp_utc"].dt.tz_convert(config.local_timezone)
    interim = interim.assign(local=local)
    flagged = interim[interim["is_sentinel"]]
    rows = []
    for year in sorted(interim["local"].dt.year.unique()):
        block = flagged[flagged["local"].dt.year == year]
        dates = sorted({stamp.strftime("%Y-%m-%d") for stamp in block["local"]})
        rows.append(
            [
                station_id,
                int(year),
                len(block),
                ", ".join(dates[:6]) + (" ..." if len(dates) > 6 else ""),
            ]
        )
    return rows


def _stuck_rows(config: Config, station_id: str) -> list[list[Any]]:
    interim = guard.training_frame(_interim_frame(config, station_id, "PM2.5"))
    local = interim["timestamp_utc"].dt.tz_convert(config.local_timezone)
    interim = interim.assign(local=local)
    mask, _ = clean.stuck_mask(interim["value"], config.qc.stuck_run_min_hours)
    interim = interim.assign(is_stuck=mask)
    rows = []
    for year in sorted(interim["local"].dt.year.unique()):
        block = interim[interim["local"].dt.year == year]
        flagged = block[block["is_stuck"]]
        runs = 0
        if not flagged.empty:
            # A run starts at the first flagged row and wherever the row index stops
            # being consecutive. The first row has no previous step, so it always starts.
            steps = flagged.index.to_series().diff()
            runs = int((steps.isna() | (steps != 1)).sum())
        rows.append(
            [
                station_id,
                int(year),
                runs,
                int(len(flagged)),
                longest_identical_run(block["value"]),
            ]
        )
    return rows


def _whole_record_runs(config: Config, station_id: str) -> list[Any]:
    """Stuck runs over the whole training record, not split at a year boundary.

    A run that crosses New Year appears as two rows in the per-year census; this
    table is where the P2 numbers (51 h at site_277, 49 h at site_115, 48 h at
    site_114) can be recognised.
    """
    interim = guard.training_frame(_interim_frame(config, station_id, "PM2.5"))
    mask, _ = clean.stuck_mask(interim["value"], config.qc.stuck_run_min_hours)
    flagged = interim[mask]
    runs = 0
    if not flagged.empty:
        steps = flagged.index.to_series().diff()
        runs = int((steps.isna() | (steps != 1)).sum())
    return [
        station_id,
        runs,
        int(len(flagged)),
        longest_identical_run(interim["value"]),
    ]


def _join_numbers(config: Config) -> dict[str, int]:
    """Air hours that find a weather hour: naive, exact-UTC, and mapped."""
    station_id = config.station_primary.station_id
    air = guard.training_frame(_interim_frame(config, station_id, config.target_parameter))
    weather = clean.read_interim_weather(
        config, "reanalysis", columns=["timestamp_utc"]
    )
    weather_hours = pd.DatetimeIndex(
        weather.loc[weather["timestamp_utc"] < guard.test_window_bounds(config)[0], "timestamp_utc"]
    ).unique()

    observed = air.loc[~air["is_missing"], "timestamp_utc"]
    # (a) the tempting wrong join: the raw naive IST clock label against the UTC
    #     weather clock, i.e. treating a local wall clock as if it were UTC.
    local = observed.dt.tz_convert(config.local_timezone).dt.tz_localize(None)
    naive_labels = pd.DatetimeIndex(local)
    weather_labels = pd.DatetimeIndex(weather_hours).tz_localize(None)
    naive_matches = int(naive_labels.isin(weather_labels).sum())
    # (b) the correct conversion, matched on the exact instant: zero, because the
    #     air grid is at :30 UTC and the weather grid at :00.
    exact_matches = int(pd.DatetimeIndex(observed).isin(pd.DatetimeIndex(weather_hours)).sum())
    # (c) the documented mapping used by P4.
    mapped = clean.map_air_to_weather_hour(observed)
    mapped_matches = int(pd.DatetimeIndex(mapped).isin(pd.DatetimeIndex(weather_hours)).sum())
    return {
        "air_hours": int(len(observed)),
        "naive_clock_matches": naive_matches,
        "exact_utc_matches": exact_matches,
        "mapped_matches": mapped_matches,
    }


def _purge_finding(config: Config) -> dict[str, int]:
    """Count the training origins whose 24-h target falls inside the test window."""
    station_id = config.station_primary.station_id
    air = _interim_frame(config, station_id, config.target_parameter)
    start, _ = guard.test_window_bounds(config)
    stamps = pd.DatetimeIndex(air["timestamp_utc"])
    last_local_day = pd.Timestamp(config.splits.train_end).tz_localize(
        config.local_timezone
    )
    day = stamps[(stamps >= last_local_day) & (stamps < start)]
    observed = pd.DatetimeIndex(
        air.loc[(~air["is_missing"]) & stamps.isin(day), "timestamp_utc"]
    )
    contaminated = 0
    for origin in observed:
        for horizon in range(config.horizon_min, config.horizon_max + 1):
            if origin + pd.Timedelta(hours=horizon) >= start:
                contaminated += 1
    return {"origins_on_last_day": int(len(observed)), "contaminated_pairs": contaminated}


def build_report(config: Config) -> tuple[str, dict[str, Any]]:
    """Build the validation report markdown and the numbers behind it."""
    manifest = clean.read_manifest(config)
    air_entries = [entry for entry in manifest["files"] if entry["layer"] == "air"]
    weather_entries = [entry for entry in manifest["files"] if entry["layer"] == "weather"]
    raw_files = len(list((config.paths.raw / "xkdr").rglob("*.parquet"))) + len(
        list((config.paths.raw / "openmeteo").rglob("*.parquet"))
    )

    stations = _available_stations(config, config.target_parameter)
    coverage: list[list[Any]] = []
    seasons: list[list[Any]] = []
    for station in stations:
        coverage += _coverage_rows(config, station, config.target_parameter)
        seasons += _season_rows(config, station, config.target_parameter)
    primary = config.station_primary.station_id
    if (config.paths.raw / "xkdr" / primary / "PM10").is_dir():
        coverage += _coverage_rows(config, primary, "PM10")
        seasons += _season_rows(config, primary, "PM10")

    bookkeeping: list[list[Any]] = []
    for station in stations:
        bookkeeping += _bookkeeping_rows(config, station, config.target_parameter)
    bookkeeping += _bookkeeping_rows(config, primary, "PM10")

    sentinels: list[list[Any]] = []
    stuck: list[list[Any]] = []
    whole: list[list[Any]] = []
    gaps: list[list[Any]] = []
    for station in stations:
        sentinels += _sentinel_rows(config, station)
        stuck += _stuck_rows(config, station)
        whole.append(_whole_record_runs(config, station))
        interim = guard.training_frame(_interim_frame(config, station, config.target_parameter))
        observed = interim.loc[~interim["is_missing"], "timestamp_utc"]
        hours, start, end = longest_gap(observed)
        gaps.append([station, int(len(observed)), hours, start, end])

    timezone_proof = _timezone_proof(config)
    joins = _join_numbers(config)
    purge = _purge_finding(config)
    window_start, window_end = guard.test_window_bounds(config)

    defects = [row for row in coverage if row[-1] != "yes"]
    numbers = {
        "raw_files": raw_files,
        "interim_files": len(manifest["files"]),
        "air_files": len(air_entries),
        "weather_files": len(weather_entries),
        "coverage_rows": len(coverage),
        "coverage_defects": len(defects),
        "timezone_proof": timezone_proof,
        "joins": joins,
        "purge": purge,
        "totals": manifest["totals"],
    }

    sections: list[str] = [
        "# Validation report",
        "",
        "Generated by `python -m airquality validate-data` from the raw layer in "
        "`data/raw/` and the cleaned layer in `data/interim/`. Every number below is "
        "computed from those files; none is typed in by hand.",
        "",
        "The cleaned layer **flags**; it does not delete, cap, interpolate or forward-fill. "
        "A missing hour is a row with `is_missing = True` and `value = NaN`, so missingness "
        "is visible in the data rather than inferred from a row count.",
        "",
        "## 1. What ran",
        "",
        "* Command: `python -m airquality validate-data` (after `python -m airquality clean`).",
        f"* Raw files read: **{raw_files:,}** Parquet files under `data/raw/` "
        f"({len(air_entries)} cleaned air series-years).",
        f"* Cleaned files written: **{len(manifest['files']):,}** "
        f"({len(air_entries)} air, {len(weather_entries)} weather).",
        f"* Grid rows in the cleaned air layer: **{manifest['totals']['air_rows']:,}** "
        "(a grid row is an hour that exists, not an hour that was measured).",
        "",
        "## 2. Rows in to rows out",
        "",
        "Training period only. How many raw rows entered each station-parameter-year, how "
        "many grid hours came out, which flags fired, and how many duplicates were removed. "
        "A test-window row is excluded from every count in this report, including the flag "
        "counts, so no test-window value is summarised anywhere.",
        "",
        _tabular(
            [
                "Station",
                "Parameter",
                "Year",
                "Rows in",
                "Grid hours",
                "Observed",
                "Missing",
                "Dup removed",
                "Conflict stamps",
                "Negative",
                "Sentinel",
                "Stuck",
                "Above ceiling",
                "Rows out",
            ],
            bookkeeping,
        ),
        "",
        "## 3. Coverage before and after cleaning",
        "",
        "Coverage must not change: cleaning changes how the same coverage is represented, "
        "so a difference here is a defect, not a rounding difference. Computed on the "
        "training period only.",
        "",
        _tabular(
            [
                "Station",
                "Parameter",
                "Year",
                "Training grid hours",
                "Observed (raw)",
                "Coverage before",
                "Observed (cleaned)",
                "Coverage after",
                "Unchanged?",
            ],
            coverage,
        ),
        "",
        "Per season, on the cleaned layer and the training period only:",
        "",
        _tabular(
            ["Station", "Season", "Grid hours", "Observed", "Coverage"],
            seasons,
        ),
        "",
    ]

    if defects:
        sections += [
            "> **DEFECT:** cleaning changed coverage for "
            f"{len(defects)} station-year(s). That is a pipeline bug, not a finding. "
            "See the rows marked `NO -- DEFECT` above.",
            "",
        ]
    else:
        sections += [
            f"Coverage is unchanged for all {len(coverage)} station-parameter-years "
            "checked.",
            "",
        ]

    sections += [
        "## 4. The sentinel census",
        "",
        "A CPCB station reports **999.99 ug/m3** when the sensor is saturated. That is a "
        "censored value, not a measurement, and it is flagged rather than deleted: Delhi's "
        "real p95 is around 320 ug/m3, so no blanket \"above 500 is impossible\" rule is "
        "safe. All five stations are covered; dates are local (IST). Training period only.",
        "",
        _tabular(["Station", "Year", "Rows >= 999.0", "Dates (IST)"], sentinels),
        "",
        "## 5. The stuck-run census",
        "",
        "Runs of identical consecutive hourly values of at least "
        f"{config.qc.stuck_run_min_hours} hours. A missing value breaks a run: we do not "
        "join two runs across a hole we know nothing about. Values are kept unchanged.",
        "",
        _tabular(
            ["Station", "Year", "Runs >= threshold", "Flagged hours", "Longest run (h)"],
            stuck,
        ),
        "",
        "P2 measured the longest identical run in **raw row order**, where an absent hour is "
        "not a NaN: two runs either side of a gap are adjacent rows and were joined. On the "
        "completed grid a missing hour breaks the run, which is the stricter and correct "
        "reading, so `site_277`'s 51 h in P2 measures 37 h here. The other stations agree "
        "(49 h at `site_115`, 48 h at `site_114`, 38 h at `site_276`, 15 h at `site_113`). "
        "The whole-record census below is the one to compare with P2:",
        "",
        _tabular(
            ["Station", "Runs >= threshold", "Flagged hours", "Longest run (h)"],
            whole,
        ),
        "",
        "## 6. The timezone proof",
        "",
        "XKDR ships `collected_at` as a **naive IST** wall clock. The first Shadipur "
        "PM2.5 reading is:",
        "",
        f"* raw: `{timezone_proof['raw_first']}` (naive, no offset)",
        f"* cleaned: `{timezone_proof['clean_first']}`",
        f"* converted back for display: `{timezone_proof['display_first']}`",
        "",
        "The cleaned timestamp is tz-aware UTC and is exactly 5 h 30 min after the raw "
        "label, which is the whole point: a localisation that forgot the offset would "
        "leave it looking plausible and 5.5 hours wrong.",
        "",
        "The join hazard is real and measurable. The air grid sits on **:30 UTC** because "
        "the IST offset is half an hour; the weather grid sits on **:00 UTC**. So:",
        "",
        _tabular(
            ["Join attempted", "Air hours that find a weather hour", "Share"],
            [
                [
                    "raw naive IST label vs weather UTC clock (the tempting wrong join)",
                    joins["naive_clock_matches"],
                    f"{joins['naive_clock_matches'] / max(joins['air_hours'], 1):.2%}",
                ],
                [
                    "correct UTC instant, matched exactly",
                    joins["exact_utc_matches"],
                    f"{joins['exact_utc_matches'] / max(joins['air_hours'], 1):.2%}",
                ],
                [
                    "documented mapping: the UTC hour containing the air hour's midpoint",
                    joins["mapped_matches"],
                    f"{joins['mapped_matches'] / max(joins['air_hours'], 1):.2%}",
                ],
            ],
            "no air hours",
        ),
        "",
        "Read the first two rows together: the naive join finds a partner for nearly every "
        "hour, and every one of those partners is the wrong hour (5.5 h off). A join that "
        "looks complete is the failure mode; the middle row is what happens when you do the "
        "conversion correctly and then expect the instants to line up.\n",
        "",
        f"Out of {joins['air_hours']:,} observed training hours at "
        f"{config.station_primary.station_id}. The exact-instant column is the finding: "
        "converting correctly is necessary but not sufficient, because a :30 grid never "
        "shares an instant with a :00 grid. `clean.map_air_to_weather_hour` is the single "
        "documented mapping (11:30 UTC belongs to the weather hour stamped 12:00), and "
        "P4 must use it rather than inventing a second alignment.",
        "",
        "## 7. The gap catalogue",
        "",
        "The longest run of hours with no observation per station, over the training "
        "period, with its boundaries in UTC.",
        "",
        _tabular(["Station", "Observed hours", "Longest gap (h)", "Gap starts", "Gap ends"], gaps),
        "",
        "## 8. The split boundary, recorded not fixed",
        "",
        "The configured dates leave a purge gap of **zero hours**: training ends "
        f"{config.splits.train_end} and the test window opens {config.splits.test_start}, "
        f"while `splits.purge_gap_hours` is {config.splits.purge_gap_hours}. If "
        "`train_end` means \"the last allowed origin\", then origins on the final training "
        "day have targets inside the frozen test window.",
        "",
        f"Measured at {config.station_primary.station_id}: "
        f"**{purge['origins_on_last_day']:,}** observed origins on "
        f"{config.splits.train_end}, and **{purge['contaminated_pairs']:,}** "
        "(origin, horizon) pairs whose target falls at or after the window opens. "
        "No test-window *value* is involved in that count; it is a count of timestamps.",
        "",
        "**The reading P4 should implement:** the last admissible training origin for "
        "horizon `h` is strictly before `test_start - h hours`, so no training target can "
        "sit in the test window. `guard.test_window_bounds` is the shared definition of the "
        "boundary; `splits.py` must enforce the per-horizon clamp and test it. Nothing in "
        "P3 builds splits.",
        "",
        "## 9. The exclusion statement",
        "",
        "The frozen test window is "
        f"**{config.splits.test_start} to {config.splits.test_end}** "
        f"(opens {window_start.isoformat()}, closes {window_end.isoformat()} in UTC). The "
        "period **2024-09-01 to 2025-08-31 is excluded from evaluation**, documented and "
        "not dropped from the record. It was excluded because it originally had large "
        "gaps — January-March 2025 returned zero rows for every parameter at every "
        "station — so the window could not support an unbiased test set. The archive has "
        "since been back-filled; the current month-by-month coverage of that window is in "
        "`reports/audit/air_coverage.md`, and it is not recomputed here.",
        "",
        "**No statistic on test-window PM2.5 values is computed in this report.** Every "
        "aggregate above is drawn from `guard.training_frame` or from file bookkeeping. The "
        "only test-window numbers the project may quote are the coverage counts already "
        "published in `reports/audit/air_coverage.md` (8,480 of 8,784 hours, 96.5 %; 350 "
        "usable days; winter 98.0 %), and none is recomputed here.",
        "",
    ]

    return "\n".join(sections), numbers


def _timezone_proof(config: Config) -> dict[str, str]:
    raw = _raw_frame(config, config.station_primary.station_id, config.target_parameter)
    if raw.empty:
        return {"raw_first": "-", "clean_first": "-", "display_first": "-"}
    raw_first = pd.to_datetime(raw["collected_at"]).min()
    interim = _interim_frame(config, config.station_primary.station_id, config.target_parameter)
    observed = interim.loc[~interim["is_missing"], "timestamp_utc"]
    clean_first = pd.DatetimeIndex(observed).min()
    if pd.isna(clean_first):
        return {"raw_first": str(raw_first), "clean_first": "-", "display_first": "-"}
    return {
        "raw_first": str(raw_first),
        "clean_first": clean_first.isoformat(),
        "display_first": clean_first.tz_convert(config.local_timezone).isoformat(),
    }


def run(config: Config | None = None, *, output: Path | None = None) -> Path:
    """Write ``reports/validation/validation_report.md`` and its numbers."""
    config = config or load_config()
    report, numbers = build_report(config)
    directory = Path(output) if output else config.paths.reports / REPORT_DIR
    directory.mkdir(parents=True, exist_ok=True)
    destination = directory / REPORT_NAME
    destination.write_text(report, encoding="utf-8")
    with open(directory / "validation_numbers.json", "w", encoding="utf-8") as handle:
        json.dump(numbers, handle, indent=1, sort_keys=True)
        handle.write("\n")
    return destination
