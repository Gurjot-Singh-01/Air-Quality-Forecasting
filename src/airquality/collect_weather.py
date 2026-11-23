"""Open-Meteo weather collector: reanalysis (W1/W3) and explicit-model forecast (W2).

Why the model must be named
---------------------------
The Historical Forecast API's default ``best_match`` returns values
**byte-identical to the reanalysis** — measured in this repository, see
``reports/audit/weather_tiers.md``. Requesting it and calling the result "an
archived forecast" would hand the model the future while looking correct.
:func:`assert_explicit_model` therefore refuses ``best_match`` and
``previous_runs`` outright, and no caller can reach the forecast endpoint without
passing a model name.

Both series are stored in **UTC**. ``timezone=UTC`` is requested from the API and
:func:`airquality.io.to_utc`-style awareness is asserted on the way in, so a
silently local-time series cannot enter the pipeline.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pandas as pd

from airquality import io
from airquality.config import Config, load_config

PHASE = "P2"

logger = logging.getLogger(__name__)

#: Model names that mean "give me whatever the API thinks is best". On this API
#: that is the reanalysis, so it is an oracle for W2 purposes.
FORBIDDEN_FOR_FORECAST = frozenset({"best_match", "previous_runs", "previous-runs"})

RAW_SUBDIR = "openmeteo"
MANIFEST_NAME = "manifest.json"

REANALYSIS_SERIES = "reanalysis"
FORECAST_SERIES = "forecast_model"
JMA_SERIES = "forecast_model_jma"

#: The reanalysis endpoint must **never** receive a ``models=`` parameter. Adding one
#: makes ``archive-api`` return forecast-model output instead of reanalysis, and a
#: comparison then silently becomes forecast-vs-forecast with a mean error of 0.00 --
#: a result that looks like a perfect model and is actually a broken request.
#: ``models=`` belongs only on ``historical-forecast-api`` and ``single-runs-api``.
ARCHIVE_FORBIDS_MODELS = True


def assert_explicit_model(model: str | None) -> str:
    """Return ``model`` if it names a real model, else raise.

    This is the single line of defence against the W2 oracle. It is deliberately
    strict: an empty or default model cannot be "fixed up" into a valid one.
    """
    if not model or not str(model).strip():
        raise ValueError(
            "an archived forecast must name an explicit model (for example gfs_seamless): "
            "the API default is byte-identical to the reanalysis and would leak the future"
        )
    name = str(model).strip()
    if name.lower() in FORBIDDEN_FOR_FORECAST:
        raise ValueError(
            f"model={name!r} is the reanalysis in disguise and is forbidden for the "
            "archived-forecast series"
        )
    return name


def series_directory(root: Path, series: str) -> Path:
    return Path(root) / RAW_SUBDIR / series


def series_file(root: Path, series: str, year: int) -> Path:
    return series_directory(root, series) / f"{year}.parquet"


def _endpoint(config: Config, series: str) -> str:
    key = "archive" if series == REANALYSIS_SERIES else "historical_forecast"
    return str(config.raw["weather"]["endpoints"][key])


def _chunks(start: date, end: date, chunk_days: int) -> list[tuple[date, date]]:
    """Split ``start..end`` into inclusive **calendar-year** windows.

    A year is the natural unit: it keeps the manifest readable, one Parquet file
    per year, and a failed request costs one year rather than one record.
    ``chunk_days`` (``weather.request_chunk_days``, 366) is checked as an upper
    bound rather than driving the split, because a fixed 366-day step from a leap
    year would straddle two calendar years and break the one-file-per-year rule.
    """
    if start > end:
        raise ValueError(f"start {start} is after end {end}")
    windows: list[tuple[date, date]] = []
    cursor = start
    while cursor <= end:
        window_end = min(end, date(cursor.year, 12, 31))
        if (window_end - cursor).days + 1 > chunk_days:
            raise ValueError(
                f"a single year ({cursor}..{window_end}) exceeds weather.request_chunk_days "
                f"({chunk_days}); raise that value in configs/config.yaml"
            )
        windows.append((cursor, window_end))
        cursor = date.fromordinal(window_end.toordinal() + 1)
    return windows


def parse_hourly(payload: dict[str, Any], variables: tuple[str, ...]) -> pd.DataFrame:
    """Turn an Open-Meteo ``hourly`` block into an aware-UTC frame named ``time``."""
    hourly = payload.get("hourly")
    if not isinstance(hourly, dict) or "time" not in hourly:
        raise ValueError("Open-Meteo response has no hourly block")
    frame = pd.DataFrame({"time": pd.to_datetime(hourly["time"], format="ISO8601", utc=True)})
    for name in variables:
        if name not in hourly:
            raise ValueError(f"Open-Meteo response is missing the variable {name}")
        frame[name] = pd.to_numeric(pd.Series(hourly[name]), errors="coerce")
    if str(frame["time"].dtype) != "datetime64[us, UTC]":
        frame["time"] = frame["time"].dt.tz_convert("UTC")
    return frame


def assert_non_null(
    frame: pd.DataFrame, variables: tuple[str, ...], *, label: str
) -> dict[str, int]:
    """Raise when a variable is entirely null, and otherwise return its non-null count.

    A window of 48 null hours is a real silent failure mode in this API: HTTP 200,
    right length, no values. A variable that is *partly* null is allowed and
    reported; one that is entirely null means the request was wrong.
    """
    counts = {}
    for name in variables:
        non_null = int(frame[name].notna().sum())
        counts[name] = non_null
        if non_null == 0:
            raise io.InsufficientRowsError(
                f"{label}: every value of {name} is null. The API answered 200 with no data."
            )
    return counts


def fetch_window(
    config: Config,
    series: str,
    start: date,
    end: date,
    *,
    model: str | None = None,
    session: Any = None,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Fetch one chunk of one series, with the model rule and the null guard applied."""
    variables = tuple(config.weather_variables)
    params: dict[str, Any] = {
        "latitude": config.weather_grid[0],
        "longitude": config.weather_grid[1],
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "hourly": ",".join(variables),
        "timezone": "UTC",
    }
    if series != REANALYSIS_SERIES:
        params["models"] = assert_explicit_model(model)

    url = _endpoint(config, series)
    retrieved_at = datetime.now().astimezone().isoformat(timespec="seconds")
    response = io.request(url, params=params, session=session)
    payload = response.json()
    frame = parse_hourly(payload, variables)
    if not isinstance(frame["time"].dtype, pd.DatetimeTZDtype):
        raise ValueError("weather timestamps must be timezone-aware UTC")
    non_null = assert_non_null(frame, variables, label=f"{series} {start}..{end}")

    record = {
        "series": series,
        "start": start.isoformat(),
        "end": end.isoformat(),
        "model": params.get("models"),
        "rows": len(frame),
        "non_null": non_null,
        "variables": list(variables),
        "grid": {"latitude": payload.get("latitude"), "longitude": payload.get("longitude"),
                 "elevation": payload.get("elevation")},
        "timezone": payload.get("timezone"),
        "endpoint": url,
        "query": params,
        "retrieved_at": retrieved_at,
    }
    return frame, record


def collect_series(
    config: Config,
    series: str,
    start: date,
    end: date,
    *,
    model: str | None = None,
    delay: float | None = None,
    session: Any = None,
    progress: bool = True,
) -> dict[str, Any]:
    """Collect one series year by year, resuming past files that already exist."""
    root = config.paths.raw
    manifest_path = series_directory(root, series) / MANIFEST_NAME
    manifest = {"files": []}
    if manifest_path.is_file():
        with open(manifest_path, encoding="utf-8") as handle:
            manifest = json.load(handle)
    known = {entry["start"]: entry for entry in manifest.get("files", [])}
    pause = float(config.api.get("request_delay_seconds", 0.0) if delay is None else delay)

    requests_made = 0
    windows = _chunks(start, end, config.raw["weather"]["request_chunk_days"])
    for window_start, window_end in windows:
        multi_year = window_start.year != window_end.year
        path = None if multi_year else series_file(root, series, window_start.year)
        if path is not None and path.exists():
            frame = io.read_parquet(path)
            entry = dict(known.get(window_start.isoformat(), {}))
            entry.update(
                {
                    "series": series,
                    "start": window_start.isoformat(),
                    "end": window_end.isoformat(),
                    "model": model,
                    "rows": len(frame),
                    "status": "skipped-existing",
                    "sha256": _sha256(path),
                }
            )
            known[window_start.isoformat()] = entry
            manifest["files"] = list(known.values())
            continue

        frame, record = fetch_window(
            config, series, window_start, window_end, model=model, session=session
        )
        requests_made += 1
        if path is None:
            raise ValueError(
                "a request window spans two calendar years; check weather.request_chunk_days"
            )
        io.write_parquet(frame, path)
        record["path"] = str(path.relative_to(root.parent.parent))
        record["sha256"] = _sha256(path)
        record["status"] = "written"
        known[window_start.isoformat()] = record
        manifest["files"] = list(known.values())
        manifest["requests_made"] = requests_made
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        with open(manifest_path, "w", encoding="utf-8") as handle:
            json.dump(manifest, handle, indent=1)
        if progress:
            logger.info("%s %s..%s: %d rows", series, window_start, window_end, len(frame))
        if pause:
            time.sleep(pause)

    manifest["files"] = list(known.values())
    manifest["requests_made"] = requests_made
    manifest["total_rows"] = sum(int(entry.get("rows") or 0) for entry in manifest["files"])
    with open(manifest_path, "w", encoding="utf-8") as handle:
        json.dump(manifest, handle, indent=1)
    return manifest


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


# --------------------------------------------------------------------------
# the two public entry points named in the P1 contract
# --------------------------------------------------------------------------
def fetch_reanalysis(start: date, end: date, *, config: Config | None = None,
                     session: Any = None) -> pd.DataFrame:
    """W1/W3: hourly reanalysis weather for the configured grid cell."""
    config = config or load_config()
    frames = []
    windows = _chunks(start, end, config.raw["weather"]["request_chunk_days"])
    for window_start, window_end in windows:
        frame, _ = fetch_window(
            config, REANALYSIS_SERIES, window_start, window_end, session=session
        )
        frames.append(frame)
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def fetch_archived_forecast(start: date, end: date, model: str, *, config: Config | None = None,
                            session: Any = None) -> pd.DataFrame:
    """W2 candidate: archived forecast, explicit model only, never ``best_match``."""
    config = config or load_config()
    assert_explicit_model(model)
    frames = []
    windows = _chunks(start, end, config.raw["weather"]["request_chunk_days"])
    for window_start, window_end in windows:
        frame, _ = fetch_window(
            config, FORECAST_SERIES, window_start, window_end, model=model, session=session
        )
        frames.append(frame)
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def secondary_series(config: Config) -> list[dict[str, Any]]:
    """The extra archived-forecast series declared under ``weather.tiers.W2``.

    Read from the YAML so the model, its directory and its window have one source of
    truth. An absent block means "none", which keeps a config without a second
    series loadable.
    """
    block = (config.raw.get("weather", {}).get("tiers", {}).get("W2", {}) or {}).get(
        "secondary"
    )
    if not isinstance(block, dict) or not block:
        return []
    return [
        {
            "model": assert_explicit_model(str(block.get("model"))),
            "series": str(block.get("series") or f"forecast_model_{block.get('model')}"),
            "start": _as_date(block.get("window_start"), "window_start"),
            "end": _as_date(block.get("window_end"), "window_end"),
        }
    ]


def _as_date(value: Any, where: str) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str) and value:
        return date.fromisoformat(value[:10])
    raise ValueError(f"weather.tiers.W2.secondary.{where} must be a date, got {value!r}")


def collect(config: Config | None = None, *, delay: float | None = None,
            session: Any = None, progress: bool = True) -> dict[str, Any]:
    """Collect every configured series over its own window."""
    config = config or load_config()
    w1_start = config.splits.train_start
    results: dict[str, Any] = {}
    results[REANALYSIS_SERIES] = collect_series(
        config, REANALYSIS_SERIES, w1_start, config.splits.test_end,
        delay=delay, session=session, progress=progress,
    )
    w2 = config.weather_tiers["W2"]
    results[FORECAST_SERIES] = collect_series(
        config, FORECAST_SERIES, w2.window_start, w2.window_end, model=w2.models[0],
        delay=delay, session=session, progress=progress,
    )
    for extra in secondary_series(config):
        results[extra["series"]] = collect_series(
            config, extra["series"], extra["start"], extra["end"], model=extra["model"],
            delay=delay, session=session, progress=progress,
        )
    return results


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="collect-weather", description=__doc__.splitlines()[0])
    parser.add_argument("--delay", type=float, default=None)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    manifests = collect(delay=args.delay)
    for series, manifest in manifests.items():
        print(
            f"{series}: {len(manifest['files'])} files, "
            f"{manifest.get('total_rows', 0)} rows, "
            f"{manifest.get('requests_made', 0)} requests this run"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
