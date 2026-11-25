"""Metrics: the per-horizon numbers, and the 24-hour-mean event metric."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from airquality import baselines, evaluate, guard


def _frame(hours: int = 60, value: float = 50.0, spike_at: int | None = None) -> pd.DataFrame:
    stamps = pd.date_range("2023-01-01 00:30", periods=hours, freq="h", tz="UTC")
    values = np.full(hours, value, dtype="float64")
    if spike_at is not None:
        values[spike_at] = 100.0
    return pd.DataFrame(
        {
            "timestamp_utc": stamps,
            "value": values,
            "is_missing": False,
            "is_sentinel": False,
            "is_stuck": False,
            "is_out_of_range": False,
            "is_imputed": False,
        }
    )


def _predictions(actual: list[float], predicted: list[float], origin: list[float]) -> pd.DataFrame:
    stamps = pd.date_range("2023-01-01 00:30", periods=len(actual), freq="h", tz="UTC")
    return pd.DataFrame(
        {
            "origin_utc": stamps,
            "target_utc": stamps + pd.Timedelta(hours=1),
            "horizon": np.int16(1),
            "model": "persistence",
            "y_origin": origin,
            "y": actual,
            "yhat": predicted,
        }
    )


def test_score_computes_the_metrics_it_names(config):
    predictions = _predictions([10.0, 14.0, 18.0], [11.0, 15.0, 17.0], [8.0, 12.0, 16.0])
    table = evaluate.score(predictions, config=config)
    row = table.iloc[0]
    assert row["rows"] == 3
    assert row["mae"] == pytest.approx(1.0)
    assert row["rmse"] == pytest.approx(1.0)
    assert row["bias"] == pytest.approx(-1.0 / 3.0)
    # SST = 32, SSE = 3 -> R^2 = 1 - 3/32.
    assert row["r2"] == pytest.approx(1.0 - 3.0 / 32.0)
    # MSE = 1, persistence MSE = 4 -> skill = 1 - 1/4.
    assert row["skill_vs_persistence"] == pytest.approx(1.0 - 1.0 / 4.0)


def test_skill_is_undefined_when_the_reference_has_no_error(config):
    predictions = _predictions([10.0, 14.0, 18.0], [10.0, 14.0, 18.0], [10.0, 14.0, 18.0])
    skill = evaluate.score(predictions, config=config).iloc[0]["skill_vs_persistence"]
    assert np.isnan(skill), "0/0 must not be reported as a skill of zero"


def test_the_exceedance_label_is_a_24_hour_mean_not_a_single_hour(config):
    """A 100 ug/m3 hour inside a quiet day is *not* a NAAQS exceedance."""
    frame = _frame(hours=72, value=50.0, spike_at=40)
    rolling = evaluate.actual_rolling_mean(frame, config)
    assert rolling.max() < config.thresholds.naaqs_pm25_24h
    assert (rolling > config.thresholds.naaqs_pm25_24h).sum() == 0

    # The instantaneous table still reports the spike, under its own label.
    predictions = baselines.predictions(frame, horizon=1, model="persistence", config=config)
    instantaneous = evaluate.instantaneous_rates(predictions, config)
    assert instantaneous.iloc[0]["actual_rate"] > 0.0


def test_the_predicted_24_hour_mean_is_the_deployable_window(config):
    """For h the window is 24-h observed hours plus the forecasts up to h."""
    frame = _frame(hours=60, value=1.0)
    origin_position = 30
    origin = frame.loc[origin_position, "timestamp_utc"]
    rows = [
        {
            "origin_utc": origin,
            "target_utc": origin + pd.Timedelta(hours=horizon),
            "horizon": np.int16(horizon),
            "model": "persistence",
            "y_origin": 1.0,
            "y": np.nan,
            "yhat": 25.0,
        }
        for horizon in range(1, 25)
    ]
    predictions = pd.DataFrame(rows)
    mean = evaluate.predicted_rolling_mean(predictions, frame, config)
    # h = 1: 23 observed hours of 1.0 plus one forecast of 25.
    assert mean.iloc[0] == pytest.approx((23 * 1.0 + 25.0) / 24.0)
    # h = 24: the whole window is forecast.
    assert mean.iloc[23] == pytest.approx(25.0)


def test_confusion_counts_are_counted(config):
    actual = pd.Series([1.0, 1.0, 0.0, 0.0])
    predicted = pd.Series([1.0, 0.0, 1.0, 0.0])
    counts = evaluate._confusion(actual, predicted)
    assert (counts["tp"], counts["fn"], counts["fp"], counts["tn"]) == (1, 1, 1, 1)
    assert counts["precision"] == pytest.approx(0.5)
    assert counts["recall"] == pytest.approx(0.5)


def test_a_frame_reaching_into_the_test_window_is_refused(config):
    start, _ = guard.test_window_bounds(config)
    predictions = _predictions([10.0], [11.0], [9.0])
    predictions.loc[0, "origin_utc"] = start
    with pytest.raises(guard.TestWindowLeakError):
        evaluate.score(predictions, config=config)


def test_the_season_comes_from_the_target_hour(config):
    predictions = _predictions([10.0, 12.0], [11.0, 11.0], [9.0, 11.0])
    labels = evaluate.add_season(predictions, config)
    assert list(labels["season"]) == ["winter", "winter"]  # 1 January in IST
