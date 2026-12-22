"""Coverage audit for the collected air-quality record.

This module is **project source, not scratch**: it is the reproducible evidence for
every coverage claim the project makes, and ``python -m airquality audit`` runs it.

The P0 probe audited 2024 only, which is why ``site_113``'s empty January-March
2025 came as a surprise. Everything here is therefore computed **per year of the
whole record**, not for a sample window.

Two measures exist because a row count hides different failures:

* **Coverage** (rows / expected hours) says how complete the file is.
* **Days with at least 18 valid hours** says whether the hourly record is usable
  as a daily mean, which is what the NAAQS exceedance metric needs.
* **Longest identical run** catches a stuck sensor: a station that reports one
  number for three days is broken, not stable — and it inflates coverage.
"""

from __future__ import annotations

import csv
import json
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd

from airquality import io
from airquality.config import Config, load_config

PHASE = "P2"

MIN_HOURS_PER_DAY = 18
WINTER_MONTHS = (12, 1, 2)


@dataclass(frozen=True)
class SeriesStats:
    """Everything the coverage report says about one (station, parameter, year)."""

    station_id: str
    parameter: str
    year: int
    rows: int
    hours_expected: int
    coverage: float
    days_with_18h: int
    winter_days_with_18h: int
    longest_gap_hours: int
    duplicate_timestamps: int
    non_monotonic: int
    units: tuple[str, ...]
    minimum: float | None
    maximum: float | None
    negative_values: int
    longest_identical_run: int
    first_timestamp: str | None
    last_timestamp: str | None
    files: int


# --------------------------------------------------------------------------
# measures (pure; the tests pin them against hand-computed answers)
# --------------------------------------------------------------------------
def longest_gap_hours(timestamps: pd.Series) -> int:
    """Largest number of consecutive missing hours between two readings.

    The series is sorted and de-duplicated first: a duplicated hour is not a gap,
    and an unsorted file should not produce a negative gap.
    """
    hours = pd.to_datetime(pd.Series(timestamps)).sort_values().drop_duplicates()
    if len(hours) < 2:
        return 0
    steps = hours.diff().dropna().dt.total_seconds() / 3600.0
    missing = (steps - 1).clip(lower=0)
    return int(missing.max())


def days_with_at_least_hours(timestamps: pd.Series, min_hours: int = MIN_HOURS_PER_DAY) -> int:
    """Number of calendar days carrying at least ``min_hours`` distinct hours.

    Distinct matters: a duplicated reading must not count twice towards the 18.
    """
    hours = pd.to_datetime(pd.Series(timestamps)).dt.floor("h").drop_duplicates()
    if hours.empty:
        return 0
    counts = hours.dt.date.value_counts()
    return int((counts >= min_hours).sum())


def winter_days_with_at_least_hours(
    timestamps: pd.Series, min_hours: int = MIN_HOURS_PER_DAY
) -> int:
    """Same measure restricted to December, January and February."""
    hours = pd.to_datetime(pd.Series(timestamps))
    if hours.empty:
        return 0
    mask = hours.dt.month.isin(WINTER_MONTHS)
    return days_with_at_least_hours(hours[mask], min_hours)


def longest_identical_run(values: pd.Series) -> int:
    """Longest run of consecutive equal values, in the order given.

    A run of hundreds of identical hourly readings is a stuck sensor, and no
    coverage percentage reveals it.

    A **missing value breaks a run**: two runs of the same value either side of a
    gap are not one run, because we do not know what the sensor reported while it
    was silent. Joining them across the hole would overstate the evidence.
    """
    longest = 0
    current = 0
    previous: Any = object()
    for value in values.tolist():
        if pd.isna(value):
            current = 0
            previous = object()
            continue
        current = current + 1 if current and value == previous else 1
        previous = value
        longest = max(longest, current)
    return longest


def non_monotonic_count(timestamps: pd.Series) -> int:
    """Rows where the timestamp goes backwards relative to the previous row."""
    hours = pd.to_datetime(pd.Series(timestamps))
    if len(hours) < 2:
        return 0
    return int((hours.diff().dropna().dt.total_seconds() < 0).sum())


def coverage_by_month(frame: pd.DataFrame, start: date, end: date,
                      column: str = "collected_at") -> list[dict[str, Any]]:
    """Rows versus expected hours for each calendar month of ``start..end``.

    A year-level percentage hides the failure that mattered in P2: a window can be
    97% covered overall and still have three completely empty months. This is the
    measure that shows the window's shape, so it is reported for the frozen test
    window by name.
    """
    stamps = pd.to_datetime(pd.Series(frame[column]))
    low = pd.Timestamp(start)
    high = pd.Timestamp(end) + pd.Timedelta(days=1)
    inside = stamps[(stamps >= low) & (stamps < high)]
    records: list[dict[str, Any]] = []
    for period in pd.period_range(start, end, freq="M"):
        mask = (inside.dt.year == period.year) & (inside.dt.month == period.month)
        rows = int(mask.sum())
        expected = int(period.days_in_month) * 24
        records.append(
            {
                "period": str(period),
                "month": int(period.month),
                "rows": rows,
                "hours_expected": expected,
                "coverage": round(rows / expected, 4) if expected else 0.0,
            }
        )
    return records


def expected_hours_in_year(year: int) -> int:
    """366 x 24 in a leap year, 365 x 24 otherwise."""
    last_day = date(year, 12, 31).toordinal() - date(year, 1, 1).toordinal() + 1
    return last_day * 24


def year_stats(frame: pd.DataFrame, year: int, *, station_id: str, parameter: str,
               files: int = 1) -> SeriesStats:
    """Compute :class:`SeriesStats` for one year of one series."""
    timestamps = pd.to_datetime(frame["collected_at"])
    values = pd.to_numeric(frame["value"], errors="coerce")
    hours_expected = expected_hours_in_year(year)
    return SeriesStats(
        station_id=station_id,
        parameter=parameter,
        year=year,
        rows=int(len(frame)),
        hours_expected=hours_expected,
        coverage=round(len(frame) / hours_expected, 4) if hours_expected else 0.0,
        days_with_18h=days_with_at_least_hours(timestamps),
        winter_days_with_18h=winter_days_with_at_least_hours(timestamps),
        longest_gap_hours=longest_gap_hours(timestamps),
        duplicate_timestamps=int(timestamps.duplicated().sum()),
        non_monotonic=non_monotonic_count(timestamps),
        units=tuple(sorted({str(unit) for unit in frame["unit"].dropna().unique()})),
        minimum=float(values.min()) if values.notna().any() else None,
        maximum=float(values.max()) if values.notna().any() else None,
        negative_values=int((values < 0).sum()),
        longest_identical_run=longest_identical_run(values),
        first_timestamp=timestamps.min().isoformat() if len(timestamps) else None,
        last_timestamp=timestamps.max().isoformat() if len(timestamps) else None,
        files=files,
    )


# --------------------------------------------------------------------------
# reading the raw layer
# --------------------------------------------------------------------------
def station_metadata(root: Path) -> dict[str, dict[str, Any]]:
    """The cached ``/v1/stations`` index, so names are never typed by hand."""
    path = Path(root) / "xkdr" / "stations.json"
    if not path.is_file():
        return {}
    with open(path, encoding="utf-8") as handle:
        payload = json.load(handle)
    return payload.get("stations", {})


def read_series(root: Path, station_id: str, parameter: str) -> tuple[pd.DataFrame, int]:
    """Read every monthly file of one series into a single frame."""
    directory = Path(root) / "xkdr" / station_id / parameter
    files = sorted(directory.rglob("*.parquet"))
    if not files:
        return pd.DataFrame(columns=["station_id", "parameter_name", "unit", "collected_at",
                                     "value"]), 0
    frames = [io.read_parquet(path) for path in files]
    return pd.concat(frames, ignore_index=True), len(files)


def collect_stats(root: Path, *, targets: Iterable[tuple[str, str]] | None = None
                  ) -> tuple[list[SeriesStats], dict[str, Any]]:
    """Per-year statistics for every collected series.

    Returns the statistics and a per-series summary used by the station table.
    """
    root = Path(root)
    directory = root / "xkdr"
    pairs: list[tuple[str, str]] = list(targets) if targets is not None else []
    if not pairs:
        for station_dir in sorted(path for path in directory.iterdir() if path.is_dir()):
            if station_dir.name in {"stations.json"}:
                continue
            for parameter_dir in sorted(path for path in station_dir.iterdir() if path.is_dir()):
                pairs.append((station_dir.name, parameter_dir.name))

    stats: list[SeriesStats] = []
    summary: dict[str, Any] = {}
    for station_id, parameter in pairs:
        frame, files = read_series(root, station_id, parameter)
        if frame.empty:
            continue
        frame["collected_at"] = pd.to_datetime(frame["collected_at"])
        years = sorted(frame["collected_at"].dt.year.unique())
        per_year = []
        for year in years:
            subset = frame[frame["collected_at"].dt.year == year]
            entry = year_stats(
                subset, int(year), station_id=station_id, parameter=parameter,
                files=len(list((directory / station_id / parameter / str(year)).glob("*.parquet"))),
            )
            per_year.append(entry)
            stats.append(entry)
        values = pd.to_numeric(frame["value"], errors="coerce")
        summary[f"{station_id}|{parameter}"] = {
            "station_id": station_id,
            "parameter": parameter,
            "files": files,
            "rows": int(len(frame)),
            "first": frame["collected_at"].min(),
            "last": frame["collected_at"].max(),
            "median": float(values.median()),
            "p95": float(values.quantile(0.95)),
            "years": per_year,
        }
    return stats, summary


# --------------------------------------------------------------------------
# report
# --------------------------------------------------------------------------
def _fmt(value: Any) -> str:
    if value is None:
        return "-"
    if isinstance(value, float):
        return f"{value:,.2f}"
    return str(value)


def coverage_markdown(stats: list[SeriesStats], summary: dict[str, Any],
                      metadata: dict[str, dict[str, Any]]) -> str:
    lines = [
        "# Air-quality coverage audit",
        "",
        "Generated by `python -m airquality audit` from the raw layer "
        "(`data/raw/xkdr/`). Every number below is computed from the files that were "
        "actually downloaded; no value is copied from a probe.",
        "",
        f"Measures: coverage = rows / (hours in the year); *days 18h* = calendar days with at "
        f"least {MIN_HOURS_PER_DAY} distinct hours; *winter 18h* = the same for Dec/Jan/Feb; "
        "*gap* = largest number of consecutive missing hours; *run* = longest run of identical "
        "consecutive values (a stuck sensor); *non-mono* = rows that step backwards in time.",
        "",
        "The raw timestamps are **naive IST**, exactly as the API sent them, so all "
        "day boundaries here are IST day boundaries. P3 converts to UTC.",
        "",
    ]

    for series in summary.values():
        station_id = series["station_id"]
        parameter = series["parameter"]
        meta = metadata.get(station_id, {})
        name = meta.get("station_name") or "(not in the station metadata cache)"
        city = meta.get("city_name") or "-"
        lines += [
            f"## {station_id} — {name} ({city}) — {parameter}",
            "",
            f"Record: `{series['first']}` → `{series['last']}` (naive IST), "
            f"{series['rows']:,} rows in {series['files']} monthly files; "
            f"median {_fmt(series['median'])} µg/m³, p95 {_fmt(series['p95'])} µg/m³.",
            "",
            "| Year | Rows | Hours expected | Coverage | Days 18h | Winter 18h | Gap (h) | "
            "Duplicates | Non-mono | Min | Max | Negative | Longest run | Units |",
            "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
        ]
        for entry in series["years"]:
            lines.append(
                f"| {entry.year} | {entry.rows:,} | {entry.hours_expected:,} | "
                f"{entry.coverage:.1%} | {entry.days_with_18h} | {entry.winter_days_with_18h} | "
                f"{entry.longest_gap_hours} | {entry.duplicate_timestamps} | "
                f"{entry.non_monotonic} | {_fmt(entry.minimum)} | {_fmt(entry.maximum)} | "
                f"{entry.negative_values} | {entry.longest_identical_run} | "
                f"{', '.join(entry.units) or '-'} |"
            )
        total_rows = sum(entry.rows for entry in series["years"])
        total_expected = sum(entry.hours_expected for entry in series["years"])
        lines += [
            "",
            f"**Whole record:** {total_rows:,} rows of {total_expected:,} expected hours "
            f"({total_rows / total_expected:.1%}).",
            "",
        ]

    lines += [
        "## Station comparison (regenerated from `/v1/stations`)",
        "",
        "Names, cities and sources are read from the station metadata the API returned, "
        "never typed. The P0 probe table mislabelled six of its ten rows; this table exists "
        "so that cannot recur.",
        "",
        "| Station | ID | City | Source | Metadata span | Collected span | Rows | Median | p95 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for series in summary.values():
        if series["parameter"] != "PM2.5":
            continue
        meta = metadata.get(series["station_id"], {})
        lines.append(
            f"| {meta.get('station_name') or '-'} | {series['station_id']} | "
            f"{meta.get('city_name') or '-'} | {meta.get('source') or '-'} | "
            f"{str(meta.get('first_seen') or '-')[:10]} → "
            f"{str(meta.get('last_seen') or '-')[:10]} | "
            f"{series['first']} → {series['last']} | {series['rows']:,} | "
            f"{_fmt(series['median'])} | {_fmt(series['p95'])} |"
        )

    lines += [
        "",
        "PM10 is collected for the primary station only: P3's EDA needs one second pollutant "
        "to relate PM2.5 to, and one station answers that without multiplying requests.",
        "",
    ]
    return "\n".join(lines)


def window_markdown(config: Config, root: Path, *, start: date, end: date,
                    label: str, note: str = "") -> str:
    """A named window's coverage, month by month, for the primary station.

    This exists because a year-level table cannot answer the question the frozen
    test window raises: *which months inside it are empty?* P2 originally found that
    the most recent twelve months of the record carried no January-March 2025 at all;
    the archive has since been back-filled, so the report states the current rows.
    """
    station_id = config.station_primary.station_id
    parameter = config.target_parameter
    frame, _ = read_series(root, station_id, parameter)
    lines = [
        f"## {label}: `{start}` → `{end}` ({station_id}, {parameter})",
        "",
    ]
    if note:
        lines += [note, ""]
    if frame.empty:
        lines += ["No rows collected for this series.", ""]
        return "\n".join(lines)

    stamps = pd.to_datetime(frame["collected_at"])
    low = pd.Timestamp(start)
    high = pd.Timestamp(end) + pd.Timedelta(days=1)
    inside = stamps[(stamps >= low) & (stamps < high)]
    months = coverage_by_month(frame, start, end)
    rows = sum(entry["rows"] for entry in months)
    expected = sum(entry["hours_expected"] for entry in months)
    winter = [entry for entry in months if entry["month"] in WINTER_MONTHS]
    winter_rows = sum(entry["rows"] for entry in winter)
    winter_expected = sum(entry["hours_expected"] for entry in winter)

    lines += [
        "| Month | Rows | Hours expected | Coverage |",
        "|---|---|---|---|",
    ]
    for entry in months:
        lines.append(
            f"| {entry['period']} | {entry['rows']:,} | {entry['hours_expected']:,} | "
            f"{entry['coverage']:.1%} |"
        )
    lines += [
        "",
        f"**Window total:** {rows:,} of {expected:,} hours ({rows / expected:.1%}); "
        f"**{days_with_at_least_hours(inside)} days** carry at least "
        f"{MIN_HOURS_PER_DAY} valid hours.",
        "",
        f"**Winter months (Dec/Jan/Feb) in this window:** {winter_rows:,} of "
        f"{winter_expected:,} hours ({winter_rows / winter_expected:.1%}).",
        "",
    ]
    return "\n".join(lines)


def write_csv(stats: list[SeriesStats], path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = list(SeriesStats.__dataclass_fields__)
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for entry in stats:
            row = {name: getattr(entry, name) for name in fieldnames}
            row["units"] = "|".join(entry.units)
            writer.writerow(row)
    return path


def run(config: Config | None = None, *, output: Path | None = None) -> Path:
    """Build ``reports/audit/air_coverage.md`` and its CSV companion."""
    config = config or load_config()
    root = config.paths.raw
    stats, summary = collect_stats(root)
    metadata = station_metadata(root)
    report_dir = Path(output) if output else config.paths.reports / "audit"
    report_dir.mkdir(parents=True, exist_ok=True)
    markdown = coverage_markdown(stats, summary, metadata)
    series, _ = read_series(
        root, config.station_primary.station_id, config.target_parameter
    )
    excluded = coverage_by_month(series, date(2024, 9, 1), date(2025, 8, 31))
    excluded_rows = sum(entry["rows"] for entry in excluded)
    excluded_expected = sum(entry["hours_expected"] for entry in excluded)
    excluded_coverage = excluded_rows / excluded_expected if excluded_expected else 0.0
    markdown += "\n" + window_markdown(
        config,
        root,
        start=config.splits.test_start,
        end=config.splits.test_end,
        label="The frozen test window",
        note=(
            "This is the window the final model is evaluated on exactly once. It moved "
            "back one year on 2026-11-23 (owner's Gate 1 decision): the previous window, "
            "2024-09-01 → 2025-08-31, is **excluded from evaluation**. It was excluded "
            "because it originally had large gaps — January, February and March 2025 "
            "returned zero rows for every parameter at every station — so evaluating on "
            "the observed hours would understate the error. The archive has since been "
            "back-filled: that window now holds "
            f"{excluded_rows:,} of {excluded_expected:,} hours ({excluded_coverage:.1%}). "
            "It stays excluded: this project has not refitted the model or re-run its "
            "final evaluation, and choosing a test window after a refit needs a new "
            "pre-registration. This is a property of the public CPCB archive as "
            "re-published by XKDR, not of this pipeline."
        ),
    )
    target = report_dir / "air_coverage.md"
    target.write_text(markdown, encoding="utf-8")
    write_csv(stats, report_dir / "air_coverage.csv")
    return target
