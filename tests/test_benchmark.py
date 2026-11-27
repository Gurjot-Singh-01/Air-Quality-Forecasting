"""The benchmark's rules: one row set per comparison, and the winter is one fold."""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest

from airquality import benchmark, io
from airquality.config import BenchmarkSpec, ModelSpec


def _predictions(
    model: str,
    stamps: pd.DatetimeIndex,
    yhat: list[float],
    *,
    horizon: int = 1,
    fold: int = 1,
    y: list[float] | None = None,
) -> pd.DataFrame:
    actual = y if y is not None else [10.0] * len(stamps)
    return pd.DataFrame(
        {
            "origin_utc": stamps,
            "target_utc": stamps + pd.Timedelta(hours=horizon),
            "horizon": np.int16(horizon),
            "model": model,
            "y_origin": [9.0] * len(stamps),
            "y": actual,
            "yhat": yhat,
            "fold": np.int16(fold),
            "strategy": "A",
            "tier": "W1",
        }
    )


STAMPS = pd.date_range("2023-01-01 00:30", periods=4, freq="h", tz="UTC")


# --------------------------------------------------------------------------
# the common row set
# --------------------------------------------------------------------------
def test_the_common_rows_are_the_intersection():
    predictions = pd.concat(
        [
            _predictions("a", STAMPS[:3], [1.0, 2.0, 3.0]),
            _predictions("b", STAMPS[1:], [1.0, 2.0, 3.0]),
        ],
        ignore_index=True,
    )
    common = benchmark.common_index(predictions, ["a", "b"])
    assert len(common) == 2
    restricted = benchmark.restrict(predictions, common)
    assert list(pd.DatetimeIndex(restricted["origin_utc"]).unique()) == list(STAMPS[1:3])


def test_a_nan_forecast_is_not_a_row_any_model_scored():
    predictions = pd.concat(
        [
            _predictions("a", STAMPS, [1.0, np.nan, 3.0, 4.0]),
            _predictions("b", STAMPS, [1.0, 2.0, 3.0, 4.0]),
        ],
        ignore_index=True,
    )
    assert len(benchmark.common_index(predictions, ["a", "b"])) == 3


def test_the_comparison_excludes_the_secondary_arms(config):
    predictions = pd.concat(
        [
            _predictions(name, STAMPS, [1.0] * 4)
            for name in (
                "ridge (A)",
                "persistence (ref)",
                "ridge (A, log1p)",
                "ridge (A, W0)",
            )
        ],
        ignore_index=True,
    )
    labels = benchmark.comparison_labels(predictions, config)
    assert labels == ["persistence (ref)", "ridge (A)"]


def test_the_label_says_which_arm_it_is(config):
    assert benchmark.label("ridge", "A", "W1", config) == "ridge (A)"
    assert benchmark.label("persistence", "ref", "ref", config) == "persistence (ref)"
    assert benchmark.label("ridge", "A-log1p", "W1", config) == "ridge (A, log1p)"
    assert benchmark.label("ridge", "C", "W0", config) == "ridge (C, W0)"


# --------------------------------------------------------------------------
# groups, seasons, event, days
# --------------------------------------------------------------------------
def test_the_horizon_groups_pool_their_rows(config):
    short = _predictions("ridge (A)", STAMPS[:2], [10.0, 10.0], horizon=1)
    long = _predictions("ridge (A)", STAMPS[:2], [20.0, 20.0], horizon=20)
    predictions = pd.concat([short, long], ignore_index=True)
    grouped = benchmark.group_metrics(
        predictions, config, groups={"short": (1, 12), "long": (13, 24)}
    )
    assert set(grouped["group"]) == {"short", "long"}
    assert sorted(grouped["rows"]) == [2, 2]
    # Pooling must actually use the group's own rows: the long group is the wrong one.
    long_row = grouped.loc[grouped["group"] == "long"].iloc[0]
    assert long_row["mae"] == pytest.approx(10.0)


def test_the_seasonal_table_says_which_fold_each_season_came_from(config):
    winter = pd.date_range("2023-01-05 00:30", periods=3, freq="h", tz="UTC")
    monsoon = pd.date_range("2023-07-05 00:30", periods=3, freq="h", tz="UTC")
    predictions = pd.concat(
        [
            _predictions("ridge (A)", winter, [1.0, 1.0, 1.0], fold=3),
            _predictions("ridge (A)", monsoon, [2.0, 2.0, 2.0], fold=5),
        ],
        ignore_index=True,
    )
    seasonal, by_fold = benchmark.season_tables(predictions, config)
    winter_row = seasonal.loc[seasonal["season"] == "winter"].iloc[0]
    assert winter_row["folds"] == "3"
    assert winter_row["rows"] == 3
    assert set(by_fold["fold"]) == {3, 5}


def test_exceedance_days_are_counted_on_the_days_every_model_scored(config):
    stamps = pd.date_range("2023-01-01 00:30", periods=72, freq="h", tz="UTC")
    complete = pd.concat(
        [
            _predictions("a", stamps, [70.0] * 72, fold=1, y=[70.0] * 72),
            _predictions("b", stamps, [70.0] * 72, fold=1, y=[70.0] * 72),
        ],
        ignore_index=True,
    )
    table = benchmark.daily_metrics(complete, config, ["a", "b"])
    assert not table.empty
    assert int(table["days"].iloc[0]) >= 2
    assert int(table["days_actual"].iloc[0]) == int(table["days"].iloc[0])

    # Model b loses half its hours, so it no longer has a day with 18 of 24 present
    # and the shared day set collapses to nothing rather than shrinking silently.
    incomplete = complete.copy()
    rows_b = int((incomplete["model"] == "b").sum())
    incomplete.loc[incomplete["model"] == "b", "yhat"] = np.where(
        np.arange(rows_b) % 2 == 0, np.nan, 70.0
    )
    assert benchmark.daily_metrics(incomplete, config, ["a", "b"]).empty


def test_the_event_metric_scores_every_arm_on_identical_rows(config):
    """A 24-hour mean needs the full run, so the arms must share the run they use."""
    stamps = pd.date_range("2023-01-01 00:30", periods=72, freq="h", tz="UTC")
    frame = pd.DataFrame(
        {
            "timestamp_utc": stamps,
            "value": np.full(len(stamps), 70.0),
            "is_missing": False,
            "is_sentinel": False,
            "is_stuck": False,
            "is_out_of_range": False,
            "is_imputed": False,
        }
    )
    predictions: list[pd.DataFrame] = []
    for name in ("a", "b"):
        for horizon in range(1, 25):
            predictions.append(_predictions(name, stamps[:48], [75.0] * 48, horizon=horizon))
    data = pd.concat(predictions, ignore_index=True)
    broken = data.copy()
    # Model b is missing its h = 3 forecast at one origin, which breaks that
    # origin's 24-hour mean for every horizon at or above it -- for b only.
    first = broken.index[(broken["model"] == "b") & (broken["horizon"] == 3)][0]
    broken.loc[first, "yhat"] = np.nan
    table = benchmark.event_metrics(broken, frame, config, ["a", "b"])
    rows = table.groupby("model")["rows"].sum()
    assert rows.nunique() == 1, table
    assert int(rows.iloc[0]) > 0


# --------------------------------------------------------------------------
# end to end, on a synthetic layer and a split that fits inside it
# --------------------------------------------------------------------------
@pytest.fixture
def benchmark_project(temp_config):
    """A 400-day synthetic layer and a split small enough to fit inside it.

    The shipped folds tile the last 15 months of a 101-month record, which no test
    can afford, so the split dates are rewritten in a temporary config. The committed
    registry is never touched: this config points at a temp path where no registry
    exists, and the benchmark therefore does not check the folds against it.
    """
    from dataclasses import replace

    stamps = pd.date_range("2023-01-01 00:30", "2024-02-05 23:30", freq="h", tz="UTC")
    steps = np.arange(len(stamps), dtype="float64")
    frame = pd.DataFrame(
        {
            "station_id": "site_113",
            "parameter": "PM2.5",
            "unit": "ug/m3",
            "timestamp_utc": stamps,
            "value": (60.0 + 10.0 * np.sin(steps * 2 * np.pi / 24.0)).astype("float32"),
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
    spec = BenchmarkSpec(
        candidates=(ModelSpec(name="ridge", family="ridge", params={"alpha": 1.0}),),
        strategies=("A", "B", "C"),
        benchmark_tier="W0",
        reference_tier="W0",
        short_group=(1, 12),
        long_group=(13, 24),
        log1p_candidates=("ridge",),
    )
    splits = replace(
        temp_config.splits,
        train_start=date(2023, 1, 1),
        train_end=date(2024, 1, 31),
        test_start=date(2024, 2, 1),
        test_end=date(2024, 3, 31),
        n_folds=1,
        val_months_per_fold=1,
        purge_gap_hours=192,
    )
    return replace(temp_config, splits=splits, models=spec)


def test_the_log_space_error_is_finite_when_the_prediction_goes_negative():
    frame = pd.DataFrame(
        {
            "model": ["m/negative", "m/clipped", "m/log1p"],
            "horizon": [1, 1, 1],
            "y": [np.e - 1.0, np.e - 1.0, np.e - 1.0],
            "yhat": [-2.0, 0.0, float(np.e - 1.0)],
        }
    )
    table = benchmark.log_space_mae(frame)
    error = {
        (row["model"], row["horizon"]): row["log_mae"]
        for row in table.to_dict(orient="records")
    }
    # log1p is undefined below -1, so the negative prediction is clipped at 0 and
    # the row is scored at the clipped value rather than dropped as a NaN.
    assert error[("m/negative", 1)] == pytest.approx(1.0)
    assert error[("m/clipped", 1)] == pytest.approx(1.0)
    assert error[("m/log1p", 1)] == pytest.approx(0.0)


def test_the_benchmark_runs_end_to_end_and_writes_its_report(benchmark_project):
    import json

    config = benchmark_project
    destination = benchmark.run(config, output_dir=config.paths.reports / "benchmarks")

    assert destination.is_file()
    text = destination.read_text(encoding="utf-8")
    assert "comparison table" in text
    assert "Strategy A" in text and "Strategy B" in text and "Strategy C" in text
    assert "log1p" in text
    # The log-space metric is reported beside the ug/m3 one, never instead of it.
    assert "log mae log1p" in text and "rmse log1p" in text
    # The recursive arm explains why it cannot be run on a weather tier.
    assert "only deployable on W0" in text

    numbers = destination.with_suffix(".json")
    assert numbers.is_file()
    payload = json.loads(numbers.read_text(encoding="utf-8"))
    assert payload["common_rows"] > 0
    arms = {row["model"] for row in payload["per_horizon"]}
    assert {"ridge (A)", "ridge (B)", "persistence (ref)"} <= arms
    assert any(arm.startswith("ridge (C") for arm in arms)
    assert any("log1p" in arm for arm in arms)
    # The report is built from validation folds that end before the frozen window.
    for fold in payload["folds"]:
        assert fold["val_end_utc"] < "2024-02-01"
    assert payload["common_row_metrics"], "the comparison table must carry metrics"
    log1p_rows = payload["log1p_comparison"]
    assert log1p_rows, "the log1p comparison must reach the JSON too"
    assert {"mae log1p", "rmse log1p", "bias log1p", "log mae log1p"} <= set(log1p_rows[0])

    figure = config.paths.figures / benchmark.FIGURE_NAME
    assert figure.is_file() and figure.suffix == ".png"
