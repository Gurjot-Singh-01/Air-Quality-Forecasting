"""Shared fixtures. No test in this suite touches the network."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = PROJECT_ROOT / "src"


@pytest.fixture(scope="session")
def project_root() -> Path:
    return PROJECT_ROOT


@pytest.fixture(scope="session")
def config():
    from airquality.config import load_config

    return load_config()


@pytest.fixture
def temp_config(tmp_path, config):
    """The shipped configuration with every path redirected into ``tmp_path``.

    Lets the P3 pipeline be exercised end to end (raw in, interim out, report out)
    on a handful of synthetic rows, without touching the owner's data directory and
    without a single network call.
    """
    from dataclasses import replace

    paths = replace(
        config.paths,
        root=tmp_path,
        raw=tmp_path / "raw",
        interim=tmp_path / "interim",
        processed=tmp_path / "processed",
        app=tmp_path / "app",
        models=tmp_path / "models",
        reports=tmp_path / "reports",
        figures=tmp_path / "figures",
        split_registry=tmp_path / "processed" / "splits.json",
    )
    for name in ("raw", "interim", "reports", "figures", "processed"):
        getattr(paths, name).mkdir(parents=True, exist_ok=True)
    return replace(config, paths=paths)


@pytest.fixture
def synthetic_layer(temp_config):
    """A small but complete interim layer: one air series and three weather series.

    Written into ``temp_config``'s directories, so a test can exercise the P4 builder,
    the baselines and the forecast path without touching the owner's data directory
    and without a single network call.
    """
    import numpy as np
    import pandas as pd

    from airquality import io

    stamps = pd.date_range("2023-01-01 00:30", periods=24 * 30, freq="h", tz="UTC")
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
    # Two missing hours and one censored reading, so the flag policy has something
    # to act on and the missingness features are not trivially zero.
    frame.loc[100:101, "value"] = np.nan
    frame.loc[100:101, "is_missing"] = True
    frame.loc[300, "value"] = 999.99
    frame.loc[300, "is_sentinel"] = True
    io.write_parquet(
        frame,
        temp_config.paths.interim / "air" / "site_113" / "PM2.5" / "2023.parquet",
        overwrite=True,
    )

    weather_stamps = pd.date_range("2022-12-20 00:00", periods=24 * 70, freq="h", tz="UTC")
    ticks = np.arange(len(weather_stamps), dtype="float64")
    for series in ("reanalysis", "forecast_model", "forecast_model_jma"):
        block = pd.DataFrame(
            {
                "series": series,
                "timestamp_utc": weather_stamps,
                "is_missing": False,
                "temperature_2m": (20.0 + 0.01 * ticks).astype("float32"),
                "relative_humidity_2m": (50.0 + 0.02 * ticks).astype("float32"),
                "wind_speed_10m": (2.0 + 0.001 * ticks).astype("float32"),
                "wind_direction_10m": ((ticks * 7.0) % 360.0).astype("float32"),
                "precipitation": 0.0,
                "pressure_msl": (1000.0 + 0.05 * ticks).astype("float32"),
            }
        )
        io.write_parquet(
            block,
            temp_config.paths.interim / "weather" / series / "2023.parquet",
            overwrite=True,
        )
    return temp_config


@pytest.fixture
def run_cli():
    """Run ``python -m airquality`` in a subprocess, exactly as a user would."""

    def _run(*args: str) -> subprocess.CompletedProcess[str]:
        environment = os.environ.copy()
        existing = environment.get("PYTHONPATH", "")
        environment["PYTHONPATH"] = os.pathsep.join(filter(None, [str(SRC_DIR), existing]))
        environment["PYTHONIOENCODING"] = "utf-8"
        return subprocess.run(
            [sys.executable, "-m", "airquality", *args],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=environment,
            check=False,
        )

    return _run
