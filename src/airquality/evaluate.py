"""Evaluation — implemented in P4 and extended in P6.

Metrics are reported per horizon, not pooled: a model that is good at h=1 and
useless at h=24 is a different product from one that is decent everywhere.
Alongside RMSE and MAE, the headline number is skill against persistence, plus
the 24-hour-mean exceedance precision/recall at 60 µg/m³.
"""

from __future__ import annotations

import pandas as pd

PHASE = "P4-P6"


def score(predictions: pd.DataFrame) -> pd.DataFrame:
    """Return per-horizon metrics for one model."""
    raise NotImplementedError("evaluate.score arrives in P4.")
