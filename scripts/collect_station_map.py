"""Collect the Delhi station map: one archived PM2.5 reading per station in the box.

Run with ``python scripts/collect_station_map.py``. It writes
``data/app/delhi_stations.parquet`` and appends its provenance entry, then prints a
summary (counts, band split, size, SHA-256). It never prints the API key.

How it collects
---------------
The station list is already on disk (``data/raw/xkdr/stations.json``, written by
:func:`airquality.collect_air.collect`), so nothing is re-fetched for the catalogue. Every
station inside the Delhi box is asked for **one parameter, one month**: PM2.5 in
2025-09, through :func:`airquality.collect_air.fetch_month`, which is the project's only
XKDR client and already enforces the two traps this API has -- a multi-station query
returns HTTP 200 with zero rows, and a query over the 10,000-row cap returns HTTP 200
with ``x-truncated: true``. One request per station, a politeness pause between them.

Which reading is kept
---------------------
Each station's newest reading in the month, as the brief asks. A station with no PM2.5
row in the month is **skipped and named**, not filled in.

One finding this run recorded: the archive has been **back-filled**. When the project's
layers were collected (2026-11-23) site_113 had 24 PM2.5 rows in 2025-09 and the
catalogue said its last reading was 2025-09-01; today the same month returns 702 rows
through 2025-09-30, and every station in the box that reports at all reaches the same
last hour. So the month now spans the whole of September, the map's newest reading is
2025-09-30 rather than 2025-09-01, and the provenance notes record both the month's real
last timestamp and the fact that the app's frozen inputs end at the older observation.
"""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pandas as pd

from airquality import collect_air, io
from airquality.app import artefacts, bands, data
from airquality.config import PROJECT_ROOT, Config, load_config

#: The Delhi bounding box the phase brief names. Every station inside it is collected;
#: nothing outside it is requested.
LATITUDE_RANGE = (28.4, 28.9)
LONGITUDE_RANGE = (76.8, 77.6)

#: One month, one parameter: the archive's last month of coverage.
YEAR, MONTH = 2025, 9

PARAMETER = "PM2.5"
STATIONS_CACHE = PROJECT_ROOT / "data" / "raw" / "xkdr" / collect_air.STATIONS_CACHE
ARTEFACT_NAME = "delhi_stations.parquet"

#: The artefact's columns, in order. One row per station.
COLUMNS = (
    "station_id",
    "station_name",
    "latitude",
    "longitude",
    "value_ug_m3",
    "observed_utc",
    "band_label",
    "band_colour",
)

SELECTION_RULE = (
    "every station in data/raw/xkdr/stations.json inside lat "
    f"{LATITUDE_RANGE[0]}-{LATITUDE_RANGE[1]}, lon "
    f"{LONGITUDE_RANGE[0]}-{LONGITUDE_RANGE[1]}; each station's newest PM2.5 reading in "
    f"{YEAR}-{MONTH:02d}; stations with no PM2.5 row in the month are named as skipped "
    "and not written"
)


def station_catalogue(path: Path = STATIONS_CACHE) -> dict[str, dict[str, Any]]:
    """The cached ``/v1/stations`` index: ``station_id -> metadata``."""
    if not path.is_file():
        raise FileNotFoundError(
            f"{path} does not exist: run `python -m airquality collect-air` first, so the "
            "station list is read from the source rather than typed"
        )
    payload = json.loads(path.read_text(encoding="utf-8"))
    return dict(payload["stations"])


def in_box(metadata: dict[str, Any]) -> bool:
    """Is this station inside the Delhi box the brief names?"""
    latitude = metadata.get("latitude")
    longitude = metadata.get("longitude")
    if latitude is None or longitude is None:
        return False
    return (
        LATITUDE_RANGE[0] <= float(latitude) <= LATITUDE_RANGE[1]
        and LONGITUDE_RANGE[0] <= float(longitude) <= LONGITUDE_RANGE[1]
    )


def selected(catalogue: dict[str, dict[str, Any]]) -> list[tuple[str, dict[str, Any]]]:
    """The stations to ask for, sorted by id so two runs request the same order."""
    chosen = [(station_id, meta) for station_id, meta in catalogue.items() if in_box(meta)]
    return sorted(chosen, key=lambda item: item[0])


def newest_reading(frame: pd.DataFrame) -> pd.Series | None:
    """The station's newest finite reading in the month, or ``None``.

    ``collected_at`` arrives as **naive IST**; :func:`airquality.io.to_utc` is the only
    place allowed to interpret it, and it demands the source zone explicitly.
    """
    if frame.empty:
        return None
    usable = frame.assign(
        observed_utc=io.to_utc(frame, "collected_at"),
        value_ug_m3=pd.to_numeric(frame["value"], errors="coerce"),
    )
    usable = usable.loc[usable["value_ug_m3"].notna()]
    if usable.empty:
        return None
    return usable.sort_values("observed_utc").iloc[-1]


def collect(
    config: Config | None = None,
    *,
    api_key_value: str | None = None,
    pause: float | None = None,
    session: Any = None,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Request every station in the box and build the one-row-per-station frame.

    Returns the frame and the facts the report and the provenance entry need: how many
    stations were requested, how many returned a reading, which were skipped, the
    archive's own newest timestamp in the month, and the band counts.
    """
    config = config or load_config()
    key = api_key_value or io.api_key()
    delay = float(config.api.get("request_delay_seconds", 0.0) if pause is None else pause)

    chosen = selected(station_catalogue())
    rows: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []
    archive_last: pd.Timestamp | None = None

    for index, (station_id, metadata) in enumerate(chosen):
        frame, record = collect_air.fetch_month(
            config, station_id, PARAMETER, YEAR, MONTH, api_key_value=key, session=session
        )
        if not frame.empty:
            month_last = io.to_utc(frame, "collected_at").max()
            if archive_last is None or month_last > archive_last:
                archive_last = month_last
        latest = newest_reading(frame)
        if latest is None:
            skipped.append(
                {
                    "station_id": station_id,
                    "station_name": str(metadata.get("station_name") or ""),
                    "reason": (
                        f"the source returned no {PARAMETER} rows for the month"
                        if int(record["rows"]) == 0
                        else f"the month's {PARAMETER} rows carry no finite value"
                    ),
                }
            )
        else:
            label, colour, _lower, _upper = bands.band(float(latest["value_ug_m3"]))
            rows.append(
                {
                    "station_id": station_id,
                    "station_name": str(metadata.get("station_name") or station_id),
                    "latitude": float(metadata["latitude"]),
                    "longitude": float(metadata["longitude"]),
                    "value_ug_m3": float(latest["value_ug_m3"]),
                    "observed_utc": pd.Timestamp(latest["observed_utc"]),
                    "band_label": label,
                    "band_colour": colour,
                }
            )
        if index + 1 < len(chosen) and delay > 0:
            time.sleep(delay)

    frame = pd.DataFrame(rows, columns=list(COLUMNS))
    if frame.empty:
        raise artefacts.ArtefactError("no station in the box returned a usable reading")
    for column in ("latitude", "longitude", "value_ug_m3"):
        frame[column] = frame[column].astype("float64")
    frame["observed_utc"] = pd.to_datetime(frame["observed_utc"], utc=True)
    frame = frame.sort_values("station_id").reset_index(drop=True)

    counts = frame["band_label"].value_counts()
    facts = {
        "requested": len(chosen),
        "returned": int(len(frame)),
        "skipped": skipped,
        "archive_last": None if archive_last is None else pd.Timestamp(archive_last).isoformat(),
        "newest": pd.Timestamp(frame["observed_utc"].max()).isoformat(),
        "oldest": pd.Timestamp(frame["observed_utc"].min()).isoformat(),
        "band_counts": {item.label: int(counts.get(item.label, 0)) for item in bands.band_strip()},
    }
    return frame, facts


def write(
    frame: pd.DataFrame, facts: dict[str, Any], config: Config
) -> tuple[Path, dict[str, Any]]:
    """Write the Parquet artefact and append its provenance entry."""
    directory = data.app_directory(config)
    directory.mkdir(parents=True, exist_ok=True)
    path = io.write_parquet(frame, directory / ARTEFACT_NAME, overwrite=True)

    provenance_path = directory / data.PROVENANCE_NAME
    payload = json.loads(provenance_path.read_text(encoding="utf-8"))
    skipped = facts["skipped"]
    notes = [
        f"stations requested: {facts['requested']}; returned a reading: {facts['returned']}; "
        f"skipped: {len(skipped)}",
        "band counts: "
        + ", ".join(f"{label} {count}" for label, count in facts["band_counts"].items()),
        f"reading timestamps {facts['oldest']} -> {facts['newest']} "
        "(each station's newest reading in the month)",
        f"the archive's newest timestamp in {YEAR}-{MONTH:02d} on this run: "
        f"{facts['archive_last']}",
        "the archive has been back-filled since the project's layers were collected: the "
        "catalogue still says 2025-09-01, the frozen app inputs end at "
        f"{data.DEMO_ORIGIN_UTC.isoformat()}, and this month now carries rows through "
        f"{facts['archive_last']}",
    ]
    if skipped:
        notes.append(
            "skipped: " + "; ".join(f"{item['station_id']} ({item['reason']})" for item in skipped)
        )
    entry = artefacts._entry(  # noqa: SLF001 - the one shape provenance entries have
        path,
        relative=path.relative_to(config.paths.root).as_posix(),
        description=(
            "The Delhi station map: one archived PM2.5 reading per station inside the "
            f"Delhi box, with its CPCB band label and colour ({facts['returned']} stations)."
        ),
        sources=[{"name": "air", "url": artefacts.XKDR_URL}],
        licence=artefacts.LICENCE,
        produced_by="python scripts/collect_station_map.py",
        rows=int(len(frame)),
        selection_rule=SELECTION_RULE,
        retrieved=datetime.now(UTC).isoformat(timespec="seconds"),
        notes=notes,
    )

    payload["files"] = [
        record for record in payload["files"] if record["path"] != entry["path"]
    ] + [entry]
    payload["budget"]["total_bytes"] = data.data_app_size(config)
    if payload["budget"]["total_bytes"] > payload["budget"]["limit_bytes"]:
        raise artefacts.ArtefactError(
            f"data/app/ is {payload['budget']['total_bytes']} bytes, over the "
            f"{payload['budget']['limit_bytes']} byte budget"
        )
    payload["written_at"] = datetime.now(UTC).isoformat(timespec="seconds")
    provenance_path.write_text(
        json.dumps(payload, indent=1, sort_keys=True, ensure_ascii=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return path, entry


def main() -> int:
    config = load_config()
    frame, facts = collect(config)
    path, entry = write(frame, facts, config)
    summary = {
        "artefact": path.relative_to(config.paths.root).as_posix(),
        "rows": int(len(frame)),
        "bytes": entry["bytes"],
        "sha256": entry["sha256"],
        "stations_requested": facts["requested"],
        "stations_returned": facts["returned"],
        "stations_skipped": len(facts["skipped"]),
        "skipped": [item["station_id"] for item in facts["skipped"]],
        "band_counts": facts["band_counts"],
        "oldest_reading": facts["oldest"],
        "newest_reading": facts["newest"],
        "archive_newest_in_month": facts["archive_last"],
        "data_app_bytes": data.data_app_size(config),
    }
    print(json.dumps(summary, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
