"""The I/O guards exist because two failure modes are silent. Test them directly."""

from __future__ import annotations

import warnings
from pathlib import Path

import pandas as pd
import pytest

import airquality.io as io_module
from airquality.io import (
    FetchError,
    InsufficientRowsError,
    TruncatedResponseError,
    api_key,
    assert_not_truncated,
    assert_rows,
    downcast,
    read_parquet,
    to_local,
    to_utc,
    write_parquet,
)


class FakeResponse:
    """Minimal stand-in for ``requests.Response``; no network involved."""

    def __init__(self, headers: dict[str, str], payload=None):
        self.headers = headers
        self._payload = payload

    def json(self):
        if self._payload is None:
            raise ValueError("no JSON payload")
        return self._payload


# ---------------------------------------------------------------- time
def test_ist_naive_timestamp_becomes_the_right_utc_instant():
    frame = pd.DataFrame({"collected_at": pd.to_datetime(["2024-01-01 00:00:00"])})
    utc = to_utc(frame, "collected_at")
    assert utc.iloc[0] == pd.Timestamp("2023-12-31T18:30:00Z")


def test_utc_conversion_round_trips():
    original = pd.to_datetime(["2024-01-01 00:00:00", "2024-07-15 13:00:00"])
    frame = pd.DataFrame({"collected_at": original})
    utc = to_utc(frame, "collected_at")
    back = to_local(utc).dt.tz_localize(None)
    assert list(back) == list(original)


def test_already_aware_timestamps_are_rejected():
    aware = pd.Series(pd.to_datetime(["2024-01-01 00:00:00"], utc=True))
    with pytest.raises(ValueError, match="already timezone-aware"):
        to_utc(aware)


def test_non_datetime_column_is_rejected():
    with pytest.raises(TypeError):
        to_utc(pd.DataFrame({"collected_at": ["2024-01-01"]}), "collected_at")


def test_to_local_requires_an_aware_series():
    with pytest.raises(ValueError, match="timezone-aware"):
        to_local(pd.Series(pd.to_datetime(["2024-01-01"])))


# ---------------------------------------------------------------- guards
def test_truncated_response_raises():
    response = FakeResponse({"x-truncated": "true", "x-row-count": "10000"})
    with pytest.raises(TruncatedResponseError, match="truncated"):
        assert_not_truncated(response)


def test_untruncated_response_passes():
    assert_not_truncated(FakeResponse({"x-truncated": "false", "x-row-count": "8215"}))
    assert_not_truncated(FakeResponse({}))


def test_unexpected_truncated_flag_is_not_silently_accepted():
    with pytest.raises(FetchError, match="unexpected x-truncated"):
        assert_not_truncated(FakeResponse({"x-truncated": "maybe"}))


def test_zero_rows_raise():
    response = FakeResponse({"x-row-count": "0"}, {"meta": {"rows": 0}, "data": []})
    with pytest.raises(InsufficientRowsError, match="at least 1 rows"):
        assert_rows(response)


def test_row_count_falls_back_to_json_meta():
    response = FakeResponse({}, {"meta": {"rows": 5}, "data": [1, 2, 3, 4, 5]})
    assert assert_rows(response, expected_min=5) == 5


def test_row_count_falls_back_to_payload_length():
    response = FakeResponse({}, {"data": [1, 2]})
    assert assert_rows(response) == 2


def test_expected_minimum_is_enforced():
    with pytest.raises(InsufficientRowsError):
        assert_rows(FakeResponse({}, [1, 2]), expected_min=3)


def test_row_count_without_any_evidence_raises():
    with pytest.raises(FetchError, match="row count"):
        assert_rows(FakeResponse({}, "not json"))


# ---------------------------------------------------------------- keys
def test_missing_personal_key_falls_back_loudly(config, monkeypatch):
    monkeypatch.delenv(config.api["xkdr_key_env"], raising=False)
    with pytest.warns(RuntimeWarning, match="demo key"):
        assert api_key() == config.api["xkdr_demo_key"]


def test_personal_key_wins_and_is_silent(config, monkeypatch):
    monkeypatch.setenv(config.api["xkdr_key_env"], "personal-test-key")
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        assert api_key() == "personal-test-key"
    assert caught == []


def test_fallback_can_be_disabled(config, monkeypatch):
    monkeypatch.delenv(config.api["xkdr_key_env"], raising=False)
    with pytest.raises(FetchError, match="not set"):
        api_key(demo_key=None)


def test_key_env_var_name_and_demo_key_come_from_the_config(monkeypatch):
    # Proves api_key() reads the config mapping rather than a module constant:
    # the names below exist only in this test's fake settings block.
    monkeypatch.setattr(
        io_module,
        "_API_SETTINGS",
        {"xkdr_key_env": "AIRQUALITY_TEST_ONLY_KEY", "xkdr_demo_key": "aqi_demo_test_only"},
    )
    monkeypatch.delenv("AIRQUALITY_TEST_ONLY_KEY", raising=False)
    with pytest.warns(RuntimeWarning, match="demo key"):
        assert api_key() == "aqi_demo_test_only"
    monkeypatch.setenv("AIRQUALITY_TEST_ONLY_KEY", "from-the-configured-name")
    assert api_key() == "from-the-configured-name"


def test_io_module_holds_no_demo_key_literal():
    # D4: the demo key lives in configs/config.yaml only, never in code.
    assert not hasattr(io_module, "DEMO_KEY")
    source = Path(io_module.__file__ or "").read_text(encoding="utf-8")
    assert "aqi_demo_" not in source


# ---------------------------------------------------------------- parquet
def test_parquet_round_trip(tmp_path):
    frame = pd.DataFrame({"a": [1, 2, 3], "b": [0.5, 1.5, 2.5]})
    path = write_parquet(frame, tmp_path / "sample.parquet")
    pd.testing.assert_frame_equal(read_parquet(path), frame)


def test_existing_file_is_not_overwritten_by_default(tmp_path):
    frame = pd.DataFrame({"a": [1]})
    path = write_parquet(frame, tmp_path / "sample.parquet")
    with pytest.raises(FileExistsError, match="overwrite=True"):
        write_parquet(frame, path)


def test_raw_layer_is_immutable(config):
    target = config.paths.raw / "__pytest_raw_guard.parquet"
    config.paths.raw.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"not really parquet")
    try:
        with pytest.raises(FileExistsError, match="immutable raw layer"):
            write_parquet(pd.DataFrame({"a": [1]}), target, overwrite=True)
    finally:
        target.unlink(missing_ok=True)


def test_downcast_narrows_floats_and_keeps_values():
    frame = pd.DataFrame({"x": [1.0, 2.5]})
    narrowed = downcast(frame)
    assert narrowed["x"].dtype == "float32"
    assert narrowed["x"].tolist() == [1.0, 2.5]


def test_downcast_leaves_a_float_column_that_would_lose_precision():
    # 0.1 has no exact float32 representation, so the round trip changes it.
    frame = pd.DataFrame({"ratio": [0.1, 0.3]})
    narrowed = downcast(frame)
    assert narrowed["ratio"].dtype == "float64"
    pd.testing.assert_series_equal(narrowed["ratio"], frame["ratio"])


def test_downcast_treats_missing_floats_as_exact():
    frame = pd.DataFrame({"pm25": [12.5, float("nan")]})
    narrowed = downcast(frame)
    assert narrowed["pm25"].dtype == "float32"
    assert narrowed["pm25"].isna().tolist() == [False, True]


def test_downcast_narrows_in_range_integers_and_leaves_out_of_range_ones():
    small = downcast(pd.DataFrame({"count": pd.Series([1, 2, 3], dtype="int64")}))
    huge = downcast(pd.DataFrame({"count": pd.Series([2**40], dtype="int64")}))
    assert small["count"].dtype == "int32"
    assert huge["count"].dtype == "int64"


def test_downcast_never_touches_datetimes_or_objects():
    frame = pd.DataFrame(
        {
            "when": pd.to_datetime(["2024-01-01 00:00", "2024-01-01 01:00"]),
            "label": ["a", "b"],
        }
    )
    narrowed = downcast(frame)
    assert narrowed["when"].dtype == frame["when"].dtype
    assert narrowed["label"].dtype == frame["label"].dtype
