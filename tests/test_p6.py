"""P6's rules: the search stays inside the training window, the oracle stays out, the
intervals are calibrated on blocks, and the bootstrap resamples periods, not hours.
"""

from __future__ import annotations

import math
from dataclasses import replace
from datetime import date

import numpy as np
import pandas as pd
import pytest

from airquality import ablation, bootstrap, features, intervals, splits, tuning
from airquality.config import AnalysisSpec, TuningSpec


# --------------------------------------------------------------------------
# the search's own split
# --------------------------------------------------------------------------
def test_the_inner_slice_lies_inside_the_training_window(config):
    for fold in splits.walk_forward_folds(config):
        fit_window, inner_window = tuning.inner_windows(fold, config)
        train_start, train_end = fold.training_window()
        assert fit_window[0] == train_start
        assert fit_window[1] == inner_window[0]
        assert inner_window[1] == train_end
        # The search's slice ends before the purge gap, let alone the validation block.
        assert inner_window[1] <= fold.val_start - pd.Timedelta(hours=fold.purge_gap_hours)
        assert inner_window[1] < fold.val_start


def test_a_training_window_that_reaches_the_test_window_is_refused(config):
    fold = splits.walk_forward_folds(config)[-1]
    forged = replace(
        fold,
        train_end=fold.val_end + pd.Timedelta(days=400),
        val_start=fold.val_end + pd.Timedelta(days=401),
        val_end=fold.val_end + pd.Timedelta(days=430),
    )
    with pytest.raises(tuning.TuningError, match="frozen"):
        tuning.inner_windows(forged, config)


def test_the_search_and_the_score_are_the_same_statistic():
    """One grid point scored by two paths must give the same MAE, or the search lies."""
    from airquality import models
    from airquality.config import ModelSpec

    rng = np.random.default_rng(0)
    n = 400
    feature = rng.normal(size=n)
    frame = pd.DataFrame(
        {
            features.AIR_COLUMN: pd.date_range("2022-01-01 00:00", periods=n, freq="h", tz="UTC"),
            features.TARGET_TIME_COLUMN: pd.date_range(
                "2022-01-01 01:00", periods=n, freq="h", tz="UTC"
            ),
            features.TARGET_COLUMN: 50.0 + 3.0 * feature + rng.normal(size=n),
            "lag_1": feature,
            "lag_2": feature * 0.5,
        }
    )
    train = frame.iloc[:300]
    scored = frame.iloc[300:]
    spec = ModelSpec(name="ridge", family="ridge", params={"alpha": 1.0})
    value, rows = tuning._score(
        train,
        scored,
        ["lag_1", "lag_2"],
        spec=spec,
        params={"alpha": 0.1},
        metric="mae",
    )
    estimator = models.build_estimator(spec, {"alpha": 0.1})
    estimator.fit(
        models.design(train, ["lag_1", "lag_2"]),
        train[features.TARGET_COLUMN].to_numpy(),
    )
    manual = np.abs(
        scored[features.TARGET_COLUMN].to_numpy()
        - estimator.predict(models.design(scored, ["lag_1", "lag_2"]))
    ).mean()
    assert rows == len(scored)
    assert value == pytest.approx(float(manual))


def test_a_grid_point_with_no_usable_rows_scores_nan_rather_than_zero():
    from airquality.config import ModelSpec

    frame = pd.DataFrame(
        {
            "lag_1": [np.nan, np.nan],
            "lag_2": [np.nan, np.nan],
            features.TARGET_COLUMN: [1.0, 2.0],
        }
    )
    spec = ModelSpec(name="ridge", family="ridge", params={"alpha": 1.0})
    value, rows = tuning._score(
        frame, frame, ["lag_1", "lag_2"], spec=spec, params={"alpha": 1.0}, metric="mae"
    )
    assert rows == 0
    assert np.isnan(value)


# --------------------------------------------------------------------------
# conformal intervals
# --------------------------------------------------------------------------
def test_the_conformal_quantile_uses_the_finite_sample_rank():
    scores = np.arange(1.0, 11.0)  # 10 scores
    # ceil((10 + 1) * 0.9) = 10 -> the largest score.
    assert intervals.conformal_quantile(scores, 0.9) == pytest.approx(10.0)
    # ceil((10 + 1) * 0.5) = 6 -> the 6th smallest.
    assert intervals.conformal_quantile(scores, 0.5) == pytest.approx(6.0)


def test_a_quantile_from_too_few_scores_is_the_largest_observed_one():
    assert intervals.conformal_quantile([1.0, 2.0, 3.0], 0.99) == pytest.approx(3.0)


def test_block_scores_take_the_maximum_of_each_day():
    stamps = pd.date_range("2023-01-01 00:00", periods=72, freq="h", tz="UTC")
    frame = pd.DataFrame(
        {
            "target_utc": stamps,
            "abs_error": np.tile([1.0, 2.0, 3.0], 24),
        }
    )
    scores = intervals.block_scores(frame, block_hours=24)
    assert len(scores) == 3
    assert np.allclose(scores, 3.0)


def test_a_block_interval_is_wider_than_an_iid_one_on_autocorrelated_errors():
    # Errors that come in runs: a day's errors share a level, and a large day contains
    # a large hour. Constant blocks would make the two quantiles coincide exactly, so
    # the within-block variation is what the comparison is about.
    rng = np.random.default_rng(1)
    blocks = 80
    block_error = np.repeat(rng.gamma(2.0, 8.0, size=blocks), 24) + rng.normal(
        0.0, 0.5, size=blocks * 24
    )
    stamps = pd.date_range("2022-01-01 00:00", periods=blocks * 24, freq="h", tz="UTC")
    calibration = pd.DataFrame({"target_utc": stamps, "abs_error": np.abs(block_error)})
    iid = intervals.conformal_quantile(calibration["abs_error"], 0.9)
    blocked = intervals.conformal_quantile(
        intervals.block_scores(calibration, block_hours=24), 0.9
    )
    assert blocked > iid


def test_the_interval_is_the_point_plus_the_quantile():
    frame = intervals.conformal_intervals(
        pd.Series([1.0, 2.0, 3.0, 4.0]), pd.Series([10.0, 20.0]), alpha=0.25
    )
    width = intervals.conformal_quantile([1.0, 2.0, 3.0, 4.0], 0.75)
    assert np.allclose(frame["upper"], frame["yhat"] + width)
    assert np.allclose(frame["lower"], frame["yhat"] - width)


# --------------------------------------------------------------------------
# the bootstrap
# --------------------------------------------------------------------------
def _synthetic_predictions(periods: int = 240, horizon: int = 1) -> pd.DataFrame:
    stamps = pd.date_range("2023-01-01 00:30", periods=periods, freq="h", tz="UTC")
    rng = np.random.default_rng(2)
    y = 50.0 + rng.normal(size=periods)
    return pd.DataFrame(
        {
            "origin_utc": stamps,
            "target_utc": stamps + pd.Timedelta(hours=horizon),
            "horizon": np.int16(horizon),
            "y": y,
            "y_origin": y + rng.normal(size=periods),
            "yhat": y + rng.normal(size=periods),
        }
    )


def test_the_bootstrap_resamples_blocks_of_time():
    data = _synthetic_predictions(periods=240)
    aggregates = bootstrap.block_aggregates(data, block_hours=24)
    assert len(aggregates) == 10
    assert aggregates["n"].sum() == 240


def test_the_bootstrap_point_estimate_is_the_plain_statistic():
    data = _synthetic_predictions(periods=240)
    aggregates = bootstrap.block_aggregates(data, block_hours=24)
    point, _ = bootstrap.resample(aggregates, resamples=200, seed=0)
    mse = float(np.mean((data["y"] - data["yhat"]) ** 2))
    mse_persistence = float(np.mean((data["y"] - data["y_origin"]) ** 2))
    assert point["skill"] == pytest.approx(1.0 - mse / mse_persistence)
    assert point["delta_mae"] == pytest.approx(
        float(np.mean(np.abs(data["y"] - data["yhat"])))
        - float(np.mean(np.abs(data["y"] - data["y_origin"])))
    )
    assert point["rows"] == 240


def test_the_bootstrap_interval_brackets_its_point_estimate():
    data = _synthetic_predictions(periods=480)
    aggregates = bootstrap.block_aggregates(data, block_hours=24)
    point, _ = bootstrap.resample(aggregates, resamples=500, seed=42)
    assert point["skill_low"] <= point["skill"] <= point["skill_high"]
    assert point["delta_mae_low"] <= point["delta_mae"] <= point["delta_mae_high"]
    assert point["skill_includes_zero"] == (
        point["skill_low"] <= 0.0 <= point["skill_high"]
    )


def test_too_few_resamples_is_refused():
    aggregates = bootstrap.block_aggregates(_synthetic_predictions(), block_hours=24)
    with pytest.raises(bootstrap.BootstrapError, match="resamples"):
        bootstrap.resample(aggregates, resamples=10, seed=0)


def test_an_undefined_skill_is_never_reported_as_excluding_zero():
    """The reference had no error, so the ratio is 0/0 -- NaN, and no verdict.

    NaN compares False against everything, so the bare comparison behind the
    "excludes zero" flag would have read an undefined interval as evidence of a
    real effect -- the opposite of the truth. The flag has to say "not defined"
    instead, and the verdict has to leave the cut out.
    """
    aggregates = pd.DataFrame(
        {
            "block": [0, 1],
            "n": [3.0, 3.0],
            "sse_model": [4.0, 4.0],
            "sse_persistence": [0.0, 0.0],
            "sae_model": [2.0, 2.0],
            "sae_persistence": [0.0, 0.0],
        }
    )
    point, _ = bootstrap.resample(aggregates, resamples=200, seed=42)
    assert not point["skill_defined"]
    assert math.isnan(point["skill_low"]) and math.isnan(point["skill_high"])
    # An undefined interval must never be counted as evidence that the effect is real.
    assert point["skill_includes_zero"]


# --------------------------------------------------------------------------
# W3 is an oracle and is never a feature
# --------------------------------------------------------------------------
def test_the_feature_builder_refuses_the_oracle_tier(config):
    with pytest.raises(features.FeatureError, match="oracle"):
        features.feature_plan(config, tier="W3", horizon=1)


def test_no_deployable_tier_carries_an_oracle_column(config):
    for tier in ("W0", "W1", "W2"):
        for horizon in (1, config.horizon_max):
            columns = features.feature_plan(config, tier=tier, horizon=horizon).feature_columns
            assert not any(name.startswith(f"{ablation.ORACLE_PREFIX}_") for name in columns)
    oracle_columns = features.feature_plan(config, tier="W1", horizon=1).feature_columns
    assert "w3_temperature_2m" not in oracle_columns


def test_the_deployable_arm_reuses_the_w1_prediction_beyond_the_lead(config):
    lead = config.models.analysis.ablation_w2_lead_hours
    stamps = pd.date_range("2023-01-01 00:30", periods=30, freq="h", tz="UTC")
    rows = []
    for horizon in range(1, 26):
        block = pd.DataFrame(
            {
                "origin_utc": stamps,
                "target_utc": stamps + pd.Timedelta(hours=horizon),
                "horizon": np.int16(horizon),
                "y": 40.0,
                "y_origin": 38.0,
                "fold": np.int16(1),
            }
        )
        rows.append(block.assign(model=ablation.LABELS["W1"], yhat=10.0))
        rows.append(block.assign(model=ablation.LABELS["W2-diagnostic"], yhat=20.0))
    predictions = pd.concat(rows, ignore_index=True)
    result = ablation.deployable(predictions, config)
    inside = result.loc[result["horizon"] <= lead, "yhat"]
    outside = result.loc[result["horizon"] > lead, "yhat"]
    assert set(result["model"]) == {ablation.LABELS["W2-deployable"]}
    assert (inside == 20.0).all(), "inside the lead the forecast block is used"
    assert (outside == 10.0).all(), "beyond it the W1 prediction is reused unchanged"


# --------------------------------------------------------------------------
# end to end on a synthetic project: every stage runs and writes its evidence
# --------------------------------------------------------------------------
@pytest.fixture
def p6_project(temp_config):
    """A synthetic layer with weather, one small fold, and a two-point grid.

    The shipped folds tile fifteen months of a hundred-month record; no test can afford
    that, so the split, the grid and the analysis settings are rewritten in a temporary
    config. The evidence lands in the temporary reports directory, never in the
    committed one.
    """
    from airquality import io
    from airquality.config import BenchmarkSpec, ModelSpec

    air_stamps = pd.date_range("2022-06-01 18:30", "2023-07-15 18:30", freq="h", tz="UTC")
    steps = np.arange(len(air_stamps), dtype="float64")
    frame = pd.DataFrame(
        {
            "station_id": "site_113",
            "parameter": "PM2.5",
            "unit": "ug/m3",
            "timestamp_utc": air_stamps,
            "value": (70.0 + 15.0 * np.sin(steps * 2 * np.pi / 24.0)).astype("float32"),
            "is_missing": False,
            "is_sentinel": False,
            "is_stuck": False,
            "is_out_of_range": False,
            "is_imputed": False,
        }
    )
    io.write_parquet(
        frame,
        temp_config.paths.interim / "air" / "site_113" / "PM2.5" / "layer.parquet",
        overwrite=True,
    )
    weather_stamps = pd.date_range("2022-05-01 00:00", "2023-08-15 00:00", freq="h", tz="UTC")
    ticks = np.arange(len(weather_stamps), dtype="float64")
    for series in ("reanalysis", "forecast_model", "forecast_model_jma"):
        io.write_parquet(
            pd.DataFrame(
                {
                    "series": series,
                    "timestamp_utc": weather_stamps,
                    "is_missing": False,
                    "temperature_2m": (25.0 + 0.01 * ticks).astype("float32"),
                    "relative_humidity_2m": (50.0 + 0.02 * ticks).astype("float32"),
                    "wind_speed_10m": (2.0 + 0.001 * ticks).astype("float32"),
                    "wind_direction_10m": ((ticks * 7.0) % 360.0).astype("float32"),
                    "precipitation": 0.0,
                    "pressure_msl": (1000.0 + 0.05 * ticks).astype("float32"),
                }
            ),
            temp_config.paths.interim / "weather" / series / "layer.parquet",
            overwrite=True,
        )

    models = BenchmarkSpec(
        candidates=(ModelSpec(name="ridge", family="ridge", params={"alpha": 1.0}),),
        strategies=("A",),
        benchmark_tier="W1",
        reference_tier="W1",
        short_group=(1, 12),
        long_group=(13, 24),
        log1p_candidates=(),
        tuning=TuningSpec(
            candidates=("ridge",),
            inner_validation_days=15,
            select_on="mae",
            grid={"ridge": ({"alpha": 0.1}, {"alpha": 1.0})},
            short_anchors=(6, 12),
            long_anchors=(18, 24),
        ),
        analysis=AnalysisSpec(
            importance_repeats=2,
            importance_seed=42,
            importance_short_anchors=(12,),
            importance_long_anchors=(24,),
            levels=(0.8, 0.9),
            interval_block_hours=24,
            bootstrap_block_hours=24,
            bootstrap_sensitivity_hours=72,
            bootstrap_resamples=200,
            bootstrap_seed=42,
            ablation_train_start=date(2022, 6, 1),
            ablation_w2_model="jma_seamless",
            ablation_w2_lead_hours=11,
        ),
    )
    split_spec = replace(
        temp_config.splits,
        train_start=date(2022, 6, 1),
        train_end=date(2023, 6, 30),
        test_start=date(2023, 7, 1),
        test_end=date(2023, 12, 31),
        n_folds=1,
        val_months_per_fold=2,
        purge_gap_hours=192,
        calibration_days=15,
    )
    return replace(temp_config, splits=split_spec, models=models)


def test_every_p6_stage_runs_end_to_end_and_writes_its_evidence(p6_project):
    import json

    from airquality import error_analysis, importance, p6

    config = p6_project
    paths = [
        tuning.run(config, refresh=True),
        importance.run(config, refresh=True),
        error_analysis.run(config),
        ablation.run(config, refresh=True, include_gfs=False),
        intervals.run(config),
        bootstrap.run(config),
        p6.candidate_report(config),
    ]
    for path in paths:
        assert path.is_file(), path
        assert path.with_suffix(".json").is_file(), path

    tuning_text = paths[0].read_text(encoding="utf-8")
    assert "inside its training window" in tuning_text or "inner" in tuning_text
    assert "tuned" in tuning_text and "untuned" in tuning_text

    ablation_payload = json.loads(paths[3].with_suffix(".json").read_text(encoding="utf-8"))
    assert ablation_payload["answer"], "the ablation must state its answer as numbers"
    arms = {row["model"] for row in ablation_payload["per_horizon"]}
    assert ablation.LABELS["W3-oracle"] in arms
    assert ablation.LABELS["W2-deployable"] in arms
    # Every tier scored exactly the same number of rows at a given horizon.
    by_horizon: dict[int, set[int]] = {}
    for row in ablation_payload["per_horizon"]:
        by_horizon.setdefault(int(row["horizon"]), set()).add(int(row["rows"]))
    assert all(len(counts) == 1 for counts in by_horizon.values()), by_horizon

    intervals_payload = json.loads(paths[4].with_suffix(".json").read_text(encoding="utf-8"))
    for row in intervals_payload["by_group"]:
        assert 0.0 <= row["coverage"] <= 1.0
    bootstrap_payload = json.loads(paths[5].with_suffix(".json").read_text(encoding="utf-8"))
    assert {row["cut"] for row in bootstrap_payload["by_cut"]} >= {
        "h = 12 h",
        "h = 23 h",
        "h = 24 h",
    }
    for row in bootstrap_payload["by_cut"]:
        # A skill is undefined when the reference had no error at that horizon: the
        # ratio is 0/0 and the project's convention is NaN, which has no order. The
        # flag has to agree with that, because a bare comparison would read an
        # undefined interval as "excludes zero" -- the opposite of the truth.
        if math.isnan(row["skill_low"]) or math.isnan(row["skill_high"]):
            assert not row["skill_defined"]
            continue
        assert row["skill_defined"]
        assert row["skill_low"] <= row["skill_high"]

    candidate = json.loads(paths[6].with_suffix(".json").read_text(encoding="utf-8"))
    assert candidate["candidate"] == "ridge"
    assert candidate["params"]["short"], "the nomination must name its parameters"
    assert "h24" in candidate["rows"]
