"""Independent cross-checks: XKDR against OpenAQ and against the Vonter archive.

OpenAQ and Vonter are **independent re-derivations of the same CPCB feed**. They
are never training inputs, so their licences (per-location for OpenAQ, ODbL
share-alike for Vonter) cannot reach a committed artefact. What *is* committed is
the **aggregate statistics**: how many hours were paired, how closely the sources
agree, and whether there is a systematic offset. No OpenAQ or Vonter row is
redistributed.

Three things this module learned the hard way, all of them now in the code:

* **The two datasets do not share station ids.** Vonter's ``site_115`` is
  "Shadipur Delhi CPCB" while XKDR's ``site_115`` is NSIT Dwarka. Matching by id
  compared two different stations and reported the primary as absent. Everything
  here matches on the **name**.
* **OpenAQ pages at 1000 rows** and reports this station every 15 minutes, so a
  naive fetch keeps only the first page. The client paginates.
* **OpenAQ's Shadipur coverage is sparse and effectively ends around 2022**, so the
  comparison window is chosen where the two sources actually overlap, and that
  window is a named constant with the evidence beside it.
"""

from __future__ import annotations

import os
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pandas as pd

from airquality import io
from airquality.config import Config, load_config

PHASE = "P2"

#: OpenAQ v3 parameter id for PM2.5. Kept as a named constant, not a literal.
PM25_PARAMETER_ID = 2

PAGE_LIMIT = 1000
MAX_PAGES_PER_WINDOW = 12

VONTER_PATH = Path("_probe") / "cpcb-aqi.csv.gz"

DELHI_BBOX = (76.80, 28.40, 77.40, 28.90)

#: The comparison window is **not** guessed. It is read from each sensor's own
#: metadata (`/v3/sensors/{id}` → `datetimeFirst`/`datetimeLast`). Probing sample
#: days instead produced a false negative: OpenAQ's Shadipur PM2.5 sensor 14959
#: covers 2018-03-09 → 2022-10-31 only, so any 2024 window reports zero overlap and
#: would look like a source failure rather than a coverage boundary.


# --------------------------------------------------------------------------
# OpenAQ client
# --------------------------------------------------------------------------
def openaq_headers(api_key_value: str) -> dict[str, str]:
    """OpenAQ v3 authenticates with ``X-API-Key``, not a bearer token."""
    return {"X-API-Key": api_key_value, "Accept": "application/json"}


def openaq_key(config: Config | None = None) -> str:
    config = config or load_config()
    name = str(config.api["openaq_key_env"])
    value = os.environ.get(name, "").strip()
    if not value:
        raise io.FetchError(f"{name} is not set; the OpenAQ cross-check cannot run")
    return value


def find_locations(config: Config, *, bbox: tuple[float, float, float, float],
                   limit: int = 200) -> list[dict[str, Any]]:
    """PM2.5 locations inside a bounding box, from ``/locations``."""
    key = openaq_key(config)
    url = config.openaq_base_url + str(config.raw["data"]["openaq"]["locations_path"])
    response = io.request(
        url,
        params={
            "bbox": ",".join(f"{value}" for value in bbox),
            "parameters_id": PM25_PARAMETER_ID,
            "limit": limit,
        },
        extra_headers=openaq_headers(key),
    )
    payload = response.json()
    return payload.get("results", [])


def pm25_sensors(location: dict[str, Any]) -> list[int]:
    """Sensor ids on a location that measure PM2.5."""
    sensors = []
    for sensor in location.get("sensors", []) or []:
        parameter = sensor.get("parameter") or {}
        named_pm25 = str(parameter.get("name", "")).lower() == "pm25"
        if parameter.get("id") == PM25_PARAMETER_ID or named_pm25:
            sensors.append(int(sensor["id"]))
    return sensors


def sensor_span(config: Config, sensor_id: int) -> tuple[date, date] | None:
    """The date range a sensor actually covers, from its own metadata."""
    key = openaq_key(config)
    url = f"{config.openaq_base_url}/sensors/{sensor_id}"
    response = io.request(url, extra_headers=openaq_headers(key))
    results = response.json().get("results") or []
    if not results:
        return None
    first = (results[0].get("datetimeFirst") or {}).get("utc")
    last = (results[0].get("datetimeLast") or {}).get("utc")
    if not first or not last:
        return None
    return pd.Timestamp(first).date(), pd.Timestamp(last).date()


def _stamp(value: Any) -> pd.Timestamp:
    stamp = pd.Timestamp(value)
    return stamp.tz_localize("UTC") if stamp.tzinfo is None else stamp.tz_convert("UTC")


def fetch_sensor_measurements(
    sensor_id: int,
    start: date,
    end: date,
    *,
    config: Config | None = None,
    api_key_value: str | None = None,
) -> pd.DataFrame:
    """Measurements for one OpenAQ sensor between two dates, all pages included.

    The endpoint caps a page at 1000 rows. This station reports every 15 minutes, so
    a single month is ~2,900 records: without pagination the comparison would
    silently use only the first page and under-report the overlap.
    """
    config = config or load_config()
    key = api_key_value or openaq_key(config)
    path = str(config.raw["data"]["openaq"]["measurements_path"]).format(sensor_id=sensor_id)
    url = config.openaq_base_url + path
    rows: list[dict[str, Any]] = []
    cursor = start
    while cursor <= end:
        window_end = min(end, cursor + timedelta(days=29))
        page = 1
        while page <= MAX_PAGES_PER_WINDOW:
            response = io.request(
                url,
                params={
                    "datetime_from": f"{cursor.isoformat()}T00:00:00Z",
                    "datetime_to": f"{window_end.isoformat()}T23:59:59Z",
                    "limit": PAGE_LIMIT,
                    "page": page,
                },
                extra_headers=openaq_headers(key),
            )
            payload = response.json()
            results = payload.get("results") or []
            for record in results:
                period = record.get("period") or {}
                stamp = (period.get("datetimeFrom") or {}).get("utc")
                if stamp is None:
                    continue
                rows.append(
                    {
                        "datetime": _stamp(stamp),
                        "value": record.get("value"),
                        "unit": (record.get("parameter") or {}).get("units", "ug/m3"),
                    }
                )
            if len(results) < PAGE_LIMIT:
                break
            page += 1
        cursor = window_end + timedelta(days=1)
    return pd.DataFrame(rows, columns=["datetime", "value", "unit"])


# --------------------------------------------------------------------------
# comparisons
# --------------------------------------------------------------------------
def _hourly(frame: pd.DataFrame, column: str, label: str) -> pd.DataFrame:
    """Mean per UTC hour, which is the only grain both sources share."""
    hours = pd.to_datetime(frame[column]).dt.floor("h")
    grouped = (
        frame.assign(hour=hours)
        .dropna(subset=["value"])
        .groupby("hour", as_index=False)["value"]
        .mean()
        .rename(columns={"value": label})
    )
    return grouped


def compare_with_xkdr(air: pd.DataFrame, openaq: pd.DataFrame) -> dict[str, Any]:
    """Join on UTC hour and report agreement.

    ``air`` carries naive IST ``collected_at``. It is converted here on purpose: a
    5.5-hour misalignment would look like total disagreement and be blamed on the
    source. OpenAQ reports every 15 minutes, so both sides are averaged to the hour
    first; pairing a 15-minute row with an hourly row directly would duplicate rows.
    """
    if air.empty or openaq.empty:
        return {"paired_hours": 0, "reason": "one of the two series is empty"}
    left = air.copy()
    if "utc" not in left.columns:
        left["utc"] = io.to_utc(left, "collected_at")
    left_hourly = _hourly(left.rename(columns={"utc": "when"}), "when", "value_xkdr")
    right_hourly = _hourly(openaq, "datetime", "value_openaq")
    merged = left_hourly.merge(right_hourly, on="hour", how="inner")
    merged = merged.dropna(subset=["value_xkdr", "value_openaq"])
    if merged.empty:
        return {"paired_hours": 0, "reason": "no overlapping hours"}
    difference = merged["value_xkdr"] - merged["value_openaq"]
    return {
        "paired_hours": int(len(merged)),
        "median_abs_diff": float(difference.abs().median()),
        "mean_diff": float(difference.mean()),
        "p90_abs_diff": float(difference.abs().quantile(0.90)),
        "spearman": float(merged["value_xkdr"].corr(merged["value_openaq"], method="spearman")),
        "first": merged["hour"].min().isoformat(),
        "last": merged["hour"].max().isoformat(),
    }


def vonter_comparison(air: pd.DataFrame, station_name: str,
                      path: Path = VONTER_PATH) -> dict[str, Any]:
    """Rank agreement between XKDR PM2.5 and the Vonter **AQI** series.

    AQI is a piecewise-linear index of the same concentration, so only a rank
    correlation and the sign of the difference are interpretable. The absolute
    difference is reported because a reader will ask, not because it is a
    like-for-like number.
    """
    if not path.is_file():
        return {"paired_hours": 0, "reason": "the local Vonter file is absent"}
    frame = pd.read_csv(
        path,
        usecols=lambda name: name in {"Station ID", "Station Name", "Date"} or ":" in name,
    )
    fragment = station_name.split(",")[0].strip()
    frame = frame[frame["Station Name"].str.contains(fragment, case=False, na=False)].copy()
    if frame.empty:
        return {"paired_hours": 0, "reason": f"no Vonter station named like {fragment!r}"}
    vonter_ids = sorted({str(value) for value in frame["Station ID"].unique()})

    hour_columns = [name for name in frame.columns if ":" in name]
    long = frame.melt(id_vars=["Date"], value_vars=hour_columns, var_name="hour", value_name="aqi")
    long["hour"] = pd.to_timedelta(long["hour"].str.slice(0, 2).astype(int), unit="h")
    long["utc"] = (
        (pd.to_datetime(long["Date"]) + long["hour"])
        .dt.tz_localize("Asia/Kolkata")
        .dt.tz_convert("UTC")
    )
    long = long.dropna(subset=["aqi"])[["utc", "aqi"]]

    left = air.copy()
    if "utc" not in left.columns:
        left["utc"] = io.to_utc(left, "collected_at")
    merged = _hourly(left.rename(columns={"utc": "when"}), "when", "value").merge(
        long.assign(hour=long["utc"].dt.floor("h")).rename(columns={"aqi": "aqi_hourly"}),
        on="hour",
        how="inner",
    )
    merged = merged.dropna(subset=["value", "aqi_hourly"])
    if merged.empty:
        return {"paired_hours": 0, "reason": "no overlapping hours"}
    return {
        "paired_hours": int(len(merged)),
        "spearman": float(merged["value"].corr(merged["aqi_hourly"], method="spearman")),
        "median_abs_diff_aqi_vs_ugm3": float(
            (merged["value"] - merged["aqi_hourly"]).abs().median()
        ),
        "first": merged["hour"].min().isoformat(),
        "last": merged["hour"].max().isoformat(),
        "vonter_ids": vonter_ids,
    }


# --------------------------------------------------------------------------
# the report
# --------------------------------------------------------------------------
def xkdr_primary_frame(config: Config) -> pd.DataFrame:
    root = config.paths.raw / "xkdr" / config.station_primary.station_id / config.target_parameter
    files = sorted(root.rglob("*.parquet"))
    if not files:
        return pd.DataFrame(columns=["collected_at", "value"])
    return pd.concat([io.read_parquet(path) for path in files], ignore_index=True)


def build_report(config: Config) -> str:
    station_id = config.station_primary.station_id
    air = xkdr_primary_frame(config)

    lines = [
        "# Cross-source checks",
        "",
        "Generated by `python -m airquality collect-openaq`. Both checks are reported as "
        "**aggregate statistics only**: no OpenAQ or Vonter row is redistributed, because "
        "OpenAQ locations carry their own licences and Vonter is ODbL share-alike.",
        "",
        f"Reference series: XKDR {config.target_parameter} at `{station_id}`, "
        f"{len(air):,} raw hourly rows.",
        "",
        "## 1. XKDR vs the Vonter CPCB archive",
        "",
        "The stronger check: Vonter is an independent re-derivation of the same CPCB feed. "
        "The local file is an **AQI** series, so only rank agreement is a like-for-like "
        "measure; the absolute difference is shown because it is still informative about "
        "scale.",
        "",
    ]
    vonter = vonter_comparison(air, config.station_primary.name)
    if vonter.get("paired_hours"):
        lines += [
            f"Matched by name to Vonter station(s) {vonter['vonter_ids']} — the ids are "
            "not XKDR's, so an id join would compare the wrong station.",
            "",
            "| Paired hours | Spearman rank | Median abs diff (µg/m³ vs AQI) | Overlap |",
            "|---|---|---|---|",
            f"| {vonter['paired_hours']:,} | {vonter['spearman']:.4f} | "
            f"{vonter['median_abs_diff_aqi_vs_ugm3']:.1f} | {vonter['first']} → {vonter['last']} |",
            "",
            "A high rank correlation means the two pipelines agree about *when* pollution rose "
            "and fell. The absolute difference is large because AQI is a piecewise-linear "
            "index, not a concentration; it is not a disagreement about µg/m³.",
            "",
        ]
    else:
        lines += [f"**No paired hours.** {vonter.get('reason', 'unknown reason')}.", ""]

    lines += [
        "## 2. XKDR vs OpenAQ",
        "",
        f"OpenAQ locations within the Delhi box {DELHI_BBOX}, filtered to PM2.5, matched to "
        f"`{station_id}` by station name.",
        "",
    ]
    try:
        locations = find_locations(config, bbox=DELHI_BBOX)
        matches = [
            location for location in locations
            if "shadipur" in str(location.get("name", "")).lower()
        ]
        lines += [f"* Locations returned for the box: **{len(locations)}**.",
                  f"* Locations matching \"shadipur\" by name: **{len(matches)}**."]
        if not matches:
            lines += [
                "",
                "**Match rate of zero.** OpenAQ's Delhi coverage does not contain a Shadipur "
                "station under that name, so no paired comparison is possible. Reported as the "
                "result rather than worked around: matching on a guessed name would be worse "
                "than no match.",
                "",
            ]
        else:
            sensor_ids = []
            for location in matches:
                for sensor_id in pm25_sensors(location):
                    if sensor_id not in sensor_ids:
                        sensor_ids.append(sensor_id)
            lines += [f"* PM2.5 sensors matched: **{len(sensor_ids)}**.", ""]
            lines += ["| Sensor | OpenAQ coverage | Rows retrieved |", "|---|---|---|"]
            frames = []
            for sensor_id in sensor_ids:
                span = sensor_span(config, sensor_id)
                if span is None:
                    lines.append(f"| {sensor_id} | no metadata range | 0 |")
                    continue
                start, end = span
                frame = fetch_sensor_measurements(sensor_id, start, end, config=config)
                frames.append(frame)
                lines.append(f"| {sensor_id} | {start} → {end} | {len(frame):,} |")
            openaq = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
            lines += [""]
            result = compare_with_xkdr(air, openaq)
            if result.get("paired_hours"):
                lines += [
                    "",
                    "| Paired hours | Spearman | Median abs diff (µg/m³) | Mean diff | "
                    "Overlap |",
                    "|---|---|---|---|---|",
                    f"| {result['paired_hours']:,} | {result['spearman']:.4f} | "
                    f"{result['median_abs_diff']:.2f} | {result['mean_diff']:.2f} | "
                    f"{result['xkdr_first'] if 'xkdr_first' in result else result['first']} → "
                    f"{result['last']} |",
                    "",
                    "Both sides are averaged to the UTC hour before pairing: OpenAQ reports "
                    "every 15 minutes and XKDR hourly, so comparing rows directly would "
                    "duplicate rather than pair them.",
                    "",
                ]
            else:
                lines += ["", f"**No paired hours.** {result.get('reason', '')}", ""]
    except Exception as exc:  # noqa: BLE001 - an unreachable API is a reported fact
        lines += ["", f"**The OpenAQ check could not run:** {type(exc).__name__}: {exc}", ""]

    lines += [
        "## 3. CPCB's own published monthly tables",
        "",
        "Deferred. CPCB publishes monthly PM2.5 tables as HTML/PDF per station, with no "
        "machine-readable endpoint; locating them reliably is a P3-scale task and would eat "
        "this phase. Recorded as deferred with the reason rather than silently skipped.",
        "",
    ]
    return "\n".join(lines)


def run(config: Config | None = None, *, output: Path | None = None) -> Path:
    config = config or load_config()
    report_dir = Path(output) if output else config.paths.reports / "audit"
    report_dir.mkdir(parents=True, exist_ok=True)
    target = report_dir / "cross_checks.md"
    target.write_text(build_report(config), encoding="utf-8")
    return target


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="collect-openaq", description=__doc__.splitlines()[0])
    parser.parse_args(argv)
    target = run()
    print(f"wrote {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
