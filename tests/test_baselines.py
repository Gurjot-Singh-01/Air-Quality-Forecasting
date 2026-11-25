"""The three baselines: each one must be the reference it claims to be."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from airquality import baselines, clean


def test_persistence_forecasts_the_value_at_the_origin(synthetic_layer):
    config = synthetic_layer
    frame = clean.read_interim_series(config, "site_113", "PM2.5")
    result = baselines.predictions(frame, horizon=6, model="persistence", config=config)
    assert np.allclose(result["yhat"], result["y_origin"], equal_nan=True)
    assert (result["target_utc"] - result["origin_utc"] == pd.Timedelta(hours=6)).all()


def test_seasonal_persistence_forecasts_the_same_hour_last_week(synthetic_layer):
    config = synthetic_layer
    frame = clean.read_interim_series(config, "site_113", "PM2.5")
    horizon = 6
    result = baselines.predictions(
        frame, horizon=horizon, model="seasonal_persistence", config=config
    )
    values = frame["value"].to_numpy(dtype="float64")
    row = 400
    assert result.loc[row, "yhat"] == pytest.approx(values[row + horizon - 168], rel=1e-6)


def test_climatology_is_the_training_median_by_local_hour_and_month(synthetic_layer):
    config = synthetic_layer
    frame = clean.read_interim_series(config, "site_113", "PM2.5")
    table = baselines.climatology_table(frame, config)
    assert table.index.names == ["month", "hour"]
    result = baselines.predictions(
        frame, horizon=1, model="climatology", config=config, train_frame=frame
    )
    # Every value is one of the training medians; it never depends on the last
    # observation, which is what makes it the "no signal at all" floor.
    assert set(result["yhat"].dropna().round(6)) <= set(table.round(6).to_numpy())


def test_climatology_refuses_to_be_a_statistic_of_the_frame_it_predicts(synthetic_layer):
    config = synthetic_layer
    frame = clean.read_interim_series(config, "site_113", "PM2.5")
    with pytest.raises(baselines.BaselineError, match="train_frame"):
        baselines.predictions(frame, horizon=1, model="climatology", config=config)

    # And when a separate training frame is supplied, changing the frame under test
    # does not move the climatology.
    changed = frame.copy()
    changed["value"] = changed["value"] + 100.0
    first = baselines.predictions(
        frame, horizon=3, model="climatology", config=config, train_frame=frame
    )
    second = baselines.predictions(
        changed, horizon=3, model="climatology", config=config, train_frame=frame
    )
    assert np.allclose(first["yhat"], second["yhat"], equal_nan=True)


def test_an_unknown_baseline_is_refused(synthetic_layer):
    frame = clean.read_interim_series(synthetic_layer, "site_113", "PM2.5")
    with pytest.raises(baselines.BaselineError):
        baselines.predictions(frame, horizon=1, model="magic", config=synthetic_layer)


def test_every_baseline_returns_the_same_long_frame(synthetic_layer):
    config = synthetic_layer
    frame = clean.read_interim_series(config, "site_113", "PM2.5")
    combined = baselines.all_baselines(frame, [1, 24], config=config, train_frame=frame)
    assert set(combined["model"]) == set(baselines.MODEL_NAMES)
    assert list(combined.columns) == list(baselines.PREDICTION_COLUMNS)
    assert set(combined["horizon"]) == {1, 24}
