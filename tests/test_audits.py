"""The audit measures, pinned against hand-computed answers.

These functions decide what the project claims about coverage, gaps and stuck
sensors, so each one is tested on a synthetic frame whose answer was worked out by
hand rather than by the function under test.
"""

from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from airquality import audit_air, audit_weather_tiers


def _hours(stamps: list[str]) -> pd.Series:
    return pd.to_datetime(pd.Series(stamps))


# ---------------------------------------------------------------- gap
def test_longest_gap_counts_the_missing_hours_between_readings():
    # 00..05 present, then 09: hours 06, 07 and 08 are missing.
    stamps = _hours(["2024-01-01 00:00", "2024-01-01 01:00", "2024-01-01 02:00",
                     "2024-01-01 03:00", "2024-01-01 04:00", "2024-01-01 05:00",
                     "2024-01-01 09:00"])
    assert audit_air.longest_gap_hours(stamps) == 3


def test_a_complete_hourly_series_has_no_gap():
    stamps = _hours([f"2024-01-01 {hour:02d}:00" for hour in range(24)])
    assert audit_air.longest_gap_hours(stamps) == 0


def test_duplicates_and_disorder_do_not_create_a_gap():
    stamps = _hours(["2024-01-01 01:00", "2024-01-01 00:00", "2024-01-01 01:00"])
    assert audit_air.longest_gap_hours(stamps) == 0


# ---------------------------------------------------------------- daily usability
def test_days_with_eighteen_hours_are_counted_not_days_with_any_hour():
    stamps = _hours(
        [f"2024-01-01 {hour:02d}:00" for hour in range(18)]      # exactly 18 -> counts
        + [f"2024-01-02 {hour:02d}:00" for hour in range(17)]    # 17 -> does not
    )
    assert audit_air.days_with_at_least_hours(stamps) == 1


def test_duplicated_hours_do_not_inflate_the_daily_count():
    # 12 distinct hours, each duplicated: still 12, not 18.
    stamps = _hours([f"2024-01-01 {hour:02d}:00" for hour in range(12)] * 2)
    assert audit_air.days_with_at_least_hours(stamps) == 0


def test_winter_days_are_restricted_to_december_january_february():
    stamps = _hours(
        [f"2024-01-05 {hour:02d}:00" for hour in range(18)]
        + [f"2024-07-05 {hour:02d}:00" for hour in range(18)]
    )
    assert audit_air.days_with_at_least_hours(stamps) == 2
    assert audit_air.winter_days_with_at_least_hours(stamps) == 1


# ---------------------------------------------------------------- stuck sensor
def test_longest_identical_run_finds_a_stuck_sensor():
    values = pd.Series([1, 1, 1, 2, 2, 3, 3, 3, 3])
    assert audit_air.longest_identical_run(values) == 4


def test_missing_values_break_a_run_rather_than_joining_it():
    values = pd.Series([7, 7, None, 7, 7])
    assert audit_air.longest_identical_run(values) == 2


def test_an_all_missing_series_has_no_run():
    assert audit_air.longest_identical_run(pd.Series([None, None])) == 0


# ---------------------------------------------------------------- timestamps
def test_non_monotonic_rows_are_counted():
    stamps = _hours(["2024-01-01 00:00", "2024-01-01 01:00", "2024-01-01 00:00"])
    assert audit_air.non_monotonic_count(stamps) == 1


# ---------------------------------------------------------------- per-year stats
def test_year_stats_coverage_is_rows_over_the_hours_in_that_year():
    frame = pd.DataFrame(
        {
            "collected_at": pd.to_datetime(pd.date_range("2024-06-01", periods=4392, freq="h")),
            "value": 50.0,
            "unit": "µg/m³",
        }
    )
    stats = audit_air.year_stats(frame, 2024, station_id="site_113", parameter="PM2.5")
    assert stats.hours_expected == 8784  # leap year
    assert stats.rows == 4392
    assert stats.coverage == pytest.approx(0.5)
    assert stats.units == ("µg/m³",)
    assert stats.minimum == stats.maximum == 50.0
    assert stats.negative_values == 0


def test_monthly_coverage_reports_each_month_separately():
    # Every hour of November 2023 (30 days), nothing in December.
    frame = pd.DataFrame(
        {"collected_at": pd.to_datetime(pd.date_range("2023-11-01", periods=720, freq="h"))}
    )
    months = audit_air.coverage_by_month(frame, date(2023, 11, 1), date(2023, 12, 31))
    assert [entry["period"] for entry in months] == ["2023-11", "2023-12"]
    assert months[0]["rows"] == 720
    assert months[0]["coverage"] == pytest.approx(1.0)
    assert months[1]["rows"] == 0


def test_negative_values_are_counted_because_pm25_cannot_be_negative():
    frame = pd.DataFrame(
        {
            "collected_at": pd.to_datetime(pd.date_range("2024-01-01", periods=3, freq="h")),
            "value": [5.0, -1.0, -2.0],
            "unit": "µg/m³",
        }
    )
    stats = audit_air.year_stats(frame, 2024, station_id="site_113", parameter="PM2.5")
    assert stats.negative_values == 2
    assert stats.minimum == -2.0


# ---------------------------------------------------------------- weather comparison
def test_identical_series_report_every_hour_as_identical():
    frame = pd.DataFrame(
        {
            "time": pd.date_range("2024-01-01", periods=24, freq="h", tz="UTC"),
            "temperature_2m": [10.0] * 24,
        }
    )
    comparison = audit_weather_tiers.compare(frame, frame.copy(), ["temperature_2m"])[0]
    assert comparison.rows == 24
    assert comparison.identical == 24
    assert comparison.mean_abs_diff == 0.0


def test_a_constant_offset_is_never_counted_as_identical():
    left = pd.DataFrame(
        {
            "time": pd.date_range("2024-01-01", periods=24, freq="h", tz="UTC"),
            "temperature_2m": [10.0] * 24,
        }
    )
    right = left.assign(temperature_2m=[11.0] * 24)
    comparison = audit_weather_tiers.compare(left, right, ["temperature_2m"])[0]
    assert comparison.identical == 0
    assert comparison.mean_abs_diff == pytest.approx(1.0)
    assert comparison.mean_diff == pytest.approx(-1.0)


def test_lead_distribution_counts_only_uniquely_matched_hours():
    matched = pd.DataFrame(
        {
            "valid_time": pd.date_range("2026-05-01", periods=5, freq="h", tz="UTC"),
            "lead_hours": [0, 1, 1, 2, None],
            "n_matches": [1, 1, 1, 1, 0],
        }
    )
    distribution = audit_weather_tiers.lead_distribution(matched)
    assert distribution.to_dict() == {0: 1, 1: 2, 2: 1}
