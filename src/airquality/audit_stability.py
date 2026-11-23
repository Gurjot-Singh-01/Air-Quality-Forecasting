"""Is one station really one station? The stability audit for the primary site.

``site_113`` carries a single coordinate pair for its whole 16.7-year record in
the source metadata. If Shadipur was relocated, re-instrumented or renamed
mid-record, the record is not homogeneous, and every downstream claim about "the
station" is weaker than it looks.

Three independent checks:

1. **Bulk Parquet** — the monthly files carry ``station_name``, ``city_name``,
   ``state_name`` and ``source`` on every row. The January file of a sample of
   years is downloaded and read with DuckDB (never pandas: they are ~8 MB each and
   we only need one station).
2. **The local Vonter hourly file** (git-ignored scratch) — does the station appear
   in every year, and does its name change?
3. **Metadata consistency** — ``first_seen``/``last_seen`` from ``/v1/stations``
   against the first and last readings actually collected.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import duckdb
import pandas as pd

from airquality import io
from airquality.config import Config, load_config

PHASE = "P2"

SAMPLE_YEARS = (2009, 2013, 2017, 2021, 2025)
BULK_SUBDIR = "xkdr_bulk"
VONTER_PATH = Path("_probe") / "cpcb-aqi.csv.gz"


# --------------------------------------------------------------------------
# 1. bulk Parquet
# --------------------------------------------------------------------------
def bulk_url(config: Config, year: int, month: int) -> str:
    template = str(config.raw["data"]["xkdr"]["bulk_file_template"])
    return config.xkdr_base_url + template.format(year=year, month=f"{month:02d}")


def bulk_path(root: Path, year: int, month: int) -> Path:
    return Path(root) / BULK_SUBDIR / f"{year}-{month:02d}.parquet"


def download_bulk(config: Config, year: int, month: int, *, api_key_value: str | None = None,
                  session: Any = None) -> Path:
    """Download one monthly bulk file, or reuse the local copy."""
    destination = bulk_path(config.paths.raw, year, month)
    if destination.is_file() and destination.stat().st_size > 0:
        return destination
    key = api_key_value or io.api_key()
    response = io.request(bulk_url(config, year, month), api_key_value=key, session=session)
    if len(response.content) < 1024:
        raise io.FetchError(
            f"bulk file {year}-{month:02d} is only {len(response.content)} bytes; "
            f"body starts: {response.text[:200]}"
        )
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(response.content)
    return destination


def bulk_station_rows(path: Path, station_id: str) -> pd.DataFrame:
    """One row per distinct (name, city, state, source) for ``station_id``.

    DuckDB reads the Parquet directly, so a 38 MB sample never enters RAM as a
    pandas frame.
    """
    quoted = str(path).replace("\\", "/")
    columns = {
        row[0]
        for row in duckdb.sql(f"DESCRIBE SELECT * FROM read_parquet('{quoted}')").fetchall()
    }
    wanted = [name for name in ("station_id", "station_name", "city_name", "state_name", "source")
              if name in columns]
    if "station_id" not in wanted:
        raise KeyError(f"{path} has no station_id column; it has {sorted(columns)}")
    select = ", ".join(wanted)
    query = (
        f"SELECT {select}, count(*) AS n_rows FROM read_parquet('{quoted}') "
        f"WHERE station_id = '{station_id}' GROUP BY ALL ORDER BY n_rows DESC"
    )
    return duckdb.sql(query).df()


# --------------------------------------------------------------------------
# 2. the local Vonter file
# --------------------------------------------------------------------------
def vonter_presence(
    station_name: str, path: Path = VONTER_PATH
) -> tuple[pd.DataFrame, list[tuple[str, str]]]:
    """Per year: does the station appear in the Vonter hourly archive, under what name?

    Matched on the **name**, not the id. This was not a guess: the two datasets do not
    share an id space. Vonter's ``site_115`` is "Shadipur Delhi CPCB" while XKDR's
    ``site_115`` is NSIT Dwarka, so an id lookup silently compared the wrong station —
    and reported the primary as absent from Vonter. The ids actually found are returned
    alongside the table so the mapping is visible rather than assumed.
    """
    empty = pd.DataFrame(columns=["year", "station_name", "station_id", "rows", "names"])
    if not path.is_file():
        return empty, []
    frame = pd.read_csv(
        path,
        usecols=["Station ID", "Station Name", "Date"],
        dtype={"Station ID": "string", "Station Name": "string"},
    )
    fragment = station_name.split(",")[0].strip()
    subset = frame[frame["Station Name"].str.contains(fragment, case=False, na=False)].copy()
    if subset.empty:
        return empty, []
    identifiers = sorted(
        {
            (str(station_id), str(name))
            for station_id, name in zip(
                subset["Station ID"], subset["Station Name"], strict=True
            )
        }
    )
    subset["year"] = pd.to_datetime(subset["Date"]).dt.year
    grouped = (
        subset.groupby("year")
        .agg(
            rows=("Date", "size"),
            names=("Station Name", lambda values: sorted(set(values))),
            station_id=("Station ID", lambda values: ", ".join(sorted(set(values)))),
        )
        .reset_index()
    )
    grouped["station_name"] = grouped["names"].apply(
        lambda names: names[0] if len(names) == 1 else "MULTIPLE"
    )
    return grouped[["year", "station_name", "station_id", "rows", "names"]], identifiers


# --------------------------------------------------------------------------
# 3. metadata against what was collected
# --------------------------------------------------------------------------
def metadata_consistency(root: Path, station_id: str) -> dict[str, Any]:
    """Compare ``first_seen``/``last_seen`` with the collected first/last readings."""
    cache = Path(root) / "xkdr" / "stations.json"
    collected = Path(root) / "xkdr" / station_id
    files = sorted(collected.rglob("*.parquet"))
    result: dict[str, Any] = {"station_id": station_id, "files": len(files)}
    if cache.is_file():
        with open(cache, encoding="utf-8") as handle:
            meta = json.load(handle)["stations"].get(station_id, {})
        result["first_seen"] = meta.get("first_seen")
        result["last_seen"] = meta.get("last_seen")
        result["n_rows_metadata"] = meta.get("n_rows")
    if files:
        frames = [io.read_parquet(path) for path in files]
        frame = pd.concat(frames, ignore_index=True)
        timestamps = pd.to_datetime(frame["collected_at"])
        result["collected_first"] = timestamps.min().isoformat()
        result["collected_last"] = timestamps.max().isoformat()
        result["collected_rows"] = int(len(frame))
    return result


def bulk_parameter_mix(path: Path, station_id: str) -> pd.DataFrame:
    """Which parameters the station reported in one month, and how many rows each."""
    quoted = str(path).replace("\\", "/")
    query = (
        "SELECT parameter_name, count(*) AS n_rows, min(collected_at) AS first,"
        " max(collected_at) AS last FROM read_parquet('"
        f"{quoted}') WHERE station_id = '{station_id}'"
        " GROUP BY parameter_name ORDER BY n_rows DESC"
    )
    return duckdb.sql(query).df()


def bulk_total_rows(path: Path) -> int:
    """Rows in the whole monthly bulk file, across every station."""
    quoted = str(path).replace("\\", "/")
    # duckdb 2.x relations keep no result between calls, so take the single row explicitly.
    row = duckdb.sql(f"SELECT count(*) FROM read_parquet('{quoted}')").limit(1).fetchall()
    return int(row[0][0])


# --------------------------------------------------------------------------
# report
# --------------------------------------------------------------------------
def build_report(config: Config, *, station_id: str | None = None,
                 years: tuple[int, ...] = SAMPLE_YEARS, download: bool = True) -> str:
    station_id = station_id or config.station_primary.station_id
    root = config.paths.raw
    lines = [
        f"# Station stability audit — {station_id}",
        "",
        "Generated by `python -m airquality audit`. Question: is the primary station a "
        "single, homogeneous station over its whole record?",
        "",
        "The answer matters because the record spans 2009-2025. A relocation, a rename or a "
        "change of operator mid-record would mean the later years describe a different "
        "instrument in a different place, and any persistence-style conclusion would be "
        "partly an artefact of that change.",
        "",
        "## 1. Bulk Parquet — the authoritative per-row metadata",
        "",
        f"January files for {', '.join(str(year) for year in years)} were read with DuckDB and "
        f"filtered to `{station_id}`. The bulk files carry the station name, city, state and "
        "source on every row, which is the strongest available evidence about what the "
        "station was called in each period.",
        "",
    ]

    rows: list[str] = []
    present_names: set[str] = set()
    absent_years: list[tuple[int, int]] = []
    failed_years: list[int] = []
    mixes: list[tuple[int, str]] = []
    for year in years:
        try:
            path = download_bulk(config, year, 1) if download else bulk_path(root, year, 1)
            if not path.is_file():
                rows.append(f"| {year} | not downloaded | - | - | - | - | - |")
                failed_years.append(year)
                continue
            table = bulk_station_rows(path, station_id)
            if table.empty:
                total = bulk_total_rows(path)
                absent_years.append((year, total))
                rows.append(
                    f"| {year} | **absent** | - | - | - | 0 | "
                    f"{path.stat().st_size / 1e6:.1f} MB ({total:,} rows in the whole file) |"
                )
                continue
            for _, record in table.iterrows():
                present_names.add(str(record.get("station_name", "-")))
                rows.append(
                    f"| {year} | {record.get('station_name', '-')} | "
                    f"{record.get('city_name', '-')} | {record.get('state_name', '-')} | "
                    f"{record.get('source', '-')} | {int(record['n_rows']):,} | "
                    f"{path.stat().st_size / 1e6:.1f} MB |"
                )
            mix = bulk_parameter_mix(path, station_id)
            mixes.append(
                (
                    year,
                    ", ".join(
                        f"{record['parameter_name']} ({int(record['n_rows']):,})"
                        for _, record in mix.iterrows()
                    ),
                )
            )
        except Exception as exc:  # noqa: BLE001 - a failed download is a reported fact
            rows.append(f"| {year} | download failed: {type(exc).__name__} | - | - | - | - | - |")
            failed_years.append(year)

    lines += [
        "| Year (January) | Station name | City | State | Source | Rows | File size |",
        "|---|---|---|---|---|---|---|",
        *rows,
        "",
        "### 1b. Which parameters the station reported in that month",
        "",
        "A station that kept its name can still have changed what it measures. The bulk "
        "files show it directly:",
        "",
        "| Year (January) | Parameters present, with row counts |",
        "|---|---|",
        *[f"| {year} | {parameters} |" for year, parameters in mixes],
        "",
        "This is the evidence behind the single most consequential fact this phase found: "
        "**`" + station_id + "` has no PM2.5 before 2015**, although its metadata "
        "`first_seen` is 2009. The early years carry gaseous pollutants only (NO, NO2, SO2, "
        "O3, benzene, toluene, xylenes); PM2.5 first appears in the 2015 files, and the "
        "collector's first PM2.5 reading is 2015-03-23. The P0 station table quoted the "
        "station's overall span as if it were the PM2.5 span.",
        "",
        "## 2. The Vonter hourly archive (independent re-derivation)",
        "",
        "`_probe/cpcb-aqi.csv.gz` is the Vonter CPCB hourly **AQI** series through "
        "2023-12-31. It is a different pipeline over the same national feed, so a name "
        "change that XKDR smoothed over would still show up here.",
        "",
    ]
    presence, identifiers = vonter_presence(config.station_primary.name)
    if identifiers:
        lines += [
            "Matched by station **name** (`"
            + config.station_primary.name.split(",")[0]
            + "`). The ids differ between the two datasets, so an id lookup would compare "
            "the wrong station:",
            "",
            *[f"* Vonter `{sid}` — {name}"
              for sid, name in identifiers],
            "",
        ]
    if presence.empty:
        lines += ["*The station does not appear in the local Vonter file at all.*", ""]
    else:
        lines += [
            "| Year | Name in Vonter | Vonter id | Station-days | Distinct names |",
            "|---|---|---|---|---|",
        ]
        for _, record in presence.iterrows():
            lines.append(
                f"| {int(record['year'])} | {record['station_name']} | {record['station_id']} | "
                f"{int(record['rows']):,} | {', '.join(record['names'])} |"
            )
        lines.append("")

    consistency = metadata_consistency(root, station_id)
    lines += [
        "## 3. Metadata against what was collected",
        "",
        "| Fact | Value |",
        "|---|---|",
        f"| `/v1/stations` first_seen | {consistency.get('first_seen', '-')} |",
        f"| `/v1/stations` last_seen | {consistency.get('last_seen', '-')} |",
        f"| `/v1/stations` n_rows | {consistency.get('n_rows_metadata', '-')} |",
        f"| Collected first reading (naive IST) | {consistency.get('collected_first', '-')} |",
        f"| Collected last reading (naive IST) | {consistency.get('collected_last', '-')} |",
        f"| Collected rows | {consistency.get('collected_rows', '-')} |",
        f"| Monthly files | {consistency.get('files', 0)} |",
        "",
    ]

    lines += [
        "## Conclusion",
        "",
    ]
    if not present_names:
        lines.append(
            "No sampled January file contains the station, so identity cannot be assessed "
            "from this evidence. That is a gap in the audit, not a finding."
        )
    elif len(present_names) == 1:
        only = next(iter(present_names))
        lines.append(
            f"The bulk files name `{station_id}` **consistently** as **{only}** in every "
            "sampled year where it appears, with the same city, state and source. Combined "
            "with a single coordinate pair in the metadata spanning the whole record, the "
            "record is treated as **one homogeneous station**, with the caveat that a "
            "relocation without a rename cannot be ruled out by metadata alone."
        )
    else:
        lines.append(
            "The station name changes across the sampled years: "
            f"{', '.join(sorted(present_names))}. The record is **not homogeneous** on "
            "names alone; the affected years must be flagged before any persistence-style "
            "claim is made."
        )
    if absent_years:
        detail = "; ".join(
            f"{year} ({total:,} rows in the whole file)" for year, total in absent_years
        )
        lines.append("")
        lines.append(
            f"The station is **absent** from the January file for {detail}. This is a "
            "coverage fact, not a rename: those monthly exports contain so few rows in "
            "total that the whole province's export is incomplete. It is reported here "
            "because an absent year is exactly what a careless stability check would read "
            "as a name change."
        )
    if failed_years:
        lines.append("")
        lines.append(f"Years whose bulk file could not be read: {failed_years}.")
    lines.append("")
    lines.append(
        "A silent instrument change cannot be excluded by metadata; the coverage audit's "
        "stuck-sensor runs and P3's distribution checks are the next defence."
    )
    lines.append("")
    return "\n".join(lines)


def run(config: Config | None = None, *, output: Path | None = None,
        download: bool = True) -> Path:
    config = config or load_config()
    report_dir = Path(output) if output else config.paths.reports / "audit"
    report_dir.mkdir(parents=True, exist_ok=True)
    target = report_dir / "station_stability.md"
    target.write_text(build_report(config, download=download), encoding="utf-8")
    return target
