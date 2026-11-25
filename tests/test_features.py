"""The feature builder: blocks, flags, missingness, and the long-lag switch."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from airquality import clean, features


def test_a_frame_that_is_not_an_hourly_grid_is_refused(synthetic_layer):
    """Catches a gap that would make ``shift(k)`` mean ``k rows``."""
    config = synthetic_layer
    frame = clean.read_interim_series(config, "site_113", "PM2.5").drop(index=[5, 6])
    with pytest.raises(features.FeatureError, match="hourly grid"):
        features.build_features(frame, horizon=1, tier="W0", config=config)


def test_missing_hours_are_never_filled(synthetic_layer):
    config = synthetic_layer
    frame = clean.read_interim_series(config, "site_113", "PM2.5")
    built = features.build_features(frame, horizon=1, tier="W0", config=config)

    assert built.loc[100, "missing_flag"] == 1
    assert built.loc[100, "hours_since_observation"] == 1.0
    assert built.loc[101, "hours_since_observation"] == 2.0
    assert built.loc[102, "hours_since_observation"] == 0.0  # it is itself observed
    assert built.loc[102, "missing_flag"] == 0
    assert np.isnan(built.loc[102, "lag_1"])  # row 101 was never observed
    assert np.isnan(built.loc[102, "lag_2"])  # row 100 either
    assert not np.isnan(built.loc[102, "lag_3"])  # row 99 was


def test_a_censored_reading_is_masked_as_a_feature_and_excluded_as_a_target(synthetic_layer):
    """The configured decision: 999.99 is a ceiling, not a concentration."""
    config = synthetic_layer
    frame = clean.read_interim_series(config, "site_113", "PM2.5")
    built = features.build_features(frame, horizon=1, tier="W0", config=config)

    assert np.isnan(built.loc[301, "lag_1"])  # row 300 is censored -> masked
    assert np.isnan(built.loc[299, features.TARGET_COLUMN])  # target 300 excluded
    # The value itself is untouched in the cleaned layer: nothing was deleted.
    assert frame.loc[300, "value"] == pytest.approx(999.99, rel=1e-6)
    assert bool(frame.loc[300, "is_sentinel"]) is True


def test_a_trailing_window_is_summarised_over_observed_hours_only(synthetic_layer):
    """Catches a window mean that silently fills gaps with something."""
    config = synthetic_layer
    frame = clean.read_interim_series(config, "site_113", "PM2.5")
    built = features.build_features(frame, horizon=1, tier="W0", config=config)
    values = frame["value"].to_numpy(dtype="float64")

    # Rows 100 and 101 are missing. The 3-hour window at row 102 holds one value;
    # at row 103 it holds two, and the share column says so.
    assert built.loc[102, "roll_mean_3"] == pytest.approx(values[102], rel=1e-6)
    assert built.loc[102, "obs_share_3"] == pytest.approx(1.0 / 3.0)
    assert built.loc[103, "roll_mean_3"] == pytest.approx(
        (values[102] + values[103]) / 2.0, rel=1e-6
    )
    assert built.loc[103, "obs_share_3"] == pytest.approx(2.0 / 3.0)


def test_dropping_the_long_lags_is_one_switch(synthetic_layer):
    config = synthetic_layer
    kept = features.feature_plan(config, tier="W0", horizon=24)
    dropped = features.feature_plan(config, tier="W0", horizon=24, drop_long_lags=True)
    assert 168 in kept.lags and 168 in kept.windows
    assert 168 not in dropped.lags and 168 not in dropped.windows
    assert len(dropped.feature_columns) < len(kept.feature_columns)
    assert "lag_168" not in dropped.feature_columns


def test_the_long_lag_column_is_the_one_the_row_counts_measure(synthetic_layer):
    config = synthetic_layer
    frame = clean.read_interim_series(config, "site_113", "PM2.5")
    counts = features.row_counts(frame, 24, config=config)
    assert counts["origins"] >= counts["pairs"] >= counts["full_history"]
    assert counts["full_history"] >= counts["complete"] or counts["complete"] == 0
    assert counts["max_lag"] == 168


def test_the_matrix_window_is_applied_to_the_origin(synthetic_layer):
    config = synthetic_layer
    frame = clean.read_interim_series(config, "site_113", "PM2.5")
    stamps = pd.DatetimeIndex(frame[features.AIR_COLUMN])
    start, end = stamps[200], stamps[300]
    matrix = features.matrix(frame, horizon=1, tier="W0", config=config, window=(start, end))
    assert matrix[features.AIR_COLUMN].min() >= start
    assert matrix[features.AIR_COLUMN].max() < end
    assert (matrix["y"] >= 0).all()


def test_the_tier_blocks_are_separate_and_named(synthetic_layer):
    config = synthetic_layer
    frame = clean.read_interim_series(config, "site_113", "PM2.5")
    w0 = features.build_features(frame, horizon=1, tier="W0", config=config)
    w1 = features.build_features(frame, horizon=1, tier="W1", config=config)
    assert not [name for name in w0.columns if name.startswith("w1_")]
    assert [name for name in w1.columns if name.startswith("w1_")]
    assert set(w0.columns) < set(w1.columns)
