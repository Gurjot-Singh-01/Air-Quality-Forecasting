"""The EDA measures, pinned against hand-computed answers on synthetic data."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from airquality import clean, eda


def _grid_frame(year: int, values: np.ndarray, config) -> pd.DataFrame:
    grid = clean.hourly_grid(year, config.local_timezone)
    assert len(grid) == len(values)
    return pd.DataFrame(
        {
            "timestamp_utc": grid,
            "value": values.astype("float32"),
            "is_missing": np.zeros(len(values), dtype=bool),
        }
    )


# ---------------------------------------------------------------- persistence
def test_autocorrelation_of_a_24_hour_cycle_is_one_at_one_day_and_minus_one_at_half():
    hours = np.arange(240)
    values = pd.Series(np.sin(2 * np.pi * hours / 24))
    curve = eda.autocorrelation(values, lags=(12, 24))
    assert curve.loc[24] == pytest.approx(1.0, abs=0.01)
    assert curve.loc[12] == pytest.approx(-1.0, abs=0.01)


def test_persistence_falls_off_with_lag_on_a_mixing_series():
    # A slow-mixing series: r(1) is high and r(50) is close to nothing. (A faster
    # mixing series also decays, but by lag 10 both values sit inside the noise and
    # the ordering of two near-zero numbers is not a property worth asserting.)
    rng = np.random.default_rng(42)
    values = np.zeros(2000)
    for index in range(1, 2000):
        values[index] = 0.95 * values[index - 1] + rng.normal()
    curve = eda.autocorrelation(pd.Series(values), lags=(1, 10, 50))
    assert curve.loc[1] > 0.8
    assert curve.loc[1] > curve.loc[10] > curve.loc[50]
    assert curve.loc[50] < 0.3


def test_first_lag_below_finds_the_first_crossing():
    curve = pd.Series({1: 0.9, 2: 0.5, 3: 0.1, 4: 0.15})
    assert eda.first_lag_below(curve, 0.2) == 3


def test_first_lag_below_returns_none_when_the_curve_never_crosses():
    curve = pd.Series({1: 0.9, 2: 0.8})
    assert eda.first_lag_below(curve, 0.2) is None


# ---------------------------------------------------------------- shape
def test_monthly_profile_uses_the_local_month_not_the_utc_one(config):
    # 2020-01-31 18:30 UTC is 2020-02-01 00:00 IST: the local month is February.
    grid = pd.DatetimeIndex(pd.to_datetime(["2020-01-31 18:30", "2020-01-31 19:30"], utc=True))
    frame = pd.DataFrame({"timestamp_utc": grid, "value": [1.0, 3.0], "is_missing": False})
    monthly = eda.monthly_profile(frame, config)
    assert list(monthly.index) == [2]
    assert monthly.loc[2, "median"] == pytest.approx(2.0)


def test_diurnal_profile_reports_the_local_hour(config):
    grid = pd.DatetimeIndex(pd.to_datetime(["2020-01-31 18:30", "2020-01-31 19:30"], utc=True))
    frame = pd.DataFrame({"timestamp_utc": grid, "value": [1.0, 3.0], "is_missing": False})
    diurnal = eda.diurnal_profile(frame, config)
    assert list(diurnal.index) == [0, 1]


def test_seasonal_profile_uses_the_configured_seasons(config):
    grid = clean.hourly_grid(2020, config.local_timezone)
    frame = _grid_frame(2020, np.ones(len(grid)), config)
    seasonal = eda.seasonal_profile(frame, config)
    assert set(seasonal.index) == set(config.seasons)
    assert seasonal["median"].to_numpy() == pytest.approx(1.0)


# ---------------------------------------------------------------- regional
def test_cross_station_correlation_pairs_on_the_utc_instant(config):
    grid = clean.hourly_grid(2020, config.local_timezone)[:48]
    left = pd.DataFrame(
        {"timestamp_utc": grid, "value": np.arange(48.0, dtype="float32"),
         "is_missing": False}
    )
    right = left.assign(value=(np.arange(48.0) * 2 + 5).astype("float32"))
    matrix = eda.cross_station_correlation({"site_113": left, "site_115": right})
    assert matrix.loc["site_113", "site_115"] == pytest.approx(1.0)


def test_missing_hours_are_excluded_from_the_correlation(config):
    grid = clean.hourly_grid(2020, config.local_timezone)[:48]
    left = pd.DataFrame(
        {"timestamp_utc": grid, "value": np.arange(48.0, dtype="float32"),
         "is_missing": False}
    )
    flags = np.zeros(48, dtype=bool)
    flags[:24] = True
    right = pd.DataFrame(
        {"timestamp_utc": grid, "value": np.arange(48.0, dtype="float32"), "is_missing": flags}
    )
    matrix = eda.cross_station_correlation({"a": left, "b": right})
    assert matrix.loc["a", "b"] == pytest.approx(1.0)


# ---------------------------------------------------------------- missingness
def test_missingness_by_month_is_a_share_not_a_count(config):
    grid = clean.hourly_grid(2020, config.local_timezone)
    flags = np.zeros(len(grid), dtype=bool)
    flags[: 24 * 31] = True  # every hour of January
    frame = _grid_frame(2020, np.ones(len(grid)), config).assign(is_missing=flags)
    shares = eda.missingness_by_month(frame, config)
    assert shares.loc[1] == pytest.approx(1.0)
    assert shares.loc[7] == pytest.approx(0.0)


# ---------------------------------------------------------------- training rows
def test_training_rows_counts_origins_targets_and_full_history(config):
    grid = clean.hourly_grid(2020, config.local_timezone)[:400]
    frame = pd.DataFrame(
        {"timestamp_utc": grid, "value": np.ones(400, dtype="float32"),
         "is_missing": False}
    )
    counts = eda.training_rows(frame, 24, config=config)
    assert counts["origins"] == 400
    assert counts["pairs"] == 400 - 24
    # Origins run from index 168 (full history behind) to index 375 (24 h of target
    # still ahead), so 208 rows, not 209: both ends are inclusive but the interval
    # is 375 - 168 + 1.
    assert counts["full_history"] == 400 - 168 - 24
    assert counts["max_lag"] == max(config.lags)


def test_training_rows_excludes_origins_whose_target_crosses_the_window(config):
    """The last training day cannot supply a 24-h target without entering the window."""
    grid = pd.date_range("2023-08-01 18:30", periods=24 * 30, freq="h", tz="UTC")
    frame = pd.DataFrame(
        {"timestamp_utc": grid, "value": np.ones(len(grid), dtype="float32"),
         "is_missing": False}
    )
    counts = eda.training_rows(frame, 24, config=config)
    assert counts["origins"] < len(grid)
    assert counts["origins"] == len(grid) - 24
