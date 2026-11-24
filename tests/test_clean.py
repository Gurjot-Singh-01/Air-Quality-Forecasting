"""Cleaning: the timezone proof, the grid, the flags and the absence of imputation."""

from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from airquality import clean

UNIT = "µg/m³"


def raw_frame(stamps: list[str], values: list[float], *, station: str = "site_113",
              parameter: str = "PM2.5") -> pd.DataFrame:
    """A raw XKDR-shaped frame: naive IST ``collected_at``, float32 values."""
    return pd.DataFrame(
        {
            "station_id": pd.Series([station] * len(stamps), dtype="str"),
            "parameter_name": pd.Series([parameter] * len(stamps), dtype="str"),
            "unit": pd.Series([UNIT] * len(stamps), dtype="str"),
            "collected_at": pd.to_datetime(pd.Series(stamps)),
            "value": pd.Series(values, dtype="float32"),
        }
    )


def _cleaned(stamps: list[str], values: list[float]) -> pd.DataFrame:
    return clean.clean_hourly(raw_frame(stamps, values))


# ---------------------------------------------------------------- timezone
def test_the_first_shadipur_reading_becomes_1130_utc():
    """17:00 IST is 11:30 UTC. Getting this wrong is invisible and 5.5 h wide."""
    frame = _cleaned(["2015-03-23 17:00"], [50.2])
    first = frame.loc[frame["value"].notna(), "timestamp_utc"].iloc[0]
    assert first.isoformat() == "2015-03-23T11:30:00+00:00"


def test_the_cleaned_timestamp_converts_back_to_the_local_reading():
    frame = _cleaned(["2015-03-23 17:00"], [50.2])
    first = frame.loc[frame["value"].notna(), "timestamp_utc"].iloc[0]
    assert first.tz_convert("Asia/Kolkata").isoformat() == "2015-03-23T17:00:00+05:30"


def test_the_grid_is_tz_aware_microsecond_utc():
    frame = _cleaned(["2015-03-23 17:00"], [50.2])
    assert str(frame["timestamp_utc"].dtype) == "datetime64[us, UTC]"


def test_the_air_grid_is_on_the_half_hour_because_ist_is_utc_plus_530():
    frame = _cleaned(["2015-03-23 17:00"], [50.2])
    assert set(frame["timestamp_utc"].dt.minute.unique()) == {30}


def test_an_air_hour_maps_to_the_weather_hour_containing_its_midpoint():
    stamps = pd.Series(pd.to_datetime(["2015-03-23 11:30", "2015-03-23 12:00"], utc=True))
    mapped = clean.map_air_to_weather_hour(stamps)
    assert [value.isoformat() for value in mapped] == [
        "2015-03-23T12:00:00+00:00",
        "2015-03-23T12:00:00+00:00",
    ]


# ---------------------------------------------------------------- the grid
def test_a_missing_hour_is_present_as_nan_and_flagged_missing():
    frame = _cleaned(["2020-01-01 00:00", "2020-01-01 02:00"], [50.0, 60.0])
    first_three = frame.iloc[:3]
    assert first_three["value"].iloc[0] == pytest.approx(50.0)
    assert pd.isna(first_three["value"].iloc[1])
    assert first_three["value"].iloc[2] == pytest.approx(60.0)
    assert list(first_three["is_missing"]) == [False, True, False]


def test_a_year_gets_a_complete_grid_of_its_own_length():
    assert len(_cleaned(["2020-01-01 00:00"], [1.0])) == 8784
    assert len(_cleaned(["2019-01-01 00:00"], [1.0])) == 8760


def test_nothing_is_imputed_and_the_column_says_so():
    frame = _cleaned(["2020-01-01 00:00", "2020-01-01 05:00"], [10.0, 20.0])
    assert not frame["is_imputed"].any()
    # The four absent hours stay absent, value by value.
    assert frame["is_missing"].sum() == 8784 - 2
    assert frame["value"].isna().sum() == 8784 - 2


def test_the_grid_is_sorted_and_unique():
    frame = _cleaned(["2020-01-01 03:00", "2020-01-01 00:00", "2020-01-01 01:00"], [3.0, 1.0, 2.0])
    assert frame["timestamp_utc"].is_monotonic_increasing
    assert frame["timestamp_utc"].is_unique


# ---------------------------------------------------------------- duplicates
def test_a_duplicate_with_the_same_value_is_counted_and_collapsed():
    stamps = pd.Series(pd.to_datetime(["2020-01-01 00:00"] * 2))
    values = pd.Series([7.0, 7.0])
    keep, stats = clean.duplicate_report(stamps, values)
    assert int(keep.sum()) == 1
    assert stats["duplicate_groups"] == 1
    assert stats["rows_removed"] == 1
    assert stats["conflict_groups"] == 0


def test_a_conflicting_duplicate_keeps_the_first_value_and_is_counted():
    stamps = pd.Series(pd.to_datetime(["2020-01-01 00:00"] * 2))
    values = pd.Series([7.0, 99.0])
    keep, stats = clean.duplicate_report(stamps, values)
    assert int(keep.sum()) == 1
    assert stats["conflict_groups"] == 1
    assert stats["conflict_rows_removed"] == 1


def test_the_first_reading_in_timestamp_order_wins_a_conflict():
    frame = _cleaned(
        ["2020-01-01 02:00", "2020-01-01 02:00", "2020-01-01 00:00"],
        [99.0, 12.0, 5.0],
    )
    kept = frame.loc[frame["value"].notna(), "value"].round(1).tolist()
    # 00:00 keeps 5.0; the 02:00 conflict keeps the first row as supplied (99.0),
    # and the value is never averaged into 55.5.
    assert kept == [5.0, 99.0]


# ---------------------------------------------------------------- sentinel
def test_a_ceiling_value_is_flagged_and_kept_unchanged():
    frame = _cleaned(["2020-01-01 00:00"], [999.99])
    row = frame.loc[frame["is_sentinel"]].iloc[0]
    assert row["value"] == pytest.approx(999.99)
    assert not row["is_out_of_range"]


def test_a_real_high_reading_of_997_51_is_not_a_sentinel():
    frame = _cleaned(["2020-01-01 00:00"], [997.51])
    assert not frame["is_sentinel"].any()
    assert frame["value"].notna().sum() == 1


# ---------------------------------------------------------------- stuck runs
def test_a_stuck_run_is_flagged_and_the_value_kept():
    frame = _cleaned(
        [f"2020-01-01 {hour:02d}:00" for hour in range(6)],
        [42.0] * 6,
    )
    assert frame["is_stuck"].sum() == 6
    assert frame["value"].iloc[0] == pytest.approx(42.0)


def test_a_short_repeat_is_not_a_stuck_run():
    frame = _cleaned([f"2020-01-01 {hour:02d}:00" for hour in range(5)], [42.0] * 5)
    assert not frame["is_stuck"].any()


def test_a_missing_hour_breaks_a_stuck_run():
    # Four hours, one absent hour, four hours: two runs of four, not one of eight.
    frame = _cleaned(
        ["2020-01-01 00:00", "2020-01-01 01:00", "2020-01-01 02:00", "2020-01-01 03:00",
         "2020-01-01 05:00", "2020-01-01 06:00", "2020-01-01 07:00", "2020-01-01 08:00"],
        [42.0] * 8,
    )
    assert not frame["is_stuck"].any()


# ---------------------------------------------------------------- range
def test_a_negative_reading_is_emptied_and_flagged_never_floored_to_zero():
    frame = _cleaned(["2020-01-01 00:00"], [-3.5])
    row = frame.iloc[0]
    assert pd.isna(row["value"])
    assert bool(row["is_out_of_range"])
    assert not bool(row["is_missing"])


def test_a_value_above_the_plausible_ceiling_is_flagged_and_kept():
    frame = _cleaned(["2020-01-01 00:00"], [2500.0])
    row = frame.iloc[0]
    assert bool(row["is_out_of_range"])
    assert row["value"] == pytest.approx(2500.0)


# ---------------------------------------------------------------- weather
def test_weather_keeps_its_utc_index_and_gains_a_missing_flag(tmp_path, temp_config):
    directory = temp_config.paths.raw / "openmeteo" / "reanalysis"
    directory.mkdir(parents=True, exist_ok=True)
    stamps = pd.date_range("2020-01-01", periods=24, freq="h", tz="UTC")
    frame = pd.DataFrame({"time": stamps, "temperature_2m": np.arange(24, dtype="float64")})
    frame.to_parquet(directory / "2020.parquet", index=False)

    entry = clean.clean_weather_series(temp_config, "reanalysis", 2020)
    cleaned = pd.read_parquet(temp_config.paths.interim / "weather" / "reanalysis" / "2020.parquet")
    assert entry["rows_in"] == 24
    assert len(cleaned) == 8784
    assert cleaned["is_missing"].sum() == 8784 - 24
    assert str(cleaned["timestamp_utc"].dtype) == "datetime64[us, UTC]"
    assert cleaned["temperature_2m"].iloc[0] == pytest.approx(0.0)


# ---------------------------------------------------------------- the pipeline
def _write_raw_air(config, *, hours: int = 48) -> None:
    directory = config.paths.raw / "xkdr" / "site_113" / "PM2.5" / "2020"
    directory.mkdir(parents=True, exist_ok=True)
    stamps = [f"2020-06-{1 + hour // 24:02d} {hour % 24:02d}:00" for hour in range(hours)]
    raw_frame(stamps, [50.0 + hour for hour in range(hours)]).to_parquet(
        directory / "06.parquet", index=False
    )


def test_the_pipeline_writes_the_documented_layout(temp_config):
    _write_raw_air(temp_config)
    manifest_path = clean.run(temp_config, quiet=True)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    air = [entry for entry in manifest["files"] if entry["layer"] == "air"]
    assert len(air) == 1
    assert air[0]["path"] == "interim/air/site_113/PM2.5/2020.parquet"
    assert (temp_config.paths.interim / "air" / "site_113" / "PM2.5" / "2020.parquet").is_file()


def test_cleaning_twice_produces_identical_bytes(temp_config):
    """Idempotence: a second run must not change a single byte or a checksum."""
    _write_raw_air(temp_config)
    first = json.loads(clean.run(temp_config, quiet=True).read_text(encoding="utf-8"))
    second = json.loads(clean.run(temp_config, quiet=True).read_text(encoding="utf-8"))
    assert first["files"] == second["files"]
    assert [entry["sha256"] for entry in first["files"]] == [
        entry["sha256"] for entry in second["files"]
    ]


def test_the_manifest_records_the_source_file_and_the_counts(temp_config):
    _write_raw_air(temp_config)
    manifest = json.loads(clean.run(temp_config, quiet=True).read_text(encoding="utf-8"))
    entry = manifest["files"][0]
    assert entry["source_files"] == ["raw/xkdr/site_113/PM2.5/2020/06.parquet"]
    assert entry["rows_in"] == 48
    assert entry["grid_hours"] == 8784
    assert entry["observed_hours"] == 48
    assert entry["missing_hours"] == 8784 - 48
