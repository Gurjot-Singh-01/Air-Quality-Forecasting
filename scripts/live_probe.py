"""M1 spike: can an hourly PM2.5 feed be reached at run time?

A measurement, not a build: it reuses ``collect_openaq`` (name-matched, never by id) and
``collect_air.fetch_month``, and asks Open-Meteo's forecast API because tier W1 — reanalysis —
cannot exist for the current hour. The key is read from ``.env`` and never printed. Nothing is
written. Run ``.venv\\Scripts\\python.exe scripts/live_probe.py``.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pandas as pd

from airquality import io
from airquality.collect_air import fetch_month
from airquality.collect_openaq import (
    DELHI_BBOX,
    fetch_sensor_measurements,
    find_locations,
    pm25_sensors,
)
from airquality.config import load_config

HOURS = 48
PASS_HOURS = 36
PASS_AGE_HOURS = 3
WEATHER_URL = "https://api.open-meteo.com/v1/forecast"


def summarise(label: str, stamps: pd.Series, end: pd.Timestamp) -> dict[str, object]:
    """Rows, newest timestamp, age, gaps and continuity over the 48-hour window."""
    aware = pd.DatetimeIndex(pd.to_datetime(stamps, utc=True).dropna())
    expected = pd.date_range(end=end, periods=HOURS, freq="h", tz="UTC")
    present = pd.DatetimeIndex(sorted(set(aware.floor("h")))).intersection(expected)
    newest = present.max() if len(present) else None
    age = (end - newest).total_seconds() / 3600 if newest is not None else None
    return {
        "source": label,
        "rows": int(stamps.dropna().shape[0]),
        "hours": int(len(present)),
        "gaps": int(HOURS - len(present)),
        "continuous": bool(len(present) == HOURS),
        "newest": None if newest is None else str(newest),
        "age": None if age is None else round(age, 2),
    }


def probe_xkdr(config, start: pd.Timestamp, end: pd.Timestamp) -> dict[str, object]:
    key = io.api_key()  # from .env; never printed
    months = sorted({(start.year, start.month), (end.year, end.month)})
    frames = []
    for year, month in months:
        frame, _ = fetch_month(
            config,
            config.station_primary.station_id,
            config.target_parameter,
            year,
            month,
            api_key_value=key,
            start=start.date(),
            end=end.date(),
        )
        frames.append(frame)
    raw = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
    if raw.empty:
        return summarise("XKDR", pd.Series(dtype="datetime64[ns, UTC]"), end)
    utc = io.to_utc(raw, "collected_at")
    inside = utc[(utc >= start) & (utc <= end) & raw["value"].notna()]
    return summarise("XKDR", inside, end)


def probe_openaq(config, start: pd.Timestamp, end: pd.Timestamp) -> dict[str, object]:
    locations = find_locations(config, bbox=DELHI_BBOX)
    fragment = config.station_primary.name.split(",")[0].strip().lower()
    matches = [loc for loc in locations if fragment in str(loc.get("name", "")).lower()]
    sensors: list[int] = []
    for location in matches:
        for sensor in pm25_sensors(location):
            if sensor not in sensors:
                sensors.append(sensor)
    print(f"  OpenAQ locations in box: {len(locations)}; named like {fragment!r}: "
          f"{len(matches)}; PM2.5 sensors: {len(sensors)}")
    frames = []
    for sensor in sensors:
        frame = fetch_sensor_measurements(sensor, start.date(), end.date(), config=config)
        frames.append(frame)
        when = pd.to_datetime(frame["datetime"], utc=True)
        inside = when[(when >= start) & (when <= end) & frame["value"].notna()]
        part = summarise(f"sensor {sensor}", inside, end)
        print(f"  sensor {sensor}: rows {part['rows']}, hours {part['hours']}, "
              f"gaps {part['gaps']}, newest {part['newest']}")
    if not frames:
        return summarise("OpenAQ", pd.Series(dtype="datetime64[ns, UTC]"), end)
    raw = pd.concat(frames, ignore_index=True)
    when = pd.to_datetime(raw["datetime"], utc=True)
    inside = when[(when >= start) & (when <= end) & raw["value"].notna()]
    return summarise("OpenAQ", inside, end)


def probe_weather(config, now: pd.Timestamp) -> None:
    payload, _ = io.request_json(
        WEATHER_URL,
        params={
            "latitude": config.weather_grid[0],
            "longitude": config.weather_grid[1],
            "hourly": ",".join(config.weather_variables),
            "timezone": "UTC",
            "past_days": 1,
            "forecast_days": 1,
        },
    )
    hourly = payload.get("hourly") or {}
    times = pd.to_datetime(hourly.get("time") or [], utc=True)
    print("\n## Weather — Open-Meteo forecast API (not the reanalysis archive)\n"
          f"  hourly timestamps: {len(times)}  first: {times.min()}  last: {times.max()}")
    hour = now.floor("h")
    print(f"  current UTC hour {hour} present: {bool((times == hour).any())}")
    for variable in config.weather_variables:
        column = pd.Series(hourly.get(variable), dtype="float64") if variable in hourly else None
        if column is None:
            print(f"  {variable}: MISSING from the response")
        else:
            print(f"  {variable}: present, {int(column.notna().sum())}/{len(column)} non-null")


def main() -> int:
    config = load_config()
    end = pd.Timestamp(datetime.now(UTC)).floor("h")
    start = end - pd.Timedelta(hours=HOURS - 1)
    print(f"## PM2.5 window: {start} -> {end} UTC ({HOURS} hours), station "
          f"{config.station_primary.station_id} ({config.station_primary.name})")

    rows = [probe_openaq(config, start, end), probe_xkdr(config, start, end)]
    print("\n## Measurements")
    print("| source | rows | hours | gaps | continuous | newest | age (h) |")
    print("|---|---|---|---|---|---|---|")
    for row in rows:
        print(f"| {row['source']} | {row['rows']} | {row['hours']} | {row['gaps']} | "
              f"{row['continuous']} | {row['newest']} | {row['age']} |")

    best = [row for row in rows if row["hours"] >= PASS_HOURS
            and row["age"] is not None and row["age"] < PASS_AGE_HOURS]
    print(f"\nVERDICT: {'PASS' if best else 'FAIL'} "
          f"(need >= {PASS_HOURS}/{HOURS} hours and newest < {PASS_AGE_HOURS} h)")

    probe_weather(config, end)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
