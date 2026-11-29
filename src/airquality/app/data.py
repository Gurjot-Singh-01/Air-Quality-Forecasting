"""Reading what the app is allowed to read.

Four files, and nothing else:

* ``data/app/final_model.json`` -- the frozen model, loaded through
  :func:`airquality.final.load_artifact`, which verifies the content checksum itself.
  This module adds the *file* checksum, because the two hashes answer different
  questions: the content hash proves the payload is the one that was evaluated, the
  file hash proves the bytes on disk are the bytes that were committed.
* ``data/app/demo_inputs.parquet`` -- the air history and the W1 weather the
  demonstration forecast is built from. Tidy, one row per observation, so a reader
  can open it in any tool without decoding a wide schema of nullable columns.
* ``data/app/evaluation_slice.parquet`` -- the bounded frozen-window slice the
  Evaluation page charts. The metrics themselves come from the published JSON.
* ``reports/final/final_evaluation.json`` -- the published evaluation, read directly.
  P8 §5 says the app may read it; nothing here recomputes a test-window statistic.

The app reads no ``data/raw``, ``data/interim`` or ``data/processed`` file, calls no
API, and needs no key. That is not a convention: :func:`committed_files` enumerates
what may be read, and a test asserts the list.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from airquality import final
from airquality.config import Config, load_config

#: The app's demonstration origin: the newest hour whose previous week the archive completes.
#:
#: 2026-11-08 19:00 IST. The archive's last reading for this station is 2026-11-08 16:30
#: UTC, but the model needs 168 continuous hours behind the origin and 12 of the last 49
#: are real gaps in the record, so the newest servable hour -- the archive's edge -- is
#: 2026-11-08 13:30 UTC. It is a fact about the data, not a choice, and every page that
#: shows a forecast states it.
DEMO_ORIGIN_UTC = pd.Timestamp("2026-11-08 13:30:00", tz="UTC")

#: The frozen evaluation window (local dates), which is **not** the app's period.
EVALUATION_WINDOW = ("2023-09-01", "2024-08-31")

#: How far back the origin selector may walk. Seven days is enough to reach a real
#: gap and watch the decline; the committed input carries 168 h of history before the
#: earliest selectable origin, so a decline inside this range is the record's, never
#: the app's own input window running out.
SELECTOR_DAYS = 7

#: The 168 hours the model's long lags and windows reach back over.
HISTORY_HOURS = 168

#: Checksums of the frozen artefact, as published in ``reports/final/`` and P8 §1.1.
#: Both are re-verified on load and shown on the Reproduce page.
ARTIFACT_CONTENT_SHA256 = (
    "ec6ec5ab988e4599e625bf918db889841e28bafdc8516775a55707fac2ffa91f"
)
ARTIFACT_FILE_SHA256 = (
    "2603b784aabd8ce54da92b87a8dbc4d9acd368ed233b82aaca4acd6d3e23d564"
)

DEMO_INPUTS_NAME = "demo_inputs.parquet"
EVALUATION_SLICE_NAME = "evaluation_slice.parquet"
PROVENANCE_NAME = "provenance.json"
ARTIFACT_NAME = final.ARTIFACT_NAME
EVALUATION_NAME = final.NUMBERS_NAME

#: The open condition from the first gate: everything the app reads stays under 5 MB.
DATA_BUDGET_BYTES = 5 * 1024 * 1024

#: The tidy columns of ``demo_inputs.parquet``. One long table rather than a wide one:
#: the air block and the weather block have different columns, and a wide frame would
#: be mostly nulls with a fragile dtype per column.
TIDY_COLUMNS = ("kind", "timestamp_utc", "name", "value", "text")

AIR_FLAGS = ("is_missing", "is_sentinel", "is_stuck", "is_out_of_range", "is_imputed")

#: The tidy ``name`` of the PM2.5 reading. The interim layer calls it ``value``; the
#: long table cannot, because a flag row's number is also a value.
AIR_VALUE_NAME = "pm25"


class AppDataError(RuntimeError):
    """A committed artefact is missing, malformed, or not the one that was published."""


@dataclass(frozen=True)
class DemoInputs:
    """The demonstration forecast's inputs, decoded from the tidy commit."""

    air: pd.DataFrame
    weather: pd.DataFrame
    origin: pd.Timestamp
    meta: dict[str, str]
    source: Path

    @property
    def first_origin(self) -> pd.Timestamp:
        return self.origin - pd.Timedelta(hours=SELECTOR_DAYS * 24)

    @property
    def air_rows(self) -> int:
        return int(len(self.air))

    def origins(self) -> pd.DatetimeIndex:
        """The origin hours the selector offers: the last seven days, inclusive."""
        return pd.date_range(self.first_origin, self.origin, freq="h")


# --------------------------------------------------------------------------
# paths and hashes
# --------------------------------------------------------------------------
def app_directory(config: Config | None = None) -> Path:
    config = config or load_config()
    return config.paths.app


def evaluation_path(config: Config | None = None) -> Path:
    config = config or load_config()
    return config.paths.reports / final.REPORT_DIR / EVALUATION_NAME


def file_sha256(path: str | Path) -> str:
    """The SHA-256 of the bytes on disk."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def committed_files(config: Config | None = None) -> list[Path]:
    """Every file the app reads. One list, so a test can hold it to that."""
    config = config or load_config()
    return [
        app_directory(config) / ARTIFACT_NAME,
        app_directory(config) / DEMO_INPUTS_NAME,
        app_directory(config) / EVALUATION_SLICE_NAME,
        app_directory(config) / PROVENANCE_NAME,
        evaluation_path(config),
    ]


def data_app_size(config: Config | None = None) -> int:
    """Total bytes under ``data/app/``, against the 5 MB budget."""
    directory = app_directory(config)
    if not directory.is_dir():
        return 0
    return sum(path.stat().st_size for path in directory.iterdir() if path.is_file())


# --------------------------------------------------------------------------
# the frozen model
# --------------------------------------------------------------------------
def load_model(config: Config | None = None, *, path: Path | None = None) -> dict[str, Any]:
    """Load the artefact and verify **both** checksums.

    ``load_artifact`` verifies the content hash stored inside the file. This adds the
    file hash, so a file that is internally consistent but is not the published file
    (a refit, an edited copy whose checksum field was recomputed) is refused too.
    """
    config = config or load_config()
    source = Path(path) if path is not None else app_directory(config) / ARTIFACT_NAME
    if not source.is_file():
        raise AppDataError(f"{source} does not exist: run `python -m airquality app-data`")
    published = file_sha256(source)
    if published != ARTIFACT_FILE_SHA256:
        raise AppDataError(
            f"{source} is not the published artefact: file sha256 {published}, "
            f"published {ARTIFACT_FILE_SHA256}"
        )
    payload = final.load_artifact(config, path=source)
    if payload.get("sha256") != ARTIFACT_CONTENT_SHA256:
        raise AppDataError(
            f"{source} carries content checksum {payload.get('sha256')}, published "
            f"{ARTIFACT_CONTENT_SHA256}"
        )
    return payload


def model_summary(payload: dict[str, Any]) -> dict[str, Any]:
    """The numbers the Overview and Reproduce pages quote about the artefact."""
    entries = payload["entries"]
    horizons = sorted(int(entry["horizon"]) for entry in entries)
    column_counts = {int(entry["horizon"]): len(entry["columns"]) for entry in entries}
    return {
        "model": payload["model"],
        "family": payload["family"],
        "tier": payload["tier"],
        "strategy": payload["strategy"],
        "feature_policy": payload["feature_policy"],
        "parameters": payload["parameters"],
        "train_start_utc": payload["train_start_utc"],
        "trained_through_utc": payload["trained_through_utc"],
        "horizons": horizons,
        "horizon_count": len(horizons),
        "columns": sorted(set(column_counts.values())),
        "per_horizon_columns": column_counts,
        "train_rows": int(sum(int(entry["train_rows"]) for entry in entries)),
        "content_sha256": payload.get("sha256"),
        "file_sha256": ARTIFACT_FILE_SHA256,
        "config_digest": payload.get("config_digest"),
        "target": payload.get("target"),
        "station": payload.get("station"),
        "purge": payload.get("purge"),
    }


def entry_columns(payload: dict[str, Any], horizon: int) -> list[str]:
    """One horizon's authoritative column order."""
    for entry in payload["entries"]:
        if int(entry["horizon"]) == int(horizon):
            return list(entry["columns"])
    raise AppDataError(f"the artefact has no h={horizon} entry")


def entry(payload: dict[str, Any], horizon: int) -> dict[str, Any]:
    for candidate in payload["entries"]:
        if int(candidate["horizon"]) == int(horizon):
            return candidate
    raise AppDataError(f"the artefact has no h={horizon} entry")


# --------------------------------------------------------------------------
# the committed inputs and slice
# --------------------------------------------------------------------------
def _read_tidy(path: Path) -> pd.DataFrame:
    frame = pd.read_parquet(path)
    missing = [name for name in TIDY_COLUMNS if name not in frame.columns]
    if missing:
        raise AppDataError(f"{path} is missing the tidy columns {missing}")
    return frame


def load_demo_inputs(config: Config | None = None) -> DemoInputs:
    """Decode ``demo_inputs.parquet`` into an air frame, a weather frame and an origin."""
    config = config or load_config()
    source = app_directory(config) / DEMO_INPUTS_NAME
    if not source.is_file():
        raise AppDataError(f"{source} does not exist: run `python -m airquality app-data`")
    tidy = _read_tidy(source)
    tidy["timestamp_utc"] = pd.to_datetime(tidy["timestamp_utc"], utc=True)

    origin_row = tidy.loc[tidy["kind"] == "origin"]
    if origin_row.empty:
        raise AppDataError(f"{source} carries no origin row")
    origin = pd.Timestamp(origin_row["timestamp_utc"].iloc[0])

    air_wide = (
        tidy.loc[tidy["kind"] == "air"]
        .pivot(index="timestamp_utc", columns="name", values="value")
        .sort_index()
    )
    if AIR_VALUE_NAME not in air_wide.columns:
        raise AppDataError(f"{source} carries no {AIR_VALUE_NAME!r} air rows")
    air = pd.DataFrame(
        {
            "timestamp_utc": pd.DatetimeIndex(air_wide.index),
            "value": air_wide[AIR_VALUE_NAME],
        }
    )
    for flag in AIR_FLAGS:
        column = (
            air_wide[flag]
            if flag in air_wide.columns
            else pd.Series(0.0, index=air_wide.index)
        )
        air[flag] = column.fillna(0.0).to_numpy(dtype="float64") > 0.5
    air = air.loc[:, ["timestamp_utc", "value", *AIR_FLAGS]].reset_index(drop=True)

    weather_wide = (
        tidy.loc[tidy["kind"] == "weather"]
        .pivot(index="timestamp_utc", columns="name", values="value")
        .sort_index()
    )
    weather = weather_wide.reset_index()
    weather = weather.loc[
        :, ["timestamp_utc", *[v for v in config.weather_variables if v in weather]]
    ]
    weather["timestamp_utc"] = pd.to_datetime(weather["timestamp_utc"], utc=True)

    meta = {
        str(row["name"]): str(row["text"])
        for _, row in tidy.loc[tidy["kind"] == "meta"].iterrows()
        if pd.notna(row.get("text"))
    }
    return DemoInputs(air=air, weather=weather, origin=origin, meta=meta, source=source)


def load_evaluation_slice(config: Config | None = None) -> pd.DataFrame:
    """The bounded frozen-window slice: h = 12 and h = 24, every scored row."""
    config = config or load_config()
    source = app_directory(config) / EVALUATION_SLICE_NAME
    if not source.is_file():
        raise AppDataError(f"{source} does not exist: run `python -m airquality app-data`")
    frame = pd.read_parquet(source)
    for column in ("origin_utc", "target_utc"):
        frame[column] = pd.to_datetime(frame[column], utc=True)
    required = ("origin_utc", "target_utc", "horizon", "y", "yhat", "persistence", "season")
    missing = [name for name in required if name not in frame.columns]
    if missing:
        raise AppDataError(f"{source} is missing {missing}")
    return frame.sort_values(["horizon", "origin_utc"]).reset_index(drop=True)


def load_evaluation(config: Config | None = None) -> dict[str, Any]:
    """The published final evaluation, as written by ``python -m airquality final``."""
    config = config or load_config()
    path = evaluation_path(config)
    if not path.is_file():
        raise AppDataError(f"{path} does not exist: the app displays published numbers only")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:  # pragma: no cover - corrupt commit
        raise AppDataError(f"{path} is not valid JSON: {error}") from error


def load_provenance(config: Config | None = None) -> dict[str, Any]:
    """The sidecar that covers every committed file, with its hash."""
    config = config or load_config()
    path = app_directory(config) / PROVENANCE_NAME
    if not path.is_file():
        raise AppDataError(f"{path} does not exist: no committed data file without an entry")
    return json.loads(path.read_text(encoding="utf-8"))


def provenance_rows(config: Config | None = None) -> pd.DataFrame:
    """The sidecar as a table, with each file's hash re-verified against disk."""
    config = config or load_config()
    provenance = load_provenance(config)
    rows: list[dict[str, Any]] = []
    for record in provenance.get("files", []):
        on_disk = config.paths.root / record["path"]
        actual = file_sha256(on_disk) if on_disk.is_file() else ""
        rows.append(
            {
                "file": Path(record["path"]).name,
                "bytes": record.get("bytes"),
                "rows": record.get("rows"),
                "licence": record.get("licence"),
                "sha256": record.get("sha256"),
                "verified": bool(actual) and actual == record.get("sha256"),
            }
        )
    return pd.DataFrame(rows)


def season_of(stamps: pd.Series | pd.DatetimeIndex, config: Config) -> np.ndarray:
    """The configured season label of each timestamp, by local month."""
    index = pd.DatetimeIndex(stamps)
    months = index.tz_convert(config.local_timezone).month.to_numpy()
    label = np.full(len(months), "other", dtype=object)
    for name, wanted in config.seasons.items():
        label[np.isin(months, list(wanted))] = name
    return label
