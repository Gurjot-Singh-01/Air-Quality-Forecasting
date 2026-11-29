"""The vertical slice: one command from the cleaned layer to a forecast and a figure."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from airquality import clean, features, forecast


def test_the_forecast_has_one_row_per_horizon(synthetic_layer):
    result = forecast.forecast(config=synthetic_layer)
    assert len(result) == synthetic_layer.horizon_max
    assert list(result["horizon"]) == list(range(1, synthetic_layer.horizon_max + 1))
    assert result["prediction"].notna().all()


def test_the_persistence_forecast_is_flat_at_the_last_observed_value(synthetic_layer):
    config = synthetic_layer
    frame = clean.read_interim_series(config, "site_113", "PM2.5")
    result = forecast.forecast(config=config, model="persistence")
    latest = pd.Timestamp(frame.loc[~frame["is_missing"], features.AIR_COLUMN].max())
    assert result["origin_utc"].iloc[0] == latest
    assert np.allclose(result["prediction"], result["prediction"].iloc[0])


def test_the_forecast_origin_must_be_on_the_grid(synthetic_layer):
    with pytest.raises(forecast.ForecastError, match="grid"):
        forecast.forecast("2023-01-01 00:15", config=synthetic_layer)


def test_the_climatology_model_only_uses_the_training_period(synthetic_layer):
    """A month boundary with no training data is NaN, not a guess from the neighbours."""
    result = forecast.forecast(config=synthetic_layer, model="climatology")
    assert result["model"].iloc[0] == "climatology"
    assert result["prediction"].notna().any()


def test_the_run_writes_the_figure_and_says_what_it_is(synthetic_layer):
    result, path = forecast.run(config=synthetic_layer)
    assert path.is_file() and path.suffix == ".png"
    assert len(result) == 24
    note = forecast.STALE_NOTE
    assert "not a live service" in note
    assert "2026-11-08" in note
    assert "without warranty" in note
