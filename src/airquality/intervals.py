"""Prediction intervals — implemented in P6.

Conformal prediction on a held-out calibration window gives intervals with a
coverage guarantee that a Gaussian assumption cannot. Coverage is reported
empirically, per horizon and per season, including where it fails.
"""

from __future__ import annotations

import pandas as pd

PHASE = "P6"


def conformal_intervals(
    calibration: pd.Series, predictions: pd.Series, alpha: float
) -> pd.DataFrame:
    """Return lower/upper bounds at coverage ``1 - alpha``."""
    raise NotImplementedError("intervals.conformal_intervals arrives in P6.")
