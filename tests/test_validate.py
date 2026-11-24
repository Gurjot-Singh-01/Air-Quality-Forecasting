"""Validation: the checks, and the report's promise not to summarise the test window."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from airquality import clean, validate


def _raw(stamps: list[str], values: list[float]) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "station_id": pd.Series(["site_113"] * len(stamps), dtype="str"),
            "parameter_name": pd.Series(["PM2.5"] * len(stamps), dtype="str"),
            "unit": pd.Series(["µg/m³"] * len(stamps), dtype="str"),
            "collected_at": pd.to_datetime(pd.Series(stamps)),
            "value": pd.Series(values, dtype="float32"),
        }
    )


# ---------------------------------------------------------------- the checks
def test_validate_raw_returns_one_row_per_check_with_counts(config):
    frame = _raw(
        ["2020-01-01 00:00", "2020-01-01 01:00", "2020-01-01 01:00", "2020-01-01 02:00",
         "2020-01-01 04:00"],
        [10.0, 11.0, 11.0, -2.0, 999.99],
    )
    table = validate.validate_raw(frame, config=config)
    counts = dict(zip(table["check"], table["count"], strict=True))
    assert counts["unit_not_ugm3"] == 0
    assert counts["duplicate_timestamps"] == 1
    assert counts["negative_values"] == 1
    assert counts["sentinel_values"] == 1
    assert counts["missing_hours_in_span"] == 1  # 03:00 never reported


def test_validate_raw_counts_conflicts_separately_from_duplicates(config):
    frame = _raw(
        ["2020-01-01 00:00", "2020-01-01 00:00"], [10.0, 20.0]
    )
    table = validate.validate_raw(frame, config=config)
    counts = dict(zip(table["check"], table["count"], strict=True))
    assert counts["duplicate_timestamps"] == 1
    assert counts["conflicting_duplicates"] == 1


def test_validate_raw_flags_an_impossible_hour_on_hour_jump(config):
    frame = _raw(["2020-01-01 00:00", "2020-01-01 01:00"], [10.0, 900.0])
    table = validate.validate_raw(frame, config=config)
    counts = dict(zip(table["check"], table["count"], strict=True))
    assert counts["impossible_jumps"] == 1


def test_validate_raw_does_not_modify_the_frame(config):
    frame = _raw(["2020-01-01 00:00"], [-5.0])
    validate.validate_raw(frame, config=config)
    assert frame["value"].iloc[0] == pytest.approx(-5.0)


# ---------------------------------------------------------------- the report
def _write_raw_with_a_test_window_sentinel(config) -> None:
    directory = config.paths.raw / "xkdr" / "site_113" / "PM2.5" / "2020"
    directory.mkdir(parents=True, exist_ok=True)
    training = _raw(
        [f"2020-06-{day:02d} {hour:02d}:00" for day in (1, 2) for hour in range(24)],
        [50.0 + hour for hour in range(48)],
    )
    training.loc[0, "value"] = 999.99
    training.to_parquet(directory / "06.parquet", index=False)

    test_dir = config.paths.raw / "xkdr" / "site_113" / "PM2.5" / "2024"
    test_dir.mkdir(parents=True, exist_ok=True)
    _raw(["2024-06-01 00:00"], [999.99]).to_parquet(test_dir / "06.parquet", index=False)

    weather_dir = config.paths.raw / "openmeteo" / "reanalysis"
    weather_dir.mkdir(parents=True, exist_ok=True)
    hours = pd.date_range("2020-06-01", periods=48, freq="h", tz="UTC")
    weather = pd.DataFrame(
        {
            "time": hours,
            "temperature_2m": np.linspace(30.0, 34.0, len(hours)),
            "relative_humidity_2m": np.linspace(40.0, 60.0, len(hours)),
            "wind_speed_10m": np.linspace(2.0, 8.0, len(hours)),
            "wind_direction_10m": np.linspace(180.0, 220.0, len(hours)),
            "precipitation": np.zeros(len(hours)),
            "pressure_msl": np.linspace(1000.0, 1005.0, len(hours)),
        }
    )
    weather.to_parquet(weather_dir / "2020.parquet", index=False)


def test_the_report_is_written_from_the_files(temp_config):
    _write_raw_with_a_test_window_sentinel(temp_config)
    clean.run(temp_config, quiet=True)
    destination = validate.run(temp_config)
    text = destination.read_text(encoding="utf-8")
    assert destination.name == "validation_report.md"
    assert "| site_113 | 2020 | 1 |" in text  # the training sentinel, counted
    assert "18:30:00+00:00" in text  # the IST to UTC proof, computed
    assert "Coverage is unchanged" in text


def test_the_report_states_that_no_test_window_statistic_was_computed(temp_config):
    _write_raw_with_a_test_window_sentinel(temp_config)
    clean.run(temp_config, quiet=True)
    text = validate.run(temp_config).read_text(encoding="utf-8")
    assert "No statistic on test-window PM2.5 values is computed" in text


def test_a_test_window_year_never_reaches_the_tables(temp_config):
    """The 2024 sentinel exists on disk; it must not appear as a counted row."""
    _write_raw_with_a_test_window_sentinel(temp_config)
    clean.run(temp_config, quiet=True)
    text = validate.run(temp_config).read_text(encoding="utf-8")
    assert "| site_113 | 2024 |" not in text


def test_the_report_records_the_purge_gap_finding(temp_config):
    _write_raw_with_a_test_window_sentinel(temp_config)
    clean.run(temp_config, quiet=True)
    text = validate.run(temp_config).read_text(encoding="utf-8")
    assert "purge gap of **zero hours**" in text
    assert "strictly before `test_start - h hours`" in text


def test_the_numbers_json_is_written_for_recomputation(temp_config):
    _write_raw_with_a_test_window_sentinel(temp_config)
    clean.run(temp_config, quiet=True)
    validate.run(temp_config)
    numbers = temp_config.paths.reports / "validation" / "validation_numbers.json"
    assert numbers.is_file()
    assert '"coverage_defects": 0' in numbers.read_text(encoding="utf-8")
