"""Open-Meteo collector — implemented in P2.

Two products, two purposes:

* **W1 (reanalysis, Historical Weather API).** Observations at or before the
  forecast origin. Safe to use up to ``t``.
* **W2 (archived forecast).** A forecast *issued at or before* ``t``. It must be
  requested with an explicit ``models=`` (``gfs_seamless``); the API default
  ``best_match`` returns values byte-identical to the reanalysis and would leak
  the future into the feature set.

Never use future observed or reanalysis weather as a feature. That is the W3
oracle: it is reported once, labelled as an upper bound, and never selected.
"""

from __future__ import annotations

from datetime import date

import pandas as pd

PHASE = "P2"


def fetch_reanalysis(start: date, end: date) -> pd.DataFrame:
    """W1: hourly reanalysis weather for the configured grid cell."""
    raise NotImplementedError("collect_weather.fetch_reanalysis arrives in P2.")


def fetch_archived_forecast(start: date, end: date, model: str) -> pd.DataFrame:
    """W2: archived forecast, explicit model only, never ``best_match``."""
    raise NotImplementedError("collect_weather.fetch_archived_forecast arrives in P2.")
