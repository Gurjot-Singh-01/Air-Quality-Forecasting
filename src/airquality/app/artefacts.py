"""The build step behind ``data/app/``: what was committed, and how.

Run with ``python -m airquality app-data``. It is **not** part of the app: the app reads
the committed files and never runs this. Four things are produced, three of them new:

``demo_inputs.parquet``
    The inputs for the demonstration forecast, as a tidy long table: 337 hourly air
    rows (the origin plus the 168 hours its lags reach back over, plus six further days
    so the seven-day origin selector never runs out of input), the W1 reanalysis weather
    those hours map onto, and the origin itself. The air rows are the cleaned layer; the
    weather is the cleaned reanalysis layer, which now runs past the origin; any hour the
    interim layer cannot serve is filled from the Open-Meteo archive and recorded in the
    sidecar, because a forecast that quietly inherited a missing input would be the thing
    this project spends its time preventing.

``evaluation_slice.parquet``
    The bounded slice the Evaluation page charts: **every scored row of the frozen
    window at h = 12 and h = 24**, with the artefact's prediction, the persistence
    reference, the observation, the origin, the target hour and the season.

    This is the one place P8 touches the frozen window, and it touches it the way P7
    did: through :func:`airquality.guard.final_test_frame`, predicting with the
    *committed artefact* and fitting nothing. It computes no new metric and changes no
    published one -- the slice is a display sample, and its row counts and MAE are
    checked against the published report at build time and again in the test suite. A
    mismatch fails the build rather than shipping a chart that disagrees with the table
    beside it.

``provenance.json``
    One entry per committed file: source, licence, retrieval date, selection rule where
    one applies, row count and SHA-256. §5's rule is that no committed data file may
    exist without one, so :func:`run` refuses to finish if its own list is incomplete.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from airquality import (
    benchmark,
    clean,
    collect_weather,
    features,
    final,
    guard,
    io,
    models,
    tuning,
)
from airquality.app import data
from airquality.config import Config, load_config

PHASE = "P8"

#: The horizons the slice carries. The two headline horizons of the final report; the
#: other 22 live in ``reports/final/final_evaluation.json``, which the page also reads.
SLICE_HORIZONS = (12, 24)

#: The published numbers the slice must reproduce. A display sample that disagrees with
#: the report beside it is worse than no sample, so these are asserted, not hoped for.
EXPECTED_SLICE = {12: {"rows": 6617, "mae": 41.267}, 24: {"rows": 6586, "mae": 42.706}}

#: Days of air input committed beyond what the lags need, so the seven-day selector
#: always has a complete previous week *inside the file*.
SELECTOR_PADDING_DAYS = data.SELECTOR_DAYS

XKDR_URL = "https://airquality.xkdr.org"
OPEN_METEO_URL = "https://archive-api.open-meteo.com/v1/archive"
LICENCE = "CC BY 4.0"
XKDR_ATTRIBUTION = (
    "India Air Quality Database, XKDR Forum, together with the sources, the Central "
    "Pollution Control Board's Continuous Ambient Air Quality Monitoring network and "
    "the US Department of State via AirNow."
)
OPEN_METEO_ATTRIBUTION = "Open-Meteo.com (ERA5 reanalysis), CC BY 4.0."


class ArtefactError(RuntimeError):
    """The committed artefacts do not describe what the app is going to claim."""


# --------------------------------------------------------------------------
# demo inputs
# --------------------------------------------------------------------------
def air_window(
    config: Config, origin: pd.Timestamp | None = None
) -> tuple[pd.Timestamp, pd.Timestamp]:
    """``[start, end]`` of the air rows committed for the demo forecast, inclusive."""
    origin = pd.Timestamp(origin) if origin is not None else data.DEMO_ORIGIN_UTC
    start = origin - pd.Timedelta(
        hours=data.HISTORY_HOURS + SELECTOR_PADDING_DAYS * 24
    )
    return start, origin


def _weather_for_hours(
    config: Config, hours: pd.DatetimeIndex
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """The reanalysis rows for these weather hours, fetched only where interim is absent."""
    needed = pd.DatetimeIndex(sorted(set(pd.DatetimeIndex(hours))))
    interim = clean.read_interim_weather(config, features.REANALYSIS_SERIES)
    interim = interim.set_index(features.AIR_COLUMN).sort_index()
    variables = [name for name in config.weather_variables if name in interim.columns]
    present = interim.loc[interim.index.isin(needed)]
    present = present.loc[~present["is_missing"].astype(bool)]
    absent = needed.difference(pd.DatetimeIndex(present.index))

    fill = pd.DataFrame(index=pd.DatetimeIndex([]), columns=variables, dtype="float64")
    record: dict[str, Any] = {
        "filled_hours": 0,
        "filled_range": None,
        "interim_hours": int(len(present)),
    }
    if len(absent):
        start, end = absent.min().date(), absent.max().date()
        # ``fetch_window`` rather than ``fetch_reanalysis``: the record it returns is
        # what the sidecar needs (endpoint, query, retrieval time), and a single-day
        # request does not need the year-chunking wrapper.
        fetched, fetched_record = collect_weather.fetch_window(
            config, collect_weather.REANALYSIS_SERIES, start, end
        )
        fetched = fetched.set_index("time").sort_index()
        fetched = fetched.loc[fetched.index.isin(absent), variables]
        fill = fetched.astype("float64")
        record.update(
            {
                "filled_hours": int(len(fill)),
                "filled_range": [start.isoformat(), end.isoformat()],
                "filled_source": fetched_record.get("endpoint"),
                "filled_retrieved_at": fetched_record.get("retrieved_at"),
                "filled_query": fetched_record.get("query"),
            }
        )

    block = pd.concat([present.loc[:, variables].astype("float64"), fill]).sort_index()
    block = block.loc[~block.index.duplicated(keep="first")]
    block = block.loc[block.index.isin(needed)]
    if len(block) != len(needed):
        missing = needed.difference(pd.DatetimeIndex(block.index))
        raise ArtefactError(
            f"weather is still missing for {len(missing)} hour(s): "
            f"{list(missing[:3])}"
        )
    block = block.reset_index().rename(columns={"index": features.AIR_COLUMN})
    return block, record


def demo_inputs_frame(config: Config) -> tuple[pd.DataFrame, dict[str, Any]]:
    """The tidy long table the app reads, plus the facts its sidecar records."""
    origin = data.DEMO_ORIGIN_UTC
    start, end = air_window(config, origin)
    air = clean.read_interim_series(
        config, config.station_primary.station_id, config.target_parameter
    )
    air = air.loc[
        (air[features.AIR_COLUMN] >= start) & (air[features.AIR_COLUMN] <= end)
    ].reset_index(drop=True)
    expected = int((end - start) / pd.Timedelta(hours=1)) + 1
    if len(air) != expected:
        raise ArtefactError(
            f"the air slice has {len(air)} rows, expected {expected}: the interim grid is "
            "not complete over the demo window"
        )

    weather_hours = pd.DatetimeIndex(
        clean.map_air_to_weather_hour(pd.Series(pd.DatetimeIndex(air[features.AIR_COLUMN])))
    )
    weather, weather_record = _weather_for_hours(config, weather_hours)

    rows: list[pd.DataFrame] = []
    air_rows = pd.DataFrame(
        {
            "kind": "air",
            "timestamp_utc": pd.DatetimeIndex(air[features.AIR_COLUMN]),
            "name": data.AIR_VALUE_NAME,
            "value": air["value"].astype("float64"),
            "text": None,
        }
    )
    rows.append(air_rows)
    for flag in data.AIR_FLAGS:
        rows.append(
            pd.DataFrame(
                {
                    "kind": "air",
                    "timestamp_utc": pd.DatetimeIndex(air[features.AIR_COLUMN]),
                    "name": flag,
                    "value": air[flag].astype("float64"),
                    "text": None,
                }
            )
        )
    weather_long = weather.melt(
        id_vars=[features.AIR_COLUMN], var_name="name", value_name="value"
    )
    rows.append(
        pd.DataFrame(
            {
                "kind": "weather",
                "timestamp_utc": pd.DatetimeIndex(weather_long[features.AIR_COLUMN]),
                "name": weather_long["name"],
                "value": weather_long["value"].astype("float64"),
                "text": None,
            }
        )
    )
    rows.append(
        pd.DataFrame(
            [
                {
                    "kind": "origin",
                    "timestamp_utc": origin,
                    "name": "demo_origin",
                    "value": None,
                    "text": origin.isoformat(),
                }
            ]
        )
    )
    meta = {
        "station_id": config.station_primary.station_id,
        "station_name": config.station_primary.name,
        "parameter": config.target_parameter,
        "unit": config.target_unit,
        "attribution": XKDR_ATTRIBUTION,
    }
    rows.append(
        pd.DataFrame(
            [
                {"kind": "meta", "timestamp_utc": None, "name": key, "value": None, "text": value}
                for key, value in meta.items()
            ]
        )
    )
    tidy = pd.concat(rows, ignore_index=True)
    tidy = tidy.loc[:, list(data.TIDY_COLUMNS)]
    tidy["timestamp_utc"] = pd.to_datetime(tidy["timestamp_utc"], utc=True)

    facts = {
        "tidy_rows": int(len(tidy)),
        "air_rows": int(len(air)),
        "weather_rows": int(len(weather)),
        "air_start": pd.Timestamp(air[features.AIR_COLUMN].iloc[0]).isoformat(),
        "air_end": pd.Timestamp(air[features.AIR_COLUMN].iloc[-1]).isoformat(),
        "origin": origin.isoformat(),
        "selector_days": data.SELECTOR_DAYS,
        "weather": weather_record,
    }
    return tidy, facts


# --------------------------------------------------------------------------
# the evaluation slice
# --------------------------------------------------------------------------
def evaluation_slice_frame(config: Config) -> tuple[pd.DataFrame, dict[str, Any]]:
    """The h = 12 and h = 24 rows of the report's headline table, from the artefact.

    The row set is the report's, not the model's: P7 scores every arm in the comparison
    on the intersection of the rows all of them scored, so the headline h = 12 table is
    6,617 rows of the 6,840 the model could score on its own. Reproducing the *table's*
    rows is what makes the chart beside the table honest -- a slice of 6,840 rows would
    show a slightly lower MAE than the number printed next to it and a reader would be
    right to ask why.

    Everything here goes through the P7 door: ``final.test_slice`` calls
    :func:`airquality.guard.final_test_frame`, which refuses any window but the
    configured one. **Nothing is fitted**: the artefact already carries the fit, and the
    three references are the same deterministic baselines P7 used.
    """
    payload = data.load_model(config)
    air = clean.read_interim_series(
        config, config.station_primary.station_id, config.target_parameter
    )
    observed = air.set_index(features.AIR_COLUMN)["value"]
    label = tuning.tuned_label(payload["model"])

    model_blocks: list[pd.DataFrame] = []
    for horizon in SLICE_HORIZONS:
        entry = data.entry(payload, horizon)
        columns = list(entry["columns"])
        matrix = features.matrix(
            air,
            horizon=horizon,
            tier=config.models.benchmark_tier,
            config=config,
            drop_long_lags=config.features.drop_long_lags,
        )
        window = final.test_slice(matrix, config)
        scored = window.loc[models.finite_mask(window, columns)].reset_index(drop=True)
        yhat = final.artifact_predict(entry, models.design(scored, columns))
        model_blocks.append(
            models.prediction_frame(
                scored,
                np.asarray(yhat, dtype="float64"),
                horizon=horizon,
                model=label,
                strategy=models.STRATEGY_DIRECT,
                tier=config.models.benchmark_tier,
                fold=0,
            )
        )
    candidate = pd.concat(model_blocks, ignore_index=True)
    references = final.reference_blocks(config, air, list(SLICE_HORIZONS))
    arms = pd.concat([candidate, references], ignore_index=True)
    labels = [label, *final.REFERENCE_LABELS]
    shared = benchmark.common_index(arms, labels)
    restricted = benchmark.restrict(arms, shared)
    guard.assert_final_test_window(restricted, column="origin_utc", config=config)
    block = restricted.loc[restricted["model"] == label].reset_index(drop=True)
    block["persistence"] = observed.reindex(
        pd.DatetimeIndex(block["origin_utc"]).tz_convert("UTC")
    ).to_numpy(dtype="float64")
    block["season"] = data.season_of(pd.DatetimeIndex(block["origin_utc"]), config)
    frame = block.loc[
        :,
        [
            "origin_utc",
            "target_utc",
            "horizon",
            "model",
            "y",
            "yhat",
            "persistence",
            "season",
        ],
    ].copy()
    frame["horizon"] = frame["horizon"].astype("int16")
    if frame["persistence"].isna().any():
        raise ArtefactError(
            f"{int(frame['persistence'].isna().sum())} scored origins have no origin-hour "
            "reading, so the persistence reference would be incomplete"
        )

    checks: dict[str, Any] = {}
    for horizon in SLICE_HORIZONS:
        part = frame.loc[frame["horizon"] == horizon]
        mae = float(np.mean(np.abs(part["y"] - part["yhat"])))
        expected = EXPECTED_SLICE[horizon]
        if len(part) != expected["rows"] or round(mae, 3) != expected["mae"]:
            raise ArtefactError(
                f"h={horizon}: the slice reproduces {len(part)} rows at MAE {mae:.3f}; the "
                f"published report says {expected['rows']} rows at MAE {expected['mae']}. "
                "The artefact and the committed evaluation disagree."
            )
        checks[str(horizon)] = {
            "rows": int(len(part)),
            "mae": round(mae, 6),
            "persistence_mae": round(
                float(np.mean(np.abs(part["y"] - part["persistence"]))), 6
            ),
        }
    facts = {
        "rows": int(len(frame)),
        "horizons": list(SLICE_HORIZONS),
        "checks": checks,
    }
    return frame, facts


# --------------------------------------------------------------------------
# provenance
# --------------------------------------------------------------------------
def _entry(
    path: Path,
    *,
    relative: str,
    description: str,
    sources: list[dict[str, str]],
    licence: str,
    produced_by: str,
    rows: int | None,
    selection_rule: str | None = None,
    retrieved: str | None = None,
    notes: list[str] | None = None,
) -> dict[str, Any]:
    # Repository-relative, never absolute: the sidecar is committed, and a path from this
    # machine would be wrong on every other one.
    return {
        "path": relative,
        "description": description,
        "sources": sources,
        "licence": licence,
        "attribution": [XKDR_ATTRIBUTION, OPEN_METEO_ATTRIBUTION],
        "produced_by": produced_by,
        "retrieved": retrieved,
        "selection_rule": selection_rule,
        "rows": rows,
        "bytes": int(path.stat().st_size),
        "sha256": data.file_sha256(path),
        "notes": notes or [],
    }


def provenance_payload(
    config: Config,
    *,
    demo_facts: dict[str, Any],
    slice_facts: dict[str, Any],
    written: dict[str, Path],
) -> dict[str, Any]:
    """The sidecar: one entry per committed file under ``data/app/``."""
    directory = data.app_directory(config)
    root = config.paths.root
    relative = lambda path: path.relative_to(root).as_posix()  # noqa: E731
    weather = demo_facts["weather"]
    files = [
        _entry(
            directory / data.ARTIFACT_NAME,
            relative=relative(directory / data.ARTIFACT_NAME),
            description=(
                "The frozen Gate 2 model: 24 per-horizon ridge entries with column order, "
                "standardiser mean and scale, coefficients and intercept."
            ),
            sources=[{"name": "air", "url": XKDR_URL}, {"name": "weather", "url": OPEN_METEO_URL}],
            licence=LICENCE,
            produced_by="python -m airquality final (P7)",
            rows=None,
            selection_rule=(
                "one training period per horizon: every origin from 2015-01-01 whose target "
                f"at that horizon is strictly before {data.EVALUATION_WINDOW[0]}"
            ),
            notes=[
                "Content checksum " + data.ARTIFACT_CONTENT_SHA256,
                "File checksum " + data.ARTIFACT_FILE_SHA256,
            ],
        ),
        _entry(
            written["demo"],
            relative=relative(written["demo"]),
            description=(
                f"The demonstration forecast's inputs: {demo_facts['air_rows']} hourly air "
                "rows (value plus QC flags), the W1 reanalysis weather those hours map onto, "
                "and the demo origin."
            ),
            sources=[
                {"name": "air", "url": XKDR_URL},
                {"name": "weather", "url": OPEN_METEO_URL},
            ],
            licence=LICENCE,
            produced_by="python -m airquality app-data",
            rows=demo_facts["tidy_rows"],
            selection_rule=(
                f"the {data.SELECTOR_DAYS}-day origin selector plus the {data.HISTORY_HOURS} h "
                "the lags reach back over, ending at the newest hour whose previous week "
                "the archive completes"
            ),
            retrieved=datetime.now(UTC).isoformat(timespec="seconds"),
            notes=[
                f"air rows {demo_facts['air_start']} -> {demo_facts['air_end']} (inclusive)",
                f"origin {demo_facts['origin']}",
                f"weather hours read from the interim reanalysis layer: {weather['interim_hours']}",
                (
                    f"weather hours filled from the Open-Meteo archive: {weather['filled_hours']} "
                    f"({weather['filled_range'][0]} -> {weather['filled_range'][1]}), because the "
                    "local reanalysis layer does not reach them"
                    if weather["filled_hours"]
                    else "no weather hour needed filling from the archive"
                ),
            ],
        ),
        _entry(
            written["slice"],
            relative=relative(written["slice"]),
            description=(
                "A bounded slice of the frozen-window evaluation: the artefact's prediction, "
                "the persistence reference, the observation, the origin, the target hour, "
                "the horizon and the season."
            ),
            sources=[
                {"name": "air", "url": XKDR_URL},
                {"name": "weather", "url": OPEN_METEO_URL},
            ],
            licence=LICENCE,
            produced_by="python -m airquality app-data",
            rows=slice_facts["rows"],
            selection_rule=(
                "every row of the frozen window that the frozen artefact scores at h = 12 and "
                "h = 24 (no sampling); the other 22 horizons are in "
                "reports/final/final_evaluation.json and are not in this file"
            ),
            retrieved=datetime.now(UTC).isoformat(timespec="seconds"),
            notes=[
                "Predicted with the committed artefact through guard.final_test_frame; nothing "
                "was fitted and no evaluation statistic was recomputed.",
                *[
                    f"h={horizon}: {check['rows']} rows, MAE {check['mae']:.3f}, "
                    f"persistence MAE {check['persistence_mae']:.3f} (matches the published report)"
                    for horizon, check in slice_facts["checks"].items()
                ],
            ],
        ),
    ]
    payload = {
        "phase": PHASE,
        "statement": (
            "Every file under data/app/ has an entry here. Nothing derived from the Vonter "
            "archive is committed (ODbL share-alike would infect the repository), and no file "
            "under this directory is raw data."
        ),
        "licences": {
            "data": LICENCE,
            "code": "MIT",
            "xkdr_url": XKDR_URL,
            "open_meteo_url": OPEN_METEO_URL,
            "xkdr_attribution": XKDR_ATTRIBUTION,
            "open_meteo_attribution": OPEN_METEO_ATTRIBUTION,
        },
        "budget": {
            "limit_bytes": data.DATA_BUDGET_BYTES,
            # The whole directory, README included: that is what "data/app/ stays under
            # 5 MB" means, and it is the number the app prints on the Reproduce page.
            "total_bytes": data.data_app_size(config),
        },
        "written_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "files": files,
    }
    return payload


# --------------------------------------------------------------------------
# entry point
# --------------------------------------------------------------------------
def run(config: Config | None = None) -> list[Path]:
    """Write the three new artefacts and the sidecar. Returns the paths written."""
    config = config or load_config()
    directory = data.app_directory(config)
    directory.mkdir(parents=True, exist_ok=True)

    tidy, demo_facts = demo_inputs_frame(config)
    demo_path = directory / data.DEMO_INPUTS_NAME
    io.write_parquet(tidy, demo_path, overwrite=True)

    slice_frame, slice_facts = evaluation_slice_frame(config)
    slice_path = directory / data.EVALUATION_SLICE_NAME
    io.write_parquet(slice_frame, slice_path, overwrite=True)

    written = {"demo": demo_path, "slice": slice_path}
    payload = provenance_payload(
        config, demo_facts=demo_facts, slice_facts=slice_facts, written=written
    )
    provenance_path = directory / data.PROVENANCE_NAME
    provenance_path.write_text(
        json.dumps(payload, indent=1, sort_keys=True, ensure_ascii=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )

    total = data.data_app_size(config)
    if total > data.DATA_BUDGET_BYTES:
        raise ArtefactError(
            f"data/app/ is {total} bytes, over the {data.DATA_BUDGET_BYTES} byte budget"
        )
    return [demo_path, slice_path, provenance_path]


def describe(config: Config | None = None) -> str:
    config = config or load_config()
    directory = data.app_directory(config)
    return "\n".join(
        [
            f"app data     : {directory}",
            f"demo origin  : {data.DEMO_ORIGIN_UTC.isoformat()} (the last observation)",
            f"demo input   : {data.HISTORY_HOURS} h of history + {data.SELECTOR_DAYS}-day selector",
            f"slice        : frozen window at h = {', '.join(str(h) for h in SLICE_HORIZONS)}",
            f"budget       : {data.data_app_size(config)} / {data.DATA_BUDGET_BYTES} bytes",
        ]
    )


_ = date  # re-exported for callers that want the ISO type without a second import.
