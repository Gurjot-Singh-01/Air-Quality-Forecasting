"""Training loop — implemented in P5.

Walk-forward only: fit on the past, validate on the next block, roll forward.
Hyper-parameter search happens inside the training window, never against the
test window.
"""

from __future__ import annotations

from typing import Any

import pandas as pd

PHASE = "P5"


def walk_forward(features: pd.DataFrame, model: Any) -> pd.DataFrame:
    """Return out-of-fold predictions for every fold."""
    raise NotImplementedError("train.walk_forward arrives in P5.")
