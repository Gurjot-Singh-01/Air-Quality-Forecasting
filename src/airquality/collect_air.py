"""XKDR air-quality collector: one station, one parameter, one month per request.

Why it is shaped this way
-------------------------
Two traps in this API both look like success:

* ``station=a,b,c`` returns **HTTP 200 with zero rows**. One station per request.
* PM2.5 *and* PM10 for one station-year exceed the 10,000-row cap, and the API
  answers **HTTP 200 with ``x-truncated: true``**. One parameter and one month per
  request, and every response is checked before anything is written.

``collected_at`` is a **naive IST** timestamp. The raw layer keeps it exactly as
the API sent it — the conversion belongs to P3's ``clean.py``, which is tested —
but :func:`assert_naive_timestamps` proves it is still naive, so a future change
at the source cannot slip past unnoticed.

A month with no data is a **fact, not an error**: ``site_113`` genuinely has no
readings for January-March 2025. Such a chunk is recorded as zero rows with a
reason and the run continues. Nothing is ever fabricated.
"""

from __future__ import annotations

import calendar
import hashlib
import json
import logging
import time
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pandas as pd

from airquality import io
from airquality.config import Config, load_config

PHASE = "P2"

logger = logging.getLogger(__name__)

#: The raw columns, in the order the API returns them.
RAW_COLUMNS = ("station_id", "parameter_name", "unit", "collected_at", "value")

RAW_SUBDIR = "xkdr"
MANIFEST_NAME = "manifest.json"
STATIONS_CACHE = "stations.json"

#: The second pollutant is collected for the primary station only: P3's EDA asks
#: how PM2.5 relates to PM10, and one station answers that without multiplying the
#: request count.
SECOND_PARAMETER = "PM10"


@dataclass(frozen=True)
class Target:
    """One (station, parameter) time series to collect."""

    station_id: str
    parameter: str


# --------------------------------------------------------------------------
# planning
# --------------------------------------------------------------------------
def targets(config: Config | None = None) -> list[Target]:
    """The six station/parameter combinations from the P2 brief.

    Derived from the config rather than typed here, so the station list has one
    source of truth. PM10 is collected for the primary station only.
    """
    config = config or load_config()
    primary = config.station_primary.station_id
    plan = [Target(primary, config.target_parameter), Target(primary, SECOND_PARAMETER)]
    for station in (*config.station_backups, *config.station_cross_city):
        plan.append(Target(station.station_id, config.target_parameter))
    return plan


def month_bounds(year: int, month: int) -> tuple[date, date]:
    """First and last calendar day of a month."""
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, 1), date(year, month, last_day)


def expected_hours(year: int, month: int) -> int:
    """Hours a complete month would contain (28/29/30/31 days x 24)."""
    first, last = month_bounds(year, month)
    return (last - first).days * 24 + 24


def month_chunks(start: date, end: date) -> list[tuple[int, int]]:
    """Every ``(year, month)`` touched by the inclusive range ``start..end``.

    Pure and deterministic: the collector's resume logic and the tests both build
    on it, so it never consults the network or the clock.
    """
    if start > end:
        raise ValueError(f"start {start} is after end {end}")
    chunks: list[tuple[int, int]] = []
    year, month = start.year, start.month
    while (year, month) <= (end.year, end.month):
        chunks.append((year, month))
        month += 1
        if month == 13:
            year, month = year + 1, 1
    return chunks


def month_span_in_range(year: int, month: int, start: date, end: date) -> tuple[date, date]:
    """Clip a month to the requested range, so the first/last chunk is not oversized."""
    first, last = month_bounds(year, month)
    return max(first, start), min(last, end)


def raw_directory(root: Path, station_id: str, parameter: str) -> Path:
    """``data/raw/xkdr/<station>/<parameter>/`` — where the year folders live."""
    return Path(root) / RAW_SUBDIR / station_id / parameter


def raw_file_path(root: Path, station_id: str, parameter: str, year: int, month: int) -> Path:
    """``data/raw/xkdr/<station>/<parameter>/<year>/<month>.parquet``."""
    return raw_directory(root, station_id, parameter) / f"{year}" / f"{month:02d}.parquet"


def span_from_metadata(station: dict[str, Any]) -> tuple[date, date]:
    """The station's own ``first_seen``/``last_seen`` as a date range.

    Rounded **outwards to whole months** so the window covers every hour the
    station claims to have. The API's own metadata is the only span we trust —
    typing a range by hand is how the P0 table acquired six wrong station labels.
    """
    first = _as_date(station.get("first_seen"), "first_seen")
    last = _as_date(station.get("last_seen"), "last_seen")
    last_day = calendar.monthrange(last.year, last.month)[1]
    return date(first.year, first.month, 1), date(last.year, last.month, last_day)


def _as_date(value: Any, where: str) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str) and value:
        return date.fromisoformat(value[:10])
    raise ValueError(f"station metadata has no usable {where}: {value!r}")


# --------------------------------------------------------------------------
# parsing and guards
# --------------------------------------------------------------------------
def readings_frame(payload: Any) -> pd.DataFrame:
    """Turn the API's ``data`` array into a frame with the raw columns.

    The timestamp stays a **naive** datetime in IST, exactly as sent. Parsing is
    explicit (``format="ISO8601"``) so a locale-dependent guess can never shift it.
    """
    rows = payload.get("data") if isinstance(payload, dict) else payload
    frame = pd.DataFrame(rows or [], columns=list(RAW_COLUMNS))
    if frame.empty:
        frame["collected_at"] = pd.to_datetime(pd.Series([], dtype="object"), format="ISO8601")
        frame["value"] = pd.Series([], dtype="float64")
        return frame[list(RAW_COLUMNS)]
    frame["collected_at"] = pd.to_datetime(frame["collected_at"], format="ISO8601")
    frame["value"] = pd.to_numeric(frame["value"], errors="coerce")
    return frame[list(RAW_COLUMNS)]


def assert_row_count_matches(response: Any, frame: pd.DataFrame) -> int:
    """Raise unless the parsed body has exactly the rows the server reported.

    ``x-truncated`` (raised by :func:`airquality.io.assert_not_truncated`) catches
    the row cap. This catches the other half: a body that parsed into fewer rows
    than the server said it sent. That is silent data loss, so it must not pass.
    """
    reported = io.row_count(response)
    parsed = len(frame)
    if parsed != reported:
        raise io.FetchError(
            f"row-count mismatch: server reported {reported}, parsed {parsed}. "
            "Refusing to write a partial chunk."
        )
    return parsed


def assert_naive_timestamps(frame: pd.DataFrame, column: str = "collected_at") -> None:
    """Raise unless ``column`` is a naive datetime column.

    The single IST-UTC conversion in :func:`airquality.io.to_utc` depends on the
    raw column being naive. If the source ever starts sending an offset, this fires
    here rather than 5.5 hours later in a feature matrix.
    """
    series = frame[column]
    if not pd.api.types.is_datetime64_any_dtype(series):
        raise TypeError(f"{column} must be a datetime column, got {series.dtype}")
    if isinstance(series.dtype, pd.DatetimeTZDtype):
        raise ValueError(
            f"{column} arrived timezone-aware ({series.dt.tz}); the raw layer expects naive IST"
        )


def sha256_of(path: Path) -> str:
    """SHA-256 of a file, so a manifest entry can be checked on read-back."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


# --------------------------------------------------------------------------
# fetching
# --------------------------------------------------------------------------
def measurements_url(config: Config) -> str:
    path = config.raw["data"]["xkdr"]["measurements_path"]
    return config.xkdr_base_url + str(path)


def fetch_month(
    config: Config,
    station_id: str,
    parameter: str,
    year: int,
    month: int,
    *,
    api_key_value: str,
    start: date | None = None,
    end: date | None = None,
    session: Any = None,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Fetch one month of one parameter for one station, with every guard applied.

    Returns the raw frame and the manifest record for it. An empty month is
    returned as an empty frame with ``rows == 0``; deciding whether that is a gap
    or an error belongs to the caller, which knows the station's own span.
    """
    first, last = month_span_in_range(year, month, start or month_bounds(year, month)[0],
                                      end or month_bounds(year, month)[1])
    params = {
        "station": station_id,
        "parameter": parameter,
        "start": first.isoformat(),
        "end": last.isoformat(),
        "agg": "raw",
        "limit": config.xkdr_max_rows,
    }
    url = measurements_url(config)
    retrieved_at = datetime.now(tz=None).astimezone().isoformat(timespec="seconds")

    response = io.request(url, params=params, api_key_value=api_key_value, session=session)
    io.assert_not_truncated(response)
    try:
        payload = response.json()
    except ValueError as exc:
        raise io.FetchError(
            f"GET {url} did not return JSON for {station_id} {year}-{month:02d}"
        ) from exc

    frame = readings_frame(payload)
    # expected_min=0 on purpose: a genuinely empty month is a recorded fact, not a
    # failure. assert_rows still proves the row count is readable at all.
    io.assert_rows(response, expected_min=0)
    rows = assert_row_count_matches(response, frame)
    assert_naive_timestamps(frame)

    hours = (last - first).days * 24 + 24
    units = sorted({str(unit) for unit in frame["unit"].dropna().unique()})
    record = {
        "station_id": station_id,
        "parameter": parameter,
        "year": year,
        "month": month,
        "query_start": first.isoformat(),
        "query_end": last.isoformat(),
        "rows": rows,
        "rows_parsed": len(frame),
        "x_row_count": rows,
        "x_truncated": False,
        "hours_expected": hours,
        "coverage": round(rows / hours, 4) if hours else 0.0,
        "first_timestamp": _iso(frame["collected_at"].min()),
        "last_timestamp": _iso(frame["collected_at"].max()),
        "unit": units[0] if len(units) == 1 else units,
        "endpoint": url,
        "query": params,
        "retrieved_at": retrieved_at,
    }
    if rows == 0:
        record["reason"] = "the source returned no rows for this month"
    return frame, record


def _iso(value: Any) -> str | None:
    if value is None or pd.isna(value):
        return None
    return pd.Timestamp(value).isoformat()


def write_chunk(frame: pd.DataFrame, path: Path) -> Path:
    """Write one monthly Parquet file into the immutable raw layer."""
    if path.exists():
        raise FileExistsError(f"{path} already exists; the collector should have skipped it")
    frame = frame.copy()
    frame["value"] = frame["value"].astype("float32")
    return io.write_parquet(frame, path)


# --------------------------------------------------------------------------
# orchestration
# --------------------------------------------------------------------------
def load_manifest(path: Path) -> dict[str, Any]:
    if path.is_file():
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    return {"files": [], "stations_cache": STATIONS_CACHE}


def save_manifest(manifest: dict[str, Any], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".json.tmp")
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(manifest, handle, indent=1, sort_keys=False)
    temporary.replace(path)


def fetch_stations(config: Config, *, api_key_value: str, session: Any = None) -> dict[str, Any]:
    """Fetch ``/v1/stations`` and index it by ``station_id``.

    Station names are read from here and never typed: the P0 probe table got six of
    its ten labels wrong by typing them.
    """
    url = config.xkdr_base_url + str(config.raw["data"]["xkdr"]["stations_path"])
    response = io.request(url, api_key_value=api_key_value, session=session)
    io.assert_not_truncated(response)
    payload = response.json()
    rows = payload.get("data") or []
    io.assert_rows(response, expected_min=1)
    index: dict[str, Any] = {
        "retrieved_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "url": url,
        "count": len(rows),
        "stations": {},
    }
    for row in rows:
        index["stations"][str(row["station_id"])] = {
            key: row.get(key)
            for key in (
                "station_name",
                "state_name",
                "city_name",
                "source",
                "latitude",
                "longitude",
                "first_seen",
                "last_seen",
                "n_rows",
                "parameters",
            )
        }
    return index


def collect(
    config: Config | None = None,
    *,
    api_key_value: str | None = None,
    delay: float | None = None,
    session: Any = None,
    plan: list[Target] | None = None,
    progress: bool = True,
) -> dict[str, Any]:
    """Collect every planned series into the raw layer, resuming where it stopped.

    A file that already exists is **skipped**, never re-fetched and never
    overwritten; its row count and checksum are read back into the manifest so the
    record stays complete across restarts.
    """
    config = config or load_config()
    key = api_key_value or io.api_key()
    pause = float(config.api.get("request_delay_seconds", 0.0) if delay is None else delay)
    root = config.paths.raw
    manifest_path = Path(root) / RAW_SUBDIR / MANIFEST_NAME

    stations = fetch_stations(config, api_key_value=key, session=session)
    cache_path = Path(root) / RAW_SUBDIR / STATIONS_CACHE
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    with open(cache_path, "w", encoding="utf-8") as handle:
        json.dump(stations, handle, indent=1)

    manifest = load_manifest(manifest_path)
    manifest["stations_cache"] = STATIONS_CACHE
    manifest["stations_retrieved_at"] = stations["retrieved_at"]
    by_key = {(entry["station_id"], entry["parameter"], entry["year"], entry["month"]): entry
              for entry in manifest["files"]}

    requests_made = 0
    for target in plan if plan is not None else targets(config):
        metadata = stations["stations"].get(target.station_id)
        if metadata is None:
            raise KeyError(f"{target.station_id} is not in /v1/stations")
        start, end = span_from_metadata(metadata)
        logger.info("%s %s: %s -> %s", target.station_id, target.parameter, start, end)
        for year, month in month_chunks(start, end):
            path = raw_file_path(root, target.station_id, target.parameter, year, month)
            key_tuple = (target.station_id, target.parameter, year, month)
            if path.exists():
                existing = io.read_parquet(path)
                record = dict(by_key.get(key_tuple, {}))
                record.update(
                    {
                        "station_id": target.station_id,
                        "parameter": target.parameter,
                        "year": year,
                        "month": month,
                        "rows": len(existing),
                        "rows_parsed": len(existing),
                        "sha256": sha256_of(path),
                        "status": "skipped-existing",
                    }
                )
                by_key[key_tuple] = record
                manifest["files"] = list(by_key.values())
                continue

            frame, record = fetch_month(
                config,
                target.station_id,
                target.parameter,
                year,
                month,
                api_key_value=key,
                start=start,
                end=end,
                session=session,
            )
            requests_made += 1
            if not frame.empty:
                write_chunk(frame, path)
                record["path"] = str(path.relative_to(root.parent.parent))
                record["sha256"] = sha256_of(path)
                record["status"] = "written"
            else:
                record["status"] = "empty"
            by_key[key_tuple] = record
            manifest["files"] = list(by_key.values())
            manifest["requests_made"] = requests_made
            save_manifest(manifest, manifest_path)
            if progress:
                logger.info(
                    "%s %s %04d-%02d: %d rows%s",
                    target.station_id,
                    target.parameter,
                    year,
                    month,
                    record["rows"],
                    "" if record["rows"] else " (empty)",
                )
            if pause:
                time.sleep(pause)

    manifest["files"] = list(by_key.values())
    manifest["requests_made"] = requests_made
    manifest["files_written"] = sum(
        1 for entry in manifest["files"] if entry.get("status") == "written"
    )
    manifest["total_rows"] = sum(int(entry.get("rows") or 0) for entry in manifest["files"])
    save_manifest(manifest, manifest_path)
    return manifest


def main(argv: list[str] | None = None) -> int:
    """``python -m airquality collect-air``."""
    import argparse

    parser = argparse.ArgumentParser(prog="collect-air", description=__doc__.splitlines()[0])
    parser.add_argument("--delay", type=float, default=None, help="seconds between requests")
    parser.add_argument("--quiet", action="store_true", help="log warnings only")
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.WARNING if args.quiet else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    manifest = collect(delay=args.delay, progress=not args.quiet)
    written = manifest.get("files_written", 0)
    skipped = sum(1 for entry in manifest["files"] if entry.get("status") == "skipped-existing")
    empty = sum(1 for entry in manifest["files"] if entry.get("status") == "empty")
    print(
        f"collected {written} new files, skipped {skipped} existing, "
        f"{empty} empty months, {manifest.get('total_rows', 0)} rows total, "
        f"{manifest.get('requests_made', 0)} requests this run"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
