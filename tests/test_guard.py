"""The test-window guard: the mechanism that makes "do not peek" enforceable."""

from __future__ import annotations

import pandas as pd
import pytest

from airquality import guard


def _frame(stamps: list[str]) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "timestamp_utc": pd.Series(pd.to_datetime(stamps, utc=True)),
            "value": [float(index) for index in range(len(stamps))],
        }
    )


def test_the_window_bounds_are_local_dates_converted_once(config):
    start, end = guard.test_window_bounds(config)
    # 2023-09-01 00:00 IST is 2023-08-31 18:30 UTC; the window closes one day
    # after test_end, so 2024-09-01 00:00 IST is 2024-08-31 18:30 UTC.
    assert start.isoformat() == "2023-08-31T18:30:00+00:00"
    assert end.isoformat() == "2024-08-31T18:30:00+00:00"
    assert str(start.tz) == "UTC"


def test_training_frame_keeps_the_hour_before_the_window_and_drops_the_first_one(config):
    frame = _frame(["2023-08-31 18:00", "2023-08-31 18:30", "2023-08-31 19:00"])
    kept = guard.training_frame(frame, config=config)
    assert len(kept) == 1
    assert kept["timestamp_utc"].iloc[0].isoformat() == "2023-08-31T18:00:00+00:00"


def test_training_frame_returns_a_copy_not_a_view(config):
    frame = _frame(["2023-01-01 00:00"])
    kept = guard.training_frame(frame, config=config)
    kept.loc[kept.index[0], "value"] = -1.0
    assert frame["value"].iloc[0] == 0.0


def test_a_frame_entirely_in_training_passes_the_assertion(config):
    guard.assert_no_test_window(_frame(["2023-01-01 00:00", "2023-06-01 00:00"]), config=config)


def test_the_assertion_raises_and_names_the_first_offending_row(config):
    frame = _frame(["2023-01-01 00:00", "2023-09-02 00:00"])
    with pytest.raises(guard.TestWindowLeakError, match="2023-09-02"):
        guard.assert_no_test_window(frame, config=config)


def test_a_statistic_over_a_frame_reaching_into_the_window_raises(config):
    """The acceptance criterion: asking the guard for a test-window statistic fails."""
    frame = _frame(["2023-01-01 00:00", "2024-01-01 00:00"])
    with pytest.raises(guard.TestWindowLeakError):
        guard.training_statistic(frame, lambda data: data["value"].mean(), config=config)


def test_a_naive_timestamp_column_is_refused_rather_than_assumed(config):
    frame = pd.DataFrame(
        {
            "timestamp_utc": pd.to_datetime(pd.Series(["2023-01-01 00:00"])),
            "value": [1.0],
        }
    )
    with pytest.raises(ValueError, match="timezone-naive"):
        guard.training_frame(frame, config=config)
