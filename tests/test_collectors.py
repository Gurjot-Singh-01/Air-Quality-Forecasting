"""Collector tests: chunking, the two guards, the manifest, and resume.

No test here touches the network. ``airquality.io.request`` is replaced with a
fake that serves a canned payload, exactly as ``tests/test_io.py`` does.
"""

from __future__ import annotations

import dataclasses
import json
from datetime import date

import pandas as pd
import pytest

import airquality.io as io_module
from airquality import collect_air, collect_weather
from airquality.io import FetchError, TruncatedResponseError


class FakeResponse:
    """Stand-in for ``requests.Response``: headers, JSON payload, no socket."""

    def __init__(self, headers: dict[str, str], payload=None):
        self.headers = headers
        self._payload = payload
        self.text = json.dumps(payload) if payload is not None else ""
        self.content = self.text.encode("utf-8")

    def json(self):
        if self._payload is None:
            raise ValueError("no JSON payload")
        return self._payload


def _readings(rows: int, start: str = "2024-06-01T00:00:00") -> dict:
    stamps = pd.date_range(start, periods=rows, freq="h").strftime("%Y-%m-%dT%H:%M:%S")
    return {
        "meta": {"rows": rows},
        "data": [
            {
                "station_id": "site_113",
                "parameter_name": "PM2.5",
                "unit": "µg/m³",
                "collected_at": stamp,
                "value": 42.0,
            }
            for stamp in stamps
        ],
    }


# ---------------------------------------------------------------- planning
def test_month_chunks_covers_every_month_once():
    chunks = collect_air.month_chunks(date(2009, 11, 15), date(2010, 2, 3))
    assert chunks == [(2009, 11), (2009, 12), (2010, 1), (2010, 2)]


def test_month_chunks_rejects_a_backwards_range():
    with pytest.raises(ValueError, match="after"):
        collect_air.month_chunks(date(2020, 1, 1), date(2019, 1, 1))


@pytest.mark.parametrize("year,month,hours", [(2024, 2, 696), (2025, 2, 672), (2024, 1, 744)])
def test_expected_hours_follow_the_calendar(year, month, hours):
    assert collect_air.expected_hours(year, month) == hours


def test_targets_are_six_station_parameter_pairs_with_pm10_on_the_primary_only(config):
    plan = collect_air.targets(config)
    assert len(plan) == 6
    assert plan[0].station_id == config.station_primary.station_id
    assert [target.parameter for target in plan].count("PM10") == 1
    assert len({(target.station_id, target.parameter) for target in plan}) == 6


# ---------------------------------------------------------------- guards
def _serve(monkeypatch, response):
    """Make the next ``io.request`` return ``response`` without a socket."""
    monkeypatch.setattr(io_module, "request", lambda *args, **kwargs: response)


def test_row_count_mismatch_raises_before_anything_is_written(config, monkeypatch):
    response = FakeResponse({"x-row-count": "700", "x-truncated": "false"}, _readings(3))
    _serve(monkeypatch, response)
    with pytest.raises(FetchError, match="row-count mismatch"):
        collect_air.fetch_month(config, "site_113", "PM2.5", 2024, 6, api_key_value="test")


def test_a_truncated_month_raises(config, monkeypatch):
    response = FakeResponse({"x-row-count": "10000", "x-truncated": "true"}, _readings(3))
    _serve(monkeypatch, response)
    with pytest.raises(TruncatedResponseError):
        collect_air.fetch_month(config, "site_113", "PM2.5", 2024, 6, api_key_value="test")


def test_naive_timestamp_assertion_rejects_an_aware_column():
    aware = pd.DataFrame(
        {"collected_at": pd.to_datetime(["2024-06-01T00:00:00"], format="ISO8601", utc=True)}
    )
    with pytest.raises(ValueError, match="timezone-aware"):
        collect_air.assert_naive_timestamps(aware)


def test_naive_timestamp_assertion_accepts_the_raw_form():
    naive = pd.DataFrame({"collected_at": pd.to_datetime(["2024-06-01 00:00:00"])})
    collect_air.assert_naive_timestamps(naive)


def test_empty_month_is_a_recorded_gap_not_an_error(config, monkeypatch):
    response = FakeResponse({"x-row-count": "0", "x-truncated": "false"},
                            {"meta": {"rows": 0}, "data": []})
    _serve(monkeypatch, response)
    frame, record = collect_air.fetch_month(config, "site_113", "PM2.5", 2025, 2,
                                            api_key_value="test")
    assert frame.empty
    assert record["rows"] == 0
    assert record["coverage"] == 0.0
    assert "reason" in record


# ---------------------------------------------------------------- manifest + resume
def _patch_network(monkeypatch, payload=None, headers=None):
    calls: list[dict] = []

    def fake_request(url, *, params=None, **kwargs):
        calls.append({"url": url, "params": params})
        if url.endswith("/v1/stations"):
            return FakeResponse(
                {"x-row-count": "1", "x-truncated": "false"},
                {
                    "data": [
                        {
                            "station_id": "site_113",
                            "station_name": "Shadipur, Delhi - CPCB",
                            "state_name": "Delhi",
                            "city_name": "Delhi",
                            "source": "CPCB",
                            "latitude": 28.6514781,
                            "longitude": 77.1473105,
                            "first_seen": "2024-06-01",
                            "last_seen": "2024-07-31",
                            "n_rows": 2,
                            "parameters": ["PM2.5"],
                        }
                    ]
                },
            )
        body = payload if payload is not None else _readings(3, "2024-06-01T00:00:00")
        meta = dict(headers or {"x-row-count": str(len(body["data"])), "x-truncated": "false"})
        return FakeResponse(meta, body)

    monkeypatch.setattr(io_module, "request", fake_request)
    return calls


def test_manifest_records_rows_checksum_and_query(tmp_path, config, monkeypatch):
    monkeypatch.setattr(collect_air, "targets", lambda _config=None: [collect_air.Target("site_113", "PM2.5")])
    _patch_network(monkeypatch)
    scoped = dataclasses.replace(config, paths=dataclasses.replace(config.paths, raw=tmp_path))

    manifest = collect_air.collect(scoped, api_key_value="test", delay=0.0, progress=False)

    assert len(manifest["files"]) == 2  # June and July 2024
    for entry in manifest["files"]:
        path = collect_air.raw_file_path(tmp_path, "site_113", "PM2.5", entry["year"], entry["month"])
        assert path.is_file()
        assert entry["sha256"] == collect_air.sha256_of(path)
        assert entry["query"]["agg"] == "raw"
        assert entry["x_row_count"] == 3
        assert entry["unit"] == "µg/m³"
    saved = json.loads((tmp_path / "xkdr" / "manifest.json").read_text(encoding="utf-8"))
    assert len(saved["files"]) == 2


def test_an_existing_month_is_skipped_not_refetched(tmp_path, config, monkeypatch):
    monkeypatch.setattr(collect_air, "targets", lambda _config=None: [collect_air.Target("site_113", "PM2.5")])
    calls = _patch_network(monkeypatch)
    scoped = dataclasses.replace(config, paths=dataclasses.replace(config.paths, raw=tmp_path))

    first = collect_air.collect(scoped, api_key_value="test", delay=0.0, progress=False)
    measurements_first = [call for call in calls if call["url"].endswith("/measurements")]
    assert len(measurements_first) == 2

    calls.clear()
    second = collect_air.collect(scoped, api_key_value="test", delay=0.0, progress=False)
    measurements_second = [call for call in calls if call["url"].endswith("/measurements")]
    assert measurements_second == []  # nothing re-fetched
    assert second["requests_made"] == 0
    assert {entry["status"] for entry in second["files"]} == {"skipped-existing"}
    assert [entry["sha256"] for entry in second["files"]] == [
        entry["sha256"] for entry in first["files"]
    ]


# ---------------------------------------------------------------- weather
@pytest.mark.parametrize("model", ["best_match", "previous_runs", "", None])
def test_the_forecast_series_refuses_the_default_model(model):
    with pytest.raises(ValueError):
        collect_weather.assert_explicit_model(model)


def test_the_forecast_series_accepts_an_explicit_model():
    assert collect_weather.assert_explicit_model("gfs_seamless") == "gfs_seamless"


def _weather_payload(config, hours: int = 24) -> dict:
    stamps = pd.date_range("2024-01-01", periods=hours, freq="h", tz="UTC")
    return {
        "hourly": {
            "time": list(stamps.strftime("%Y-%m-%dT%H:%M")),
            **{name: [1.0] * hours for name in config.weather_variables},
        }
    }


def _weather_calls(monkeypatch, config):
    calls: list[dict] = []

    def fake_request(url, *, params=None, **kwargs):
        calls.append({"url": url, "params": dict(params or {})})
        return FakeResponse({}, _weather_payload(config))

    monkeypatch.setattr(io_module, "request", fake_request)
    return calls


def test_the_archive_collector_never_sends_a_model(config, monkeypatch):
    """Adding ``models=`` to archive-api returns forecast output, not reanalysis.

    The supervisor hit this: an archive request with ``models=jma_seamless`` silently
    became forecast-vs-forecast, with a mean error of exactly 0.00 degC.
    """
    calls = _weather_calls(monkeypatch, config)
    collect_weather.fetch_window(
        config, collect_weather.REANALYSIS_SERIES, date(2024, 1, 1), date(2024, 1, 2)
    )
    assert len(calls) == 1
    assert calls[0]["url"].startswith("https://archive-api.open-meteo.com")
    assert "models" not in calls[0]["params"]


def test_the_forecast_collector_sends_the_explicit_model(config, monkeypatch):
    calls = _weather_calls(monkeypatch, config)
    collect_weather.fetch_window(
        config, collect_weather.JMA_SERIES, date(2024, 1, 1), date(2024, 1, 2),
        model="jma_seamless",
    )
    assert calls[0]["params"]["models"] == "jma_seamless"
    assert calls[0]["url"].startswith("https://historical-forecast-api.open-meteo.com")


def test_weather_chunks_are_calendar_years():
    windows = collect_weather._chunks(date(2024, 6, 1), date(2025, 2, 1), 366)
    assert windows == [(date(2024, 6, 1), date(2024, 12, 31)), (date(2025, 1, 1), date(2025, 2, 1))]


def test_an_all_null_variable_raises():
    frame = pd.DataFrame({"time": pd.to_datetime(["2024-01-01"], utc=True), "temperature_2m": [None]})
    with pytest.raises(io_module.InsufficientRowsError, match="every value"):
        collect_weather.assert_non_null(frame, ("temperature_2m",), label="test")
