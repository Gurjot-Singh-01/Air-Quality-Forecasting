"""The leakage tests: the reason anyone will believe the final number.

Each test names the failure it catches. If one of them fails, the builder is wrong --
never the test.
"""

from __future__ import annotations

import pandas as pd
import pytest

from airquality import baselines, clean, features, guard, splits


def test_no_feature_uses_data_after_the_origin(synthetic_layer):
    """Catches a feature built from ``t + 1`` or any forward-looking window.

    The frame's values after the origin are replaced with a wild number; every
    feature at the origin must be unchanged, while the *target* must change -- which
    proves the corruption really was applied and the equality is not vacuous.
    """
    config = synthetic_layer
    frame = clean.read_interim_series(config, "site_113", "PM2.5")
    cut = 400
    base = features.build_features(frame, horizon=1, tier="W1", config=config)

    corrupted = frame.copy()
    corrupted.loc[cut + 1 :, "value"] = 5000.0
    altered = features.build_features(corrupted, horizon=1, tier="W1", config=config)

    assert base.loc[cut, features.TARGET_COLUMN] != altered.loc[cut, features.TARGET_COLUMN]
    engineered = [
        name
        for name in base.columns
        if name not in {features.TARGET_COLUMN, features.TARGET_TIME_COLUMN}
    ]
    pd.testing.assert_series_equal(
        base.loc[cut, engineered], altered.loc[cut, engineered], check_names=False
    )


def test_a_single_column_built_from_the_next_hour_would_fail_that_check(synthetic_layer):
    """The teeth: one deliberately leaky column breaks the structural test.

    Without this, ``test_no_feature_uses_data_after_the_origin`` could pass on a
    builder that was broken in a way the corruption did not reach.
    """
    config = synthetic_layer
    frame = clean.read_interim_series(config, "site_113", "PM2.5")
    cut = 400
    base = features.build_features(frame, horizon=1, tier="W0", config=config)
    leaky = base.copy()
    # The bug this guards against: a "lag" implemented as a forward shift.
    leaky["lag_1"] = frame["value"].shift(-1).to_numpy(dtype="float64")

    corrupted = frame.copy()
    corrupted.loc[cut + 1 :, "value"] = 5000.0
    altered = features.build_features(corrupted, horizon=1, tier="W0", config=config)
    assert leaky.loc[cut, "lag_1"] != altered.loc[cut, "lag_1"]
    assert base.loc[cut, "lag_1"] == altered.loc[cut, "lag_1"]


def test_no_training_target_falls_inside_the_test_window(config, training_origin_grid):
    """Catches the zero-hour purge gap the configuration leaves behind.

    Data-independent by construction: the origin index comes from the configuration,
    not from the cleaned series, so this test runs on a fresh checkout and can never
    skip for a missing layer. If the rule were relaxed to ``origin + horizon <=
    boundary``, the boundary hour's target would land inside the frozen window and
    this fails.
    """
    origins = training_origin_grid
    start, _ = guard.test_window_bounds(config)
    for horizon in range(config.horizon_min, config.horizon_max + 1):
        admissible = splits.admissible_origins(origins, config, horizon)
        targets = origins + pd.Timedelta(hours=horizon)
        assert bool((targets[admissible] < start).all())
        assert int((targets[~admissible] < start).sum()) == 0
    # The mask has teeth: the frozen window's first hour is in the index, and no
    # horizon may use it as an origin.
    assert origins[-1] == start
    for horizon in range(config.horizon_min, config.horizon_max + 1):
        assert not splits.admissible_origins(origins[-1:], config, horizon).any()


def test_the_purge_gap_is_applied_between_folds(config):
    """Catches a walk-forward loop that forgets its own purge."""
    for fold in splits.walk_forward_folds(config):
        splits.assert_purged(fold, config)
        for horizon in range(config.horizon_min, config.horizon_max + 1):
            last = splits.last_admissible_origin(config, horizon, before=fold.val_start)
            assert fold.train_end <= last


def test_the_oracle_tier_is_never_a_feature(config):
    """W3 is future reanalysis: it has no plan, no column and no toggle."""
    assert config.weather_tiers["W3"].allowed is False
    assert config.weather_tiers["W3"].oracle_only is True
    with pytest.raises(features.FeatureError, match="oracle"):
        features.feature_plan(config, tier="W3", horizon=1)
    for tier in features.TIER_IDS:
        plan = features.feature_plan(config, tier=tier, horizon=1)
        assert not [name for name in plan.feature_columns if name.startswith("w3_")]


def test_w2_features_exist_only_inside_the_lead(synthetic_layer):
    """GFS 5 h (measured), JMA 11 h (inferred). Beyond the lead: no W2 columns."""
    config = synthetic_layer
    gfs_inside = features.feature_plan(config, tier="W2", horizon=5, w2_model="gfs_seamless")
    gfs_outside = features.feature_plan(config, tier="W2", horizon=6, w2_model="gfs_seamless")
    jma_inside = features.feature_plan(config, tier="W2", horizon=11, w2_model="jma_seamless")
    jma_outside = features.feature_plan(config, tier="W2", horizon=12, w2_model="jma_seamless")

    assert gfs_inside.w2 and not gfs_outside.w2
    assert jma_inside.w2 and not jma_outside.w2

    frame = clean.read_interim_series(config, "site_113", "PM2.5")
    built = features.build_features(frame, horizon=6, tier="W2", config=config)
    assert not [name for name in built.columns if name.startswith("w2_")]


def test_w2_columns_come_from_the_archive_not_from_future_observations(synthetic_layer):
    """Catches a W2 block built from the future *measurements* instead of the forecast.

    A W2 column may read ``t + h`` -- that is what a forecast is -- but it must read
    the archived forecast for that hour, not the station's own reading of it. The
    corruption test is the sharp version: replacing every air value after the origin
    with 5000 must leave the W2 block untouched, while the target changes.
    """
    config = synthetic_layer
    frame = clean.read_interim_series(config, "site_113", "PM2.5")
    cut = 400
    base = features.build_features(frame, horizon=3, tier="W2", config=config)
    w2 = [name for name in base.columns if name.startswith("w2_")]
    assert w2, "W2 at h=3 is inside the measured 5 h lead, so the block must exist"

    corrupted = frame.copy()
    corrupted.loc[cut + 1 :, "value"] = 5000.0
    altered = features.build_features(corrupted, horizon=3, tier="W2", config=config)
    assert base.loc[cut, features.TARGET_COLUMN] != altered.loc[cut, features.TARGET_COLUMN]
    pd.testing.assert_series_equal(base.loc[cut, w2], altered.loc[cut, w2], check_names=False)

    # And the value really is the archived forecast for the target hour.
    target = base.loc[cut, features.TARGET_TIME_COLUMN]
    weather = clean.read_interim_weather(config, "forecast_model").set_index("timestamp_utc")
    mapped = clean.map_air_to_weather_hour(pd.Series([target])).iloc[0]
    assert base.loc[cut, "w2_temperature_2m"] == pytest.approx(
        float(weather.loc[mapped, "temperature_2m"])
    )


def test_no_tier_ever_produces_a_w3_column(synthetic_layer):
    """W3 is future reanalysis: it must not exist as a feature, at any horizon."""
    config = synthetic_layer
    for tier in features.TIER_IDS:
        for horizon in range(config.horizon_min, config.horizon_max + 1):
            plan = features.feature_plan(config, tier=tier, horizon=horizon)
            assert not [name for name in plan.feature_columns if name.startswith("w3_")]
    frame = clean.read_interim_series(config, "site_113", "PM2.5")
    for tier in features.TIER_IDS:
        built = features.build_features(frame, horizon=24, tier=tier, config=config)
        assert not [name for name in built.columns if name.startswith("w3_")]


def test_the_w2_block_is_present_inside_the_lead(synthetic_layer):
    """The inverse of the empty-beyond-the-lead test: the block cannot vanish."""
    config = synthetic_layer
    from airquality import models

    plan = features.feature_plan(config, tier="W2", horizon=5, w2_model="gfs_seamless")
    expected = features.weather_value_columns(config.weather_variables, "w2")
    assert plan.w2 == expected
    frame = clean.read_interim_series(config, "site_113", "PM2.5")
    built = features.build_features(frame, horizon=5, tier="W2", config=config)
    present = [name for name in built.columns if name.startswith("w2_")]
    assert present == list(expected)
    assert models.finite_mask(built, present).any()


def test_the_deployable_prediction_beyond_the_lead_is_the_w1_prediction_unchanged():
    """Catches a W2 framing that quietly reuses or imputes a W2 value past the lead."""
    origins = pd.date_range("2023-01-01 00:00", periods=2, freq="h", tz="UTC")
    horizons = list(range(1, 13))
    rows = [
        (origin, origin + pd.Timedelta(hours=horizon), horizon)
        for origin in origins
        for horizon in horizons
    ]
    base = pd.DataFrame(
        rows, columns=["origin_utc", "target_utc", "horizon"]
    ).assign(
        y_origin=5.0,
        y=6.0,
        model="W1",
    )
    w1 = base.assign(yhat=10.0)
    w2 = base.assign(yhat=20.0, model="W2")

    combined = baselines.deployable_w2(w1, w2, lead_hours=5)
    inside = combined.loc[combined["horizon"] <= 5]
    outside = combined.loc[combined["horizon"] > 5]
    assert (inside["yhat"] == 20.0).all()
    assert (outside["yhat"] == 10.0).all()
    assert combined.loc[:, ["origin_utc", "target_utc", "y", "y_origin"]].equals(
        base.loc[:, ["origin_utc", "target_utc", "y", "y_origin"]]
    )


def test_evaluation_never_reads_the_test_window(config):
    """Catches an evaluator handed a frame that reaches into the frozen window."""
    start, _ = guard.test_window_bounds(config)
    predictions = pd.DataFrame(
        {
            "origin_utc": pd.to_datetime([start, start + pd.Timedelta(hours=1)], utc=True),
            "horizon": [1, 1],
            "model": ["persistence", "persistence"],
            "y": [10.0, 12.0],
            "y_origin": [9.0, 11.0],
            "yhat": [9.0, 11.0],
        }
    )
    from airquality import evaluate

    with pytest.raises(guard.TestWindowLeakError):
        evaluate.score(predictions, config=config)


def test_the_weather_join_uses_the_documented_mapping(synthetic_layer):
    """Catches a fresh ad-hoc join, and any join on the raw IST label."""
    config = synthetic_layer
    frame = clean.read_interim_series(config, "site_113", "PM2.5")
    built = features.build_features(frame, horizon=1, tier="W1", config=config)
    row = 500

    stamp = built.loc[row, features.AIR_COLUMN]
    mapped = clean.map_air_to_weather_hour(pd.Series([stamp])).iloc[0]
    assert mapped.hour != stamp.hour  # :30 -> :00, never the same instant
    weather = clean.read_interim_weather(config, "reanalysis").set_index("timestamp_utc")
    assert built.loc[row, "w1_temperature_2m"] == pytest.approx(
        float(weather.loc[mapped, "temperature_2m"])
    )
    # And not the value at the air hour's own clock label, which would be 30 min off
    # in one direction and 5.5 h off in the other (the naive IST-label join).
    naive_hour = stamp.floor("h")
    assert built.loc[row, "w1_temperature_2m"] != pytest.approx(
        float(weather.loc[naive_hour, "temperature_2m"])
    )
