"""P8: the app's logic, tested offline against the committed artefacts.

No network, no ``data/raw``, no ``data/interim``, no ``data/processed``. Everything these
tests read is committed: ``data/app/``, ``reports/final/final_evaluation.json`` and
``docs/architecture/``. That is deliberate -- a fresh checkout has no cleaned layer, and
the app has to work there, so its tests have to work there too.

The three claims worth testing hardest:

* the frozen artefact is the model the report evaluated, by both checksums and by the
  training-row total;
* a design row built for the demo origin has **exactly** the artefact's columns in the
  artefact's order, and the forecast is that row through those coefficients;
* the decline rule fires on an incomplete previous week and does not fire at the demo
  origin -- and the numbers the app prints agree with the published JSON.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import airquality.app.map as station_map
from airquality.app import (
    architecture,
    artefacts,
    bands,
    content,
    data,
    forecast,
    pages,
    tables,
)


# --------------------------------------------------------------------------
# the frozen model
# --------------------------------------------------------------------------
def test_the_artefact_loads_and_both_checksums_verify(config):
    payload = data.load_model(config)
    summary = data.model_summary(payload)
    assert summary["content_sha256"] == data.ARTIFACT_CONTENT_SHA256
    assert summary["file_sha256"] == data.ARTIFACT_FILE_SHA256
    assert summary["horizon_count"] == 24
    assert summary["horizons"] == list(range(1, 25))
    assert summary["tier"] == "W1"
    assert summary["strategy"] == "A"
    assert summary["model"] == "ridge"
    # Standardise-then-ridge, one parameter set per horizon group.
    assert summary["parameters"]["short"] == {"alpha": 10.0}
    assert summary["parameters"]["long"] == {"alpha": 10.0}


def test_the_artefact_is_the_model_the_report_evaluated(config):
    payload = data.load_model(config)
    evaluation = data.load_evaluation(config)
    summary = data.model_summary(payload)
    assert evaluation["artifact"]["sha256"] == summary["content_sha256"]
    assert int(evaluation["artifact"]["entries"]) == summary["horizon_count"]
    assert int(evaluation["artifact"]["training_rows"]) == summary["train_rows"]
    assert evaluation["candidate"] == summary["model"]
    assert evaluation["params"] == summary["parameters"]


def test_a_design_row_at_the_demo_origin_has_the_artefacts_columns_in_order(config):
    inputs = data.load_demo_inputs(config)
    payload = data.load_model(config)
    design = forecast.design(config, inputs, payload=payload)
    row = design.row(inputs.origin)
    wanted = data.entry_columns(payload, 12)
    # The same list for every horizon: W1 weather is at or before the origin, so the
    # horizon changes the target and not the design.
    assert all(data.entry_columns(payload, horizon) == wanted for horizon in range(1, 25))
    assert list(row.index) == list(design.frame.columns)
    assert all(name in row.index for name in wanted)
    assert len(wanted) == 40
    assert wanted[:8] == [f"lag_{lag}" for lag in config.lags]
    assert np.isfinite(row.loc[wanted].to_numpy(dtype="float64")).all()


def test_the_forecast_is_the_artefacts_arithmetic_on_that_row(config):
    inputs = data.load_demo_inputs(config)
    payload = data.load_model(config)
    design = forecast.design(config, inputs, payload=payload)
    row = design.row(inputs.origin)
    result = forecast.forecast(
        config, inputs, inputs.origin, payload=payload, design_table=design
    )
    assert result.ok and len(result.predictions) == 24
    entries = sorted(payload["entries"], key=lambda item: int(item["horizon"]))
    for entry, prediction in zip(entries, result.predictions, strict=True):
        columns = list(entry["columns"])
        values = row.loc[columns].to_numpy(dtype="float64")
        manual = (
            (values - np.asarray(entry["mean"])) / np.asarray(entry["scale"])
        ) @ np.asarray(entry["coef"]) + float(entry["intercept"])
        assert prediction == pytest.approx(float(manual), rel=0, abs=1e-9)


def test_the_demo_origin_forecasts_and_an_incomplete_history_is_declined(config):
    inputs = data.load_demo_inputs(config)
    payload = data.load_model(config)
    design = forecast.design(config, inputs, payload=payload)
    served = forecast.forecast(
        config, inputs, inputs.origin, payload=payload, design_table=design
    )
    assert served.ok
    assert served.status == "ok"
    assert served.missing == ()
    assert np.isfinite(served.predictions).all()
    # The origin hour itself is a gap on this record, so the newest observation is one
    # hour earlier; the 168-hour history the model needs is complete all the same.
    assert served.origin_value == pytest.approx(175.58, abs=1e-2)
    assert served.hours_since_observation == 1.0
    assert served.last_observation == inputs.origin - pd.Timedelta(hours=1)

    # Eleven hours earlier a short lag falls in a gap, and the model must refuse, naming
    # the column rather than imputing it.
    earlier = inputs.origin - pd.Timedelta(hours=11)
    declined = forecast.forecast(
        config, inputs, earlier, payload=payload, design_table=design
    )
    assert declined.status == "declined"
    assert "lag_12" in declined.missing
    assert "previous week" in declined.reason
    assert len(declined.predictions) == 0
    assert declined.table().empty


def test_the_decline_is_reported_and_a_servable_origin_is_offered(config):
    inputs = data.load_demo_inputs(config)
    payload = data.load_model(config)
    design = forecast.design(config, inputs, payload=payload)
    clock = forecast.clock(config, inputs, payload=payload, design_table=design)
    assert len(clock) == data.SELECTOR_DAYS * 24 + 1
    assert set(clock["status"]) <= {"served", "declined"}
    assert (clock["status"] == "declined").sum() > 0
    assert (clock["status"] == "served").sum() > 0

    example = forecast.decline_example(
        config, inputs, payload=payload, design_table=design
    )
    assert example is not None and not example.ok
    # A declined origin offers the reader the most recent one that *is* servable, and
    # that offer has to survive a second call.
    offered = forecast.freshest_complete_origin(
        config,
        inputs,
        payload=payload,
        design_table=design,
        at_or_before=example.origin,
    )
    assert offered is not None and offered < example.origin
    assert forecast.forecast(
        config, inputs, offered, payload=payload, design_table=design
    ).ok


def test_the_demo_inputs_are_a_complete_hourly_grid(config):
    inputs = data.load_demo_inputs(config)
    assert inputs.origin == data.DEMO_ORIGIN_UTC
    stamps = pd.DatetimeIndex(inputs.air["timestamp_utc"])
    assert stamps[0] == inputs.origin - pd.Timedelta(
        hours=data.HISTORY_HOURS + data.SELECTOR_DAYS * 24
    )
    assert stamps[-1] == inputs.origin
    steps = pd.Series(stamps).diff().dropna().unique()
    assert len(steps) == 1 and steps[0] == pd.Timedelta(hours=1)
    assert inputs.air_rows == data.HISTORY_HOURS + data.SELECTOR_DAYS * 24 + 1
    # The earliest selectable origin still has its whole 168-hour history inside the file.
    earliest = inputs.origins()[0]
    assert stamps[0] <= earliest - pd.Timedelta(hours=data.HISTORY_HOURS)
    assert inputs.meta["station_id"] == config.station_primary.station_id
    assert set(inputs.weather.columns) >= set(config.weather_variables)


# --------------------------------------------------------------------------
# the published numbers the app displays
# --------------------------------------------------------------------------
def test_the_evaluation_tables_match_the_committed_json(config):
    evaluation = data.load_evaluation(config)
    table = tables.per_horizon_table(evaluation)
    assert len(table) == 24
    assert tables.wins_at_every_horizon(evaluation) == 24

    twelve = tables.headline(evaluation, 12)
    twentyfour = tables.headline(evaluation, 24)
    assert twelve["rows"] == 6617 and round(twelve["mae"], 3) == 41.267
    assert twelve["rows"] == 6617 and round(twelve["persistence_mae"], 3) == 57.129
    assert twentyfour["rows"] == 6586 and round(twentyfour["mae"], 3) == 42.706
    assert round(twentyfour["skill_vs_lag1"], 3) == 0.305

    event = tables.event_table(evaluation, 24)
    candidate = event.loc[event["model"] == tables.candidate_label(evaluation)].iloc[0]
    assert int(candidate["rows"]) == 3949
    assert round(float(candidate["f1"]), 3) == 0.954
    assert int(candidate["tp"]) == 2947 and int(candidate["fp"]) == 199
    assert int(candidate["fn"]) == 88 and int(candidate["tn"]) == 715

    days = tables.day_table(evaluation, 24)
    day_row = days.loc[days["model"] == tables.candidate_label(evaluation)].iloc[0]
    assert int(day_row["days"]) == 231
    assert int(day_row["days_actual"]) == 181
    assert int(day_row["days_predicted"]) == 183
    assert round(float(day_row["f1"]), 3) == 0.956

    seasonal = tables.seasonal_candidate_table(evaluation)
    winter = seasonal.loc[seasonal["season"] == "winter"].iloc[0]
    assert int(winter["rows"]) == 43666
    assert round(float(winter["mae"]), 2) == 48.65
    monsoon = seasonal.loc[seasonal["season"] == "monsoon"].iloc[0]
    assert round(float(monsoon["mae"]), 2) == 21.84


def test_the_block_method_reaches_nominal_and_the_iid_method_does_not(config):
    evaluation = data.load_evaluation(config)
    scorecard = tables.coverage_scorecard(evaluation)
    assert scorecard["cells"] == 6
    assert scorecard["block_met"] == 6
    assert scorecard["iid_met"] == 0
    assert scorecard["block_misses"] == []
    assert len(scorecard["iid_misses"]) == 6

    table = tables.coverage_table(evaluation)
    assert len(table) == 6
    assert (table["block_width"] > 0).all()
    # The i.i.d. intervals are the ones that fail: they are narrower, not wider.
    assert (table["iid_width"] < table["block_width"]).all()
    # Winter at 90 % is the named seasonal shortfall the report states.
    shortfalls = tables.seasonal_shortfalls(evaluation)
    assert any(shortfall.startswith("winter at 90 %") for shortfall in shortfalls)


def test_every_frozen_window_tier_interval_includes_zero(config):
    evaluation = data.load_evaluation(config)
    tier = tables.tier_table(evaluation)
    assert len(tier) == 4
    assert tier["interval_includes_zero"].all()
    assert {"h = 12", "h = 24"} <= set(tier["cut"])
    w2 = tables.w2_table(evaluation)
    assert len(w2) == 1
    assert bool(w2["interval_includes_zero"].iloc[0])

    twelve = tier.loc[tier["cut"] == "h = 12"].iloc[0]
    assert round(float(twelve["mae_gap_w1_minus_w0"]), 3) == 0.233
    assert round(float(twelve["low"]), 3) == -0.113
    assert round(float(twelve["high"]), 3) == 0.590


def test_the_validation_numbers_in_content_match_the_p6_report(config):
    path = config.paths.reports / "benchmarks" / "p6_ablation.json"
    if not path.is_file():
        pytest.skip("reports/benchmarks/p6_ablation.json is not committed")
    report = json.loads(path.read_text(encoding="utf-8"))
    # The two rows the Weather-value page quotes: W1 over W0 at h = 12, and the W2
    # diagnostic over W1 at h = 7. Match on horizon *and* on which arm is on the right,
    # because the table carries both questions at overlapping horizons.
    wanted = {(12, "W1"): content.P6_TIER_INTERVALS[0], (7, "W2"): content.P6_TIER_INTERVALS[1]}
    for row in report["tier_intervals"]:
        key = (int(row["horizon"]), str(row["right"])[:2])
        if key not in wanted:
            continue
        item = wanted.pop(key)
        assert float(row["mae_gap"]) == pytest.approx(item["mae_gap"], abs=1e-9)
        assert float(row["mae_gap_low"]) == pytest.approx(item["low"], abs=1e-9)
        assert float(row["mae_gap_high"]) == pytest.approx(item["high"], abs=1e-9)
        assert int(row["rows"]) == item["rows"]
    assert not wanted, f"the P6 report no longer carries {sorted(wanted)}"


# --------------------------------------------------------------------------
# the committed slice
# --------------------------------------------------------------------------
def test_the_slice_reproduces_the_published_headline_horizons(config):
    evaluation = data.load_evaluation(config)
    frame = data.load_evaluation_slice(config)
    assert sorted(frame["horizon"].unique()) == [12, 24]
    assert set(frame["season"].unique()) <= set(config.seasons)
    for horizon in (12, 24):
        block = frame.loc[frame["horizon"] == horizon]
        published = tables.headline(evaluation, horizon)
        assert len(block) == published["rows"]
        mae = float(np.mean(np.abs(block["y"] - block["yhat"])))
        assert round(mae, 3) == round(published["mae"], 3)
        persistence = float(np.mean(np.abs(block["y"] - block["persistence"])))
        assert round(persistence, 3) == round(published["persistence_mae"], 3)
        assert block["target_utc"].max() <= pd.Timestamp(
            evaluation["frozen_window"]["end_utc"]
        )


def test_the_slice_chart_uses_only_complete_weeks(config):
    frame = data.load_evaluation_slice(config)
    weeks = tables.slice_weeks(frame, config)
    assert not weeks.empty
    grouped = weeks.groupby(["horizon", "season"], observed=True)
    assert grouped.ngroups >= 1
    for _, block in grouped:
        local = pd.DatetimeIndex(block["origin_utc"]).tz_convert(config.local_timezone)
        days = local.normalize()
        assert days.nunique() == 7
        # Seven consecutive local days, each clearing the usable-day bar.
        counts = pd.Series(1, index=days).groupby(level=0).sum()
        assert counts.min() >= tables.USABLE_DAY_HOURS
        assert (counts.index.to_series().diff().dropna() == pd.Timedelta(days=1)).all()
        assert tables.USABLE_DAY_HOURS * 7 <= len(block) <= 24 * 7


# --------------------------------------------------------------------------
# provenance, budget and the architecture output
# --------------------------------------------------------------------------
def test_provenance_covers_every_committed_file_and_the_budget(config):
    provenance = data.load_provenance(config)
    listed = {record["path"] for record in provenance["files"]}
    # §5's rule is "no committed *data* file without an entry". The README is the prose
    # that explains the directory, and provenance.json is the sidecar itself; both are
    # committed and neither is data. Everything else under data/app/ must be listed.
    documentation = {".gitkeep", "README.md", data.PROVENANCE_NAME}
    on_disk = {
        path.relative_to(config.paths.root).as_posix()
        for path in data.app_directory(config).iterdir()
        if path.is_file() and path.name not in documentation
    }
    assert listed == on_disk
    assert listed == {
        f"data/app/{data.ARTIFACT_NAME}",
        f"data/app/{data.DEMO_INPUTS_NAME}",
        f"data/app/{data.EVALUATION_SLICE_NAME}",
        f"data/app/{station_map.NAME}",
    }
    for record in provenance["files"]:
        assert record["licence"] == "CC BY 4.0"
        assert record["sources"]
        assert not Path(record["path"]).is_absolute(), "the sidecar must be machine-independent"
        assert record["sha256"] == data.file_sha256(config.paths.root / record["path"])
        assert record["bytes"] > 0
    assert all(
        record["path"].endswith("final_model.json") or record["retrieved"]
        for record in provenance["files"]
    )
    assert data.data_app_size(config) <= data.DATA_BUDGET_BYTES
    assert sum(record["bytes"] for record in provenance["files"]) <= data.DATA_BUDGET_BYTES

    rows = data.provenance_rows(config)
    assert len(rows) == len(provenance["files"])
    assert rows["verified"].all()


def test_the_architecture_output_exists_and_marks_the_boundary(project_root):
    directory = project_root / "docs" / "architecture"
    for name in ("pipeline.json", "pipeline.html", "pipeline.png"):
        path = directory / name
        assert path.is_file(), f"{name} is missing from docs/architecture/"
        assert path.stat().st_size > 0
    payload = json.loads((directory / "pipeline.json").read_text(encoding="utf-8"))
    assert payload["leakage_boundary"]["node"] == "features"
    assert len(payload["leakage_boundary"]["rules"]) == 4
    ids = {node["id"] for node in payload["nodes"]}
    assert {"xkdr", "reanalysis", "raw", "split", "features", "artifact", "app"} <= ids
    assert {"from": "artifact", "to": "app"} in payload["edges"]
    assert "leakage boundary" in architecture.svg().lower()
    assert "build_features" in architecture.svg()


# --------------------------------------------------------------------------
# the app's content and its read list
# --------------------------------------------------------------------------
def test_the_seven_pages_exist_and_the_warranty_is_verbatim():
    assert len(content.PAGES) == 7
    assert len(set(content.PAGES)) == 7
    assert tuple(pages.PAGE_FUNCTIONS) == content.PAGES
    assert content.NO_WARRANTY == (
        "The data is provided as is, published as received from the monitoring networks, "
        "which themselves label readings preliminary and not fully validated, and it has "
        "not been validated by XKDR for regulatory, legal or health decisions."
    )
    assert "2026-11-08" in content.STALE_BANNER
    assert "not a test-set forecast" in content.TWO_PERIODS
    assert "must not be used to decide whether to go outside" in content.NO_HEALTH_ADVICE


def test_the_app_reads_only_committed_files(config):
    for path in data.committed_files(config):
        assert path.is_file(), f"{path} is missing"
    relative = {path.relative_to(config.paths.root).as_posix() for path in data.committed_files(config)}
    assert relative == {
        "data/app/final_model.json",
        "data/app/demo_inputs.parquet",
        "data/app/evaluation_slice.parquet",
        "data/app/provenance.json",
        "reports/final/final_evaluation.json",
    }
    # The station map is loaded beside its own loader in ``app/map.py`` rather than
    # through this list; the map tests below prove it is committed and in the sidecar.
    assert station_map.artefact_path(config).is_file()


def test_the_build_step_refuses_to_ship_a_slice_that_disagrees(config):
    """The build asserts its own expected row counts and MAEs; they are the report's."""
    evaluation = data.load_evaluation(config)
    for horizon, expected in artefacts.EXPECTED_SLICE.items():
        published = tables.headline(evaluation, horizon)
        assert expected["rows"] == published["rows"]
        assert expected["mae"] == round(published["mae"], 3)


def test_the_artefact_loader_refuses_a_wrong_file(tmp_path, config):
    copy = tmp_path / "final_model.json"
    copy.write_bytes((data.app_directory(config) / data.ARTIFACT_NAME).read_bytes() + b" ")
    with pytest.raises(data.AppDataError, match="not the published artefact"):
        data.load_model(config, path=copy)


# --------------------------------------------------------------------------
# the Forecast page: the CPCB bands and the numbers it displays
# --------------------------------------------------------------------------
def test_the_cpcb_bands_are_contiguous_and_match_the_published_bins():
    expected = {
        0: "Good",
        30: "Good",
        31: "Satisfactory",
        60: "Satisfactory",
        61: "Moderate",
        90: "Moderate",
        91: "Poor",
        120: "Poor",
        121: "Very Poor",
        250: "Very Poor",
        251: "Severe",
        400: "Severe",
    }
    for value, label in expected.items():
        got = bands.band(float(value))
        assert got[0] == label, value
        assert got[1].startswith("#") and len(got[1]) == 7
        assert got[2] <= value <= got[3]
    assert bands.band(-4.4)[0] == "Good", "a negative value cannot be above the lowest band"
    strip = bands.band_strip()
    assert [item.label for item in strip] == [
        "Good",
        "Satisfactory",
        "Moderate",
        "Poor",
        "Very Poor",
        "Severe",
    ]
    assert [item.colour for item in strip] == [
        "#00E400",
        "#FFFF00",
        "#FFA500",
        "#FF0000",
        "#800080",
        "#8B0000",
    ]
    assert strip[0].lower == 0.0 and math.isinf(strip[-1].upper)
    for left, right in zip(strip, strip[1:], strict=False):
        assert left.upper == right.lower
    with pytest.raises(ValueError):
        bands.band(float("nan"))


def test_the_forecast_page_numbers_come_from_the_committed_artefacts(config):
    evaluation = data.load_evaluation(config)
    inputs = data.load_demo_inputs(config)
    payload = data.load_model(config)
    design = forecast.design(config, inputs, payload=payload)
    result = forecast.forecast(
        config, inputs, inputs.origin, payload=payload, design_table=design
    )

    # Hero: the last observed value, its band, and an age computed from the record.
    observed = forecast.observed_last(inputs)
    # The origin hour is a gap on this record: the newest observation is one hour earlier.
    assert observed.timestamp_utc == result.last_observation == pd.Timestamp(
        "2026-11-08 12:30", tz="UTC"
    )
    assert result.origin == inputs.origin
    assert observed.value_ug_m3 == pytest.approx(float(result.origin_value), abs=1e-6)
    label, colour, lower, upper = bands.band(observed.value_ug_m3)
    assert (label, lower, upper) == ("Very Poor", 120.0, 250.0)
    assert colour == "#800080" and content.BAND_DESCRIPTIONS[label]
    fixed_now = pd.Timestamp("2026-11-28 00:00", tz="UTC")
    assert observed.age_days(now=fixed_now) == pytest.approx(19.48, abs=0.01)
    assert round(observed.age_months(now=fixed_now)) == 1

    # Chart: the published 90 % block-conformal half-widths, and the clip at zero.
    widths = forecast.half_widths(evaluation)
    assert round(widths["short"], 2) == 48.07
    assert round(widths["long"], 2) == 47.63
    frame = pages.forecast_frame(result, widths, config)
    assert len(frame) == 24
    assert frame["display"].min() >= 0.0
    # The table rounds to two decimals; the display value is that rounded number clipped.
    assert frame["display"].max() == pytest.approx(
        max(0.0, float(np.round(result.predictions.max(), 2)))
    )
    assert list(frame.loc[frame["horizon"] <= 12, "half_width"].round(6).unique()) == [
        round(widths["short"], 6)
    ]

    caption = pages.clip_caption(frame, widths)
    assert "produced no negative value" in caption
    assert f"{widths['short']:.2f}" in caption and f"{widths['long']:.2f}" in caption

    # Lowest-exposure card: only the hours whose raw prediction is possible. A clipped
    # zero is a model failure, not clean air, so it must not be offered as the lowest
    # exposure -- the card names the hours it leaves out.
    low = pages.lowest_hours(frame, 3)
    assert list(low["horizon"]) == [19, 20, 21]
    assert low["display"].min() >= 0.0
    assert low["display"].idxmin() == 1
    assert low["half_width"].max() == pytest.approx(widths["long"])
    # Every raw prediction here is a concentration a station can report, so the card
    # leaves nothing out and says nothing about impossible values.
    assert pages.impossible_note(frame) == ""


def test_the_reliability_line_is_computed_from_the_published_numbers(config):
    evaluation = data.load_evaluation(config)
    line = pages.reliability_line(evaluation)
    twelve = tables.headline(evaluation, 12)
    twentyfour = tables.headline(evaluation, 24)
    assert f"{twelve['mae']:.2f}" in line
    assert f"{twelve['persistence_mae']:.2f}" in line
    assert f"{twentyfour['bias']:+.2f}" in line
    assert "observed minus predicted" in line
    assert "not a peak measure" in line
    assert "under-forecasts the peaks by about" not in line
    assert round(twelve["mae"], 2) == 41.27
    assert round(twelve["persistence_mae"], 2) == 57.13
    assert round(abs(float(twentyfour["bias"]))) == 6
    # The sentence is a formatter: different inputs give different words, never 41.27.
    assert "41.27" not in content.reliability_sentence(1.5, 9.25, 3.2)


def test_a_missing_column_is_a_wiring_error_not_a_decline(config):
    inputs = data.load_demo_inputs(config)
    payload = data.load_model(config)
    broken = json.loads(json.dumps(payload))
    broken["entries"][0]["columns"] = broken["entries"][0]["columns"] + ["not_a_column"]
    with pytest.raises(forecast.ForecastError, match="did not produce"):
        forecast.design(config, inputs, payload=broken)


# --------------------------------------------------------------------------
# the Forecast page: the Delhi station map (M2b)
# --------------------------------------------------------------------------
def _layer_values(spec, layer):
    """A layer's rows, whether Altair inlined them or hoisted them into ``datasets``."""
    data = layer["data"]
    return data["values"] if "values" in data else spec["datasets"][data["name"]]


def _keys(node):
    """Every key in a chart spec, so a test can prove no URL is hiding in it."""
    if isinstance(node, dict):
        for key, value in node.items():
            yield key
            yield from _keys(value)
    elif isinstance(node, list):
        for item in node:
            yield from _keys(item)


def test_the_station_map_artefact_is_committed_and_banded_from_its_values(config):
    frame = station_map.load(config)
    assert list(frame.columns[: len(station_map.COLUMNS)]) == list(station_map.COLUMNS)
    assert frame["station_id"].is_unique
    assert frame["station_id"].notna().all()

    provenance = data.load_provenance(config)
    record = next(
        item for item in provenance["files"] if item["path"] == f"data/app/{station_map.NAME}"
    )
    assert int(record["rows"]) == len(frame)
    assert record["sha256"] == data.file_sha256(config.paths.root / record["path"])
    assert record["licence"] == "CC BY 4.0" and record["sources"]
    assert record["retrieved"] and record["selection_rule"]
    assert record["bytes"] == station_map.artefact_path(config).stat().st_size

    # One row per station inside the brief's box, in the month asked for.
    assert frame["latitude"].between(28.4, 28.9).all()
    assert frame["longitude"].between(76.8, 77.6).all()
    assert frame["observed_utc"].between(
        pd.Timestamp("2026-11-01", tz="UTC"), pd.Timestamp("2026-12-01", tz="UTC")
    ).all()

    # The stored band is the band its own value falls in -- the join is checked, not trusted.
    for row in frame.itertuples():
        label, colour, lower, upper = bands.band(float(row.value_ug_m3))
        assert (row.band_label, row.band_colour) == (label, colour)
        assert lower <= float(row.value_ug_m3) <= upper

    # The model's own station is on the map.
    shadipur = frame.loc[frame["station_id"] == station_map.HIGHLIGHT_STATION]
    assert len(shadipur) == 1
    assert shadipur["station_name"].iloc[0].startswith("Shadipur")


def test_the_station_map_join_refuses_a_mislabelled_row(tmp_path, config):
    frame = pd.read_parquet(station_map.artefact_path(config))
    assert frame["band_label"].iloc[0] != "Severe"
    frame.loc[frame.index[0], "band_label"] = "Severe"
    path = tmp_path / station_map.NAME
    frame.to_parquet(path, index=False)
    with pytest.raises(station_map.MapDataError, match="is stored as Severe"):
        station_map.load(config, path=path)


def test_the_station_map_counts_every_station_and_keeps_the_empty_bands(config):
    frame = station_map.load(config)
    counts = station_map.band_counts(frame)
    assert list(counts["band"]) == [item.label for item in bands.band_strip()]
    assert list(counts["colour"]) == [item.colour for item in bands.band_strip()]
    assert int(counts["stations"].sum()) == len(frame)
    assert (counts["stations"] >= 0).all()

    summary = station_map.summary(frame)
    assert summary["stations"] == len(frame)
    assert summary["as_of"] == frame["observed_utc"].max()
    assert summary["oldest"] == frame["observed_utc"].min()
    assert sum(summary["bands"].values()) == len(frame)
    assert summary["non_empty_bands"] == int((counts["stations"] > 0).sum())


def test_the_station_map_chart_is_offline_and_marks_the_model_station(config):
    frame = station_map.load(config)
    spec = station_map.chart(frame).to_dict()

    assert spec["projection"]["type"] == "mercator"
    # No basemap and no runtime request: no URL and no tile layer anywhere in the spec.
    # (``$schema`` is a vega-lite identifier, not a request; everything else must be local.)
    keys = set(_keys(spec))
    assert "url" not in keys
    assert not [key for key in keys if "tile" in key.lower()]
    body = {key: value for key, value in spec.items() if key != "$schema"}
    assert "https://" not in json.dumps(body)

    layers = spec["layer"]
    assert len(layers) == 3
    scatter = layers[0]
    tooltips = [item["field"] for item in scatter["encoding"]["tooltip"]]
    assert "value_ug_m3" in tooltips and "band_label" in tooltips

    colour = scatter["encoding"]["color"]
    assert colour["scale"]["domain"] == [item.label for item in bands.band_strip()]
    assert colour["scale"]["range"] == [item.colour for item in bands.band_strip()]

    # The ring and the label name the one station the model forecasts for.
    ring, label = layers[1], layers[2]
    assert ring["mark"]["type"] == "point"
    assert {row["station_id"] for row in _layer_values(spec, ring)} == {
        station_map.HIGHLIGHT_STATION
    }
    assert label["mark"]["type"] == "text"
    caption = _layer_values(spec, label)[0]["label"]
    assert "the station the forecast is for" in caption
    assert station_map.HIGHLIGHT_STATION in caption


def test_the_page_states_what_the_forecast_predicted_for_the_hour_the_archive_can_score(
    config,
):
    """The archive has moved on: the forecast's own error is knowable for some hours.

    The ringed station's committed reading lands exactly on one of the forecast's 24
    target hours, so the page can say what the model predicted for it, how far off it
    was, how the trivial baseline compared, and that the other hours cannot be checked
    at all. A reader must not be left to infer that from two numbers on one page.
    """
    inputs = data.load_demo_inputs(config)
    payload = data.load_model(config)
    design = forecast.design(config, inputs, payload=payload)
    result = forecast.forecast(
        config, inputs, inputs.origin, payload=payload, design_table=design
    )
    frame = station_map.load(config)
    ringed = frame.loc[frame["station_id"] == station_map.HIGHLIGHT_STATION].iloc[0]
    reading_time = pd.Timestamp(ringed["observed_utc"])
    reading_value = float(ringed["value_ug_m3"])

    note = pages.scored_hour_note(
        result, forecast.observed_last(inputs), reading_time, reading_value
    )
    assert note, "the ringed reading must land on a predicted hour for this test to mean anything"

    # The horizon is derived, not typed: the reading is the origin plus a whole number
    # of hours, and it must be one the forecast actually made.
    horizon = int((reading_time - result.origin) / pd.Timedelta(hours=1))
    assert 1 <= horizon <= len(result.predictions)
    prediction = float(result.predictions[horizon - 1])

    assert f"h = {horizon}" in note
    assert f"{prediction:.1f}" in note
    assert f"{reading_value:.1f}" in note
    assert "under-forecast" in note or "over-forecast" in note
    assert f"{abs(prediction - reading_value):.1f}" in note
    # The baseline the published skill is measured against is named in the same breath.
    assert "one hour before the origin" in note
    # And the hours the archive cannot score are counted, not glossed over.
    assert f"{len(result.predictions) - 1} hours" in note

    # A reading that falls on no predicted hour produces no sentence at all.
    assert (
        pages.scored_hour_note(
            result,
            forecast.observed_last(inputs),
            result.origin + pd.Timedelta(minutes=17),
            reading_value,
        )
        == ""
    )
    assert (
        pages.scored_hour_note(
            result,
            forecast.observed_last(inputs),
            result.origin + pd.Timedelta(hours=len(result.predictions) + 1),
            reading_value,
        )
        == ""
    )


def test_the_reliability_line_names_the_window_its_numbers_belong_to(config):
    """Those numbers are the frozen evaluation's, and the page shows another period."""
    evaluation = data.load_evaluation(config)
    line = pages.reliability_line(evaluation)
    assert line.startswith(f"On the frozen window {evaluation['frozen_window']['local_dates']},")
    assert "2023-09-01" in line and "2024-08-31" in line


def test_the_model_card_is_written_and_not_a_stub():
    """The model card must be finished before the first public release."""
    card = (Path(__file__).resolve().parents[1] / "docs" / "model_card.md").read_text(
        encoding="utf-8"
    )
    assert "stub" not in card.lower()
