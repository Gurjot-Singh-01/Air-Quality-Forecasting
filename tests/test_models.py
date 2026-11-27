"""The P5 candidates and strategies: what they refuse, and the rules they keep."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from airquality import clean, features, models
from airquality.config import ModelSpec


def _frame(config):
    return clean.read_interim_series(config, "site_113", "PM2.5")


def test_every_configured_candidate_builds_an_estimator(config):
    for spec in config.models.candidates:
        estimator = models.build_estimator(spec)
        assert hasattr(estimator, "fit") and hasattr(estimator, "predict")


def test_an_unknown_family_is_refused():
    with pytest.raises(models.ModelError, match="unknown model family"):
        models.build_estimator(ModelSpec(name="x", family="magic", params={}))


def test_the_design_matrix_refuses_a_nan():
    rows = pd.DataFrame({"a": [1.0, np.nan], "b": [2.0, 3.0]})
    with pytest.raises(models.ModelError, match="not finite"):
        models.design(rows, ["a", "b"])


def test_the_design_matrix_refuses_an_infinity():
    rows = pd.DataFrame({"a": [1.0, np.inf]})
    with pytest.raises(models.ModelError, match="not finite"):
        models.design(rows, ["a"])


def test_the_finite_mask_marks_the_rows_with_a_missing_history():
    rows = pd.DataFrame({"a": [1.0, np.nan, 3.0], "b": [2.0, 3.0, 4.0]})
    assert models.finite_mask(rows, ["a", "b"]).tolist() == [True, False, True]


def test_every_candidate_is_scored_on_the_same_rows(synthetic_layer):
    """The benchmark's central rule: one row set, or the comparison is not one."""
    config = synthetic_layer
    matrix = features.matrix(_frame(config), horizon=1, tier="W0", config=config)
    train = matrix.iloc[:300]
    valid = matrix.iloc[300:420]
    columns = list(features.feature_plan(config, tier="W0", horizon=1).feature_columns)

    masks = []
    for spec in config.models.candidates:
        block = models.direct_predictions(
            train, valid, spec=spec, columns=columns, horizon=1, tier="W0", fold=1
        )
        masks.append(block["yhat"].notna().to_numpy())
    assert all(np.array_equal(mask, masks[0]) for mask in masks)
    # ... and the mask is not vacuous in either direction: the sentinel at row 300
    # removes the rows whose lags reach it.
    assert masks[0].any() and not masks[0].all()


def test_the_matrix_handed_to_a_model_is_finite_at_every_tier_and_horizon(synthetic_layer):
    """The property the P4 ridge smoke test was really proving."""
    config = synthetic_layer
    frame = _frame(config)
    for tier in features.TIER_IDS:
        for horizon in (config.horizon_min, 5, config.horizon_max):
            matrix = features.matrix(frame, horizon=horizon, tier=tier, config=config)
            columns = list(
                features.feature_plan(config, tier=tier, horizon=horizon).feature_columns
            )
            finite = models.finite_mask(matrix, columns)
            assert finite.any(), (tier, horizon)
            assert np.isfinite(models.design(matrix.loc[finite], columns)).all(), (tier, horizon)


def test_the_recursive_step_one_reproduces_the_p4_builder(synthetic_layer):
    """Strategy C rests on this: at step 1 nothing has been predicted yet.

    If the roll-forward's own feature construction disagreed with the builder in
    even one column (a ddof, a min_periods, an off-by-one lag), the recursive arm
    would be measuring a different model from the direct arm.
    """
    config = synthetic_layer
    frame = _frame(config)
    base = features.build_features(frame, horizon=1, tier="W0", config=config)
    plan = features.feature_plan(config, tier="W0", horizon=1)
    values = features.origin_series(frame, config).to_numpy(dtype="float64")
    positions = np.arange(200, 260)
    forecast = np.full((len(positions), config.horizon_max), np.nan)

    step_one = models.hybrid_design(
        base, values, positions, forecast, step=1, plan=plan, max_horizon=config.horizon_max
    )
    expected = base.iloc[positions][list(plan.feature_columns)].to_numpy(dtype="float64")
    np.testing.assert_allclose(
        step_one.to_numpy(dtype="float64"), expected, rtol=1e-9, atol=1e-9, equal_nan=True
    )


def test_the_recursive_step_feeds_its_own_prediction_back(synthetic_layer):
    config = synthetic_layer
    frame = _frame(config)
    base = features.build_features(frame, horizon=1, tier="W0", config=config)
    plan = features.feature_plan(config, tier="W0", horizon=1)
    values = features.origin_series(frame, config).to_numpy(dtype="float64")
    positions = np.arange(200, 210)
    forecast = np.full((len(positions), config.horizon_max), np.nan)
    forecast[:, 0] = 123.0  # the h = 1 forecast for t + 1
    forecast[:, 1] = 111.0  # the h = 2 forecast for t + 2

    # At step 3 the model is asked about t + 3 from time t + 2: its own h = 1
    # forecast is now the most recent value, and t itself is two hours back.
    step_three = models.hybrid_design(
        base, values, positions, forecast, step=3, plan=plan, max_horizon=config.horizon_max
    )
    np.testing.assert_allclose(step_three["lag_1"].to_numpy(), 123.0)
    np.testing.assert_allclose(step_three["lag_2"].to_numpy(), values[positions])
    # A predicted hour is not a missing hour: the model was told 111.0 for t + 2.
    assert bool((step_three["missing_flag"].to_numpy() == 0).all())


def test_a_trailing_window_counts_the_prediction_but_does_not_measure_it(synthetic_layer):
    """The mean and the standard deviation include the fed-back hour; obs_share does not.

    Dividing the window's total by the *observed* count instead of the available one
    inflates every trailing mean at step k > 1 (one predicted hour in a three-hour
    window makes the mean 1.5x too large), and the inflated mean then drives the
    standard deviation negative and clipped to zero. The recursive arm scored skill
    -16 before this was caught, so the test is about arithmetic, not taste.
    """
    config = synthetic_layer
    frame = _frame(config)
    base = features.build_features(frame, horizon=1, tier="W0", config=config)
    plan = features.feature_plan(config, tier="W0", horizon=1)
    values = features.origin_series(frame, config).to_numpy(dtype="float64")
    positions = np.arange(200, 210)
    forecast = np.full((len(positions), config.horizon_max), np.nan)
    forecast[:, 0] = 123.0  # the h = 1 forecast, which lands at t + 1

    step_two = models.hybrid_design(
        base, values, positions, forecast, step=2, plan=plan, max_horizon=config.horizon_max
    )
    window = np.column_stack([np.full(len(positions), 123.0), values[positions], values[positions - 1]])
    np.testing.assert_allclose(step_two["roll_mean_3"].to_numpy(), window.mean(axis=1))
    np.testing.assert_allclose(step_two["roll_std_3"].to_numpy(), window.std(axis=1, ddof=1))
    np.testing.assert_allclose(step_two["obs_share_3"].to_numpy(), 2.0 / 3.0)


def test_the_recursive_strategy_refuses_a_weather_tier(synthetic_layer):
    """At step k > 1 a weather input would be future reanalysis: the oracle."""
    config = synthetic_layer
    frame = _frame(config)
    stamps = pd.DatetimeIndex(frame[features.AIR_COLUMN])
    base = features.build_features(frame, horizon=1, tier="W0", config=config)
    with pytest.raises(models.ModelError, match="only deployable on W0"):
        models.recursive_predictions(
            frame,
            spec=config.models.candidates[0],
            config=config,
            base=base,
            train_window=(stamps[0], stamps[400]),
            val_window=(stamps[400], stamps[700]),
            horizons=list(range(1, 25)),
            tier="W1",
            fold=1,
        )


def test_the_recursive_strategy_produces_every_horizon(synthetic_layer):
    config = synthetic_layer
    frame = _frame(config)
    stamps = pd.DatetimeIndex(frame[features.AIR_COLUMN])
    base = features.build_features(frame, horizon=1, tier="W0", config=config)
    result = models.recursive_predictions(
        frame,
        spec=config.models.candidates[0],
        config=config,
        base=base,
        train_window=(stamps[0], stamps[400]),
        val_window=(stamps[400], stamps[700]),
        horizons=list(range(1, 25)),
        tier="W0",
        fold=1,
    )
    assert sorted(result["horizon"].unique()) == list(range(1, 25))
    assert result["yhat"].notna().any()
    # The roll-forward keeps every horizon's target inside the validation window.
    assert bool((result["target_utc"] < stamps[700]).all())


def test_the_pooled_block_adds_the_horizon_and_the_target_hour(synthetic_layer):
    config = synthetic_layer
    matrix = features.matrix(_frame(config), horizon=5, tier="W0", config=config).iloc[:5]
    block = models.pooled_block(matrix, config, horizon=5)
    assert bool((block["horizon"] == 5.0).all())
    hours = pd.DatetimeIndex(block["target_utc"]).tz_convert(config.local_timezone).hour
    assert np.allclose(block["target_hour_cos"], np.cos(2.0 * np.pi * hours / 24.0))


def test_the_smearing_factor_is_the_mean_of_the_exponentiated_residuals():
    assert models.smearing_factor(np.array([0.0, 0.0])) == pytest.approx(1.0)
    assert models.smearing_factor(np.array([np.log(2.0)])) == pytest.approx(2.0)
    with pytest.raises(models.ModelError, match="at least one finite residual"):
        models.smearing_factor(np.array([np.nan]))


def test_the_log1p_arm_recovers_the_training_mean(synthetic_layer):
    """A missing smearing factor would drag the prediction towards the median."""
    config = synthetic_layer
    matrix = features.matrix(_frame(config), horizon=1, tier="W0", config=config)
    train = matrix.iloc[:300]
    valid = matrix.iloc[300:340]
    columns = ["lag_1", "roll_mean_3"]
    block, factor = models.log1p_predictions(
        train,
        valid,
        spec=config.models.candidates[0],
        columns=columns,
        horizon=1,
        tier="W0",
        fold=1,
    )
    assert factor > 0.0
    assert "log1p" in block["model"].iloc[0]
    mean_actual = float(train[features.TARGET_COLUMN].mean())
    mean_predicted = float(block["yhat"].mean())
    # Smearing turns a median-scale prediction back into a mean-scale one, so the
    # predicted mean sits in the neighbourhood of the training mean rather than
    # systematically below it.
    assert mean_predicted == pytest.approx(mean_actual, rel=0.15)
