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
