"""End-to-end forecasting — implemented in P4.

``forecast(origin)`` returns 24 hourly values with intervals, built only from
data at or before ``origin``. This is the vertical slice: once it works, every
later phase improves a working system instead of assembling one.
"""

from __future__ import annotations

from datetime import datetime

import pandas as pd

PHASE = "P4"


def forecast(origin: datetime, horizon_hours: int | None = None) -> pd.DataFrame:
    """Return a forecast issued at ``origin``; the horizon comes from config."""
    raise NotImplementedError("forecast.forecast arrives in P4.")
