"""Shared fixtures. No test in this suite touches the network."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = PROJECT_ROOT / "src"

#: The one prerequisite this suite may skip on: the owner's cleaned layer.
#: ``data/interim`` is git-ignored, so a fresh checkout -- which is what CI does --
#: has no copy of it. Written once here so every skip says the same thing and names
#: the command that would fix it; a skip that cannot name its prerequisite is a
#: silent pass with extra steps.
CLEANED_LAYER_REASON = (
    "needs the cleaned layer for the primary station (data/interim, git-ignored); "
    "run `python -m airquality clean`"
)


def cleaned_layer_present(config) -> bool:
    """Whether the primary station's cleaned PM2.5 files exist on disk.

    Checked on the filesystem rather than by reading the series: a test that is
    about to be skipped should not pay for a Parquet read, and a missing directory
    is exactly the fresh-checkout case. The direct unit tests for the cleaned layer
    build their own temporary layer, so this is about the owner's layer only.
    """
    directory = (
        config.paths.interim
        / "air"
        / config.station_primary.station_id
        / config.target_parameter
    )
    return directory.is_dir() and any(directory.glob("*.parquet"))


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
def cleaned_layer(config) -> None:
    """Skip -- never silently pass -- when the owner's cleaned layer is absent.

    Four P4 tests genuinely measure ``data/interim``: the three registry tests (the
    row counts come from the real data) and the evaluation CLI test (five
    walk-forward folds need a year of history). Everything else in the suite runs
    without it. The leakage tests deliberately do **not** use this fixture, so a
    missing layer can never explain a green leakage result.
    """
    if not cleaned_layer_present(config):
        pytest.skip(CLEANED_LAYER_REASON)


@pytest.fixture(scope="session")
def training_origin_grid(config):
    """The training window's hourly grid, built from the configuration alone.

    The purge rule is a function of the configuration and an origin index, so the
    index is constructed here instead of read from the cleaned series: hourly from
    ``splits.train_start`` (local midnight = 18:30 UTC, the :30 offset the real grid
    has) up to and including the frozen window's first hour. Testing the rule on
    this index is exactly as strong as testing it on the owner's series, and it runs
    on a fresh checkout, where the series does not exist.
    """
    from zoneinfo import ZoneInfo

    import pandas as pd

    from airquality import guard

    start, _ = guard.test_window_bounds(config)
    train_start = (
        pd.Timestamp(config.splits.train_start)
        .tz_localize(ZoneInfo(config.local_timezone))
        .tz_convert("UTC")
    )
    return pd.date_range(train_start, start, freq="h")


def _scratch_paths(project_root: Path) -> tuple[Path, dict[str, str]]:
    """A fresh scratch directory and its ``paths:`` strings, both inside the root.

    ``airquality.config`` resolves every ``paths:`` entry against the project root
    and rejects anything that escapes it, so a configuration written into
    ``tmp_path`` could never reach a layer there -- and loosening that guard so a
    CLI test could run would be the wrong trade. Redirected configurations
    therefore live inside the project root, under ``.pytest_cache/`` (git-ignored)
    and are removed when the test that made them finishes.
    """
    import tempfile

    cache = project_root / ".pytest_cache"
    cache.mkdir(parents=True, exist_ok=True)
    scratch = Path(tempfile.mkdtemp(prefix="cli-project-", dir=cache))
    paths: dict[str, str] = {}
    for name in ("raw", "interim", "processed", "app", "models", "reports", "figures"):
        (scratch / name).mkdir()
        paths[name] = (scratch / name).relative_to(project_root).as_posix()
    paths["split_registry"] = (
        (scratch / "processed" / "splits.json").relative_to(project_root).as_posix()
    )
    return scratch, paths


def _write_config(scratch: Path, paths: dict[str, str]) -> Path:
    """Write the shipped configuration to ``scratch`` with ``paths:`` replaced."""
    import yaml

    from airquality.config import DEFAULT_CONFIG_PATH

    payload = yaml.safe_load(DEFAULT_CONFIG_PATH.read_text(encoding="utf-8"))
    payload["paths"] = paths
    destination = scratch / "config.yaml"
    destination.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")
    return destination


@pytest.fixture
def synthetic_project(synthetic_layer, project_root):
    """A configuration the CLI can load whose paths point at the synthetic layer."""
    import shutil

    scratch, paths = _scratch_paths(project_root)
    shutil.copytree(synthetic_layer.paths.interim, scratch / "interim", dirs_exist_ok=True)
    config_path = _write_config(scratch, paths)
    try:
        yield config_path
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


@pytest.fixture
def evaluate_project(config, project_root):
    """The shipped configuration with only its **output** paths redirected.

    ``airquality evaluate`` writes ``reports/baselines/evaluation_validation.md`` and
    the horizon figure. Run against the shipped config, it overwrites the committed
    report on every test run -- which is how the committed file lost its ridge
    section in the first place. The inputs stay the shipped ones (this test genuinely
    measures ``data/interim`` and skips without it); the report and figure land in a
    scratch directory instead.
    """
    import shutil

    scratch, paths = _scratch_paths(project_root)
    for name in ("raw", "interim", "app", "models"):
        paths[name] = getattr(config.paths, name).relative_to(project_root).as_posix()
    config_path = _write_config(scratch, paths)
    try:
        yield config_path
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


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
