"""Feature construction — implemented in P4.

The single rule: a feature for a forecast issued at ``t`` may only use data
available at or before ``t``. Lags and rolling windows end exactly at ``t``;
rolling statistics are computed on the shifted series, not on the raw one.
"""

from __future__ import annotations

import pandas as pd

PHASE = "P4"


def build_features(frame: pd.DataFrame) -> pd.DataFrame:
    """Return the feature matrix, with a documented leakage boundary."""
    raise NotImplementedError("features.build_features arrives in P4.")
