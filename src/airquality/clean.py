"""Cleaning — implemented in P3.

Rules that matter: reindex to a complete hourly UTC grid so missing hours are
explicit, drop duplicate timestamps deterministically, floor negative
concentrations to missing rather than zero, and never fill gaps by
interpolation across the gap that the model is supposed to predict. Anything
imputed is flagged in a companion column.
"""

from __future__ import annotations

import pandas as pd

PHASE = "P3"


def clean_hourly(frame: pd.DataFrame) -> pd.DataFrame:
    """Return a continuous hourly frame with explicit missingness."""
    raise NotImplementedError("clean.clean_hourly arrives in P3.")
