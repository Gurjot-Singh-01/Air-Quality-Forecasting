"""The configuration is the project's contract; these tests defend it."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
import yaml

from airquality.config import (
    DEFAULT_CONFIG_PATH,
    REQUIRED_TOP_LEVEL_KEYS,
    ConfigError,
    load_config,
    load_env_file,
    validate_config,
)


def _raw_yaml() -> dict:
    with DEFAULT_CONFIG_PATH.open("r", encoding="utf-8") as handle:
        return yaml.safe_load(handle)


def _write(tmp_path, payload: dict):
    target = tmp_path / "config.yaml"
    target.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")
    return target


def test_shipped_config_loads(config):
    assert config.station_primary.station_id == "site_113"
    assert config.target_parameter == "PM2.5"
    assert config.horizon_min == 1
    assert config.horizon_max == 24


def test_every_documented_section_is_present(config):
    for key in REQUIRED_TOP_LEVEL_KEYS:
        assert key in config.raw, f"config.yaml is missing the section {key}"


def test_shipped_config_is_internally_consistent(config):
    assert validate_config(config) == []


def test_no_absolute_paths_in_the_config_file():
    paths_section = _raw_yaml()["paths"]
    assert paths_section, "the paths section must not be empty"
    for name, value in paths_section.items():
        assert isinstance(value, str), f"paths.{name} must be a string"
        assert not Path(value).is_absolute(), f"paths.{name} is absolute: {value!r}"
        assert "\\" not in value, f"paths.{name} uses a Windows separator: {value!r}"


def test_every_configured_path_resolves_under_the_project_root(config):
    root = config.paths.root
    for name in ("raw", "interim", "processed", "app", "models", "reports", "figures", "split_registry"):
        resolved = getattr(config.paths, name)
        assert resolved.is_absolute()
        assert root in resolved.parents, f"{name} escapes the project root"


def test_test_window_does_not_overlap_training(config):
    assert config.splits.train_end < config.splits.test_start


def test_test_window_is_the_corrected_twelve_months(config):
    # Corrected 2026-11-23 (owner's Gate 1 decision): the previous window,
    # 2024-09-01..2025-08-31, was excluded because Jan-Mar 2025 was then empty at
    # every station (the archive has since been back-filled), so it had no Delhi
    # winter peak. It stays excluded from evaluation; the test window moved back one year.
    assert str(config.splits.test_start) == "2023-09-01"
    assert str(config.splits.test_end) == "2024-08-31"
    assert str(config.splits.train_end) == "2023-08-31"


def test_cross_city_stations_are_lalbagh_and_nehru_nagar(config):
    # Corrected 2026-11-23: site_272 has three entirely empty years (2019-2021).
    ids = [station.station_id for station in config.station_cross_city]
    assert ids == ["site_277", "site_276"]


def test_purge_gap_covers_max_lag_plus_horizon(config):
    required = config.max_lag_hours + config.horizon_max
    assert config.splits.purge_gap_hours >= required


def test_exceedance_window_is_a_full_day(config):
    assert config.thresholds.rolling_window_hours == 24
    assert config.thresholds.naaqs_pm25_24h == 60


def test_w3_is_forbidden_and_w2_names_a_model(config):
    assert config.weather_tiers["W3"].allowed is False
    assert config.weather_tiers["W3"].oracle_only is True
    assert config.weather_tiers["W2"].models == ("gfs_seamless",)


def test_station_ids_are_unique(config):
    ids = config.station_ids
    assert len(ids) == len(set(ids))
    assert config.station_primary.station_id in ids


def test_station_coordinates_are_plausible_for_india(config):
    for station in (config.station_primary, *config.station_backups, *config.station_cross_city):
        assert 6.0 < station.latitude < 37.0
        assert 68.0 < station.longitude < 98.0


@pytest.mark.parametrize("bad_path", ["../outside", "/absolute/path", "C:/absolute/path", "C:relative"])
def test_escaping_or_absolute_paths_are_rejected(tmp_path, bad_path):
    payload = _raw_yaml()
    payload["paths"]["raw"] = bad_path
    with pytest.raises(ConfigError, match="relative|escapes"):
        load_config(_write(tmp_path, payload))


def test_overlapping_windows_are_reported(config, tmp_path):
    payload = _raw_yaml()
    payload["splits"]["test_start"] = "2010-01-01"
    problems = validate_config(load_config(_write(tmp_path, payload)))
    assert any("must not overlap" in problem for problem in problems)


def test_short_purge_gap_is_reported(config, tmp_path):
    payload = _raw_yaml()
    payload["splits"]["purge_gap_hours"] = 24
    problems = validate_config(load_config(_write(tmp_path, payload)))
    assert any("purge_gap_hours" in problem for problem in problems)


def test_missing_section_is_a_load_error(tmp_path):
    payload = _raw_yaml()
    del payload["splits"]
    with pytest.raises(ConfigError, match="missing top-level key: splits"):
        load_config(_write(tmp_path, payload))


def test_missing_config_file_is_reported(tmp_path):
    with pytest.raises(ConfigError, match="not found"):
        load_config(tmp_path / "does_not_exist.yaml")


# ---------------------------------------------------------------- .env loading
def test_a_key_written_to_a_dotenv_file_is_picked_up(tmp_path, monkeypatch):
    """D1: without this, the owner's key in .env is silently ignored at runtime."""
    name = "AIRQUALITY_TEST_DOTENV_PICKUP"
    monkeypatch.delenv(name, raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text(f"{name}=from-the-dotenv-file\n", encoding="utf-8")
    assert load_env_file(env_file) is True
    try:
        assert os.environ[name] == "from-the-dotenv-file"
    finally:
        os.environ.pop(name, None)


def test_an_existing_environment_variable_beats_the_dotenv_file(tmp_path, monkeypatch):
    """override=False: a shell or CI variable must win over the file."""
    name = "AIRQUALITY_TEST_DOTENV_OVERRIDE"
    monkeypatch.setenv(name, "from-the-shell")
    env_file = tmp_path / ".env"
    env_file.write_text(f"{name}=from-the-dotenv-file\n", encoding="utf-8")
    load_env_file(env_file)
    assert os.environ[name] == "from-the-shell"


def test_a_missing_dotenv_file_is_not_an_error(tmp_path, monkeypatch):
    monkeypatch.delenv("AIRQUALITY_TEST_DOTENV_ABSENT", raising=False)
    assert load_env_file(tmp_path / "no-such.env") is False
