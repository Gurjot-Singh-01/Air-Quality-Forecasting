"""Naive baselines — implemented in P4.

Three, in increasing order of effort: persistence (the value now), a seasonal
hour-of-day mean, and a last-24-hour linear extrapolation. If a model cannot beat
persistence at h=1, that is the finding, and it gets reported.
"""

from __future__ import annotations

import pandas as pd

PHASE = "P4"


def persistence(frame: pd.DataFrame, horizon: int) -> pd.Series:
    """Forecast horizon h ahead as the value at the origin."""
    raise NotImplementedError("baselines.persistence arrives in P4.")
