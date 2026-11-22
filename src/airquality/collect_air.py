"""XKDR collector — implemented in P2.

Contract for the real implementation (P2):

* Query **one station at a time**. ``station=a,b,c`` returns HTTP 200 with zero
  rows, so a multi-station request looks like success and yields nothing.
* Always run :func:`airquality.io.assert_not_truncated` and
  :func:`airquality.io.assert_rows` on the response before writing anything.
* Chunk by month so a single failure never loses a year of data.
* Convert ``collected_at`` with :func:`airquality.io.to_utc` — it is naive IST.
* Write to ``data/raw/air/`` (immutable, git-ignored), never to ``processed/``.
"""

from __future__ import annotations

from datetime import date

import pandas as pd

PHASE = "P2"


def fetch_station_parameter(
    station_id: str,
    parameter: str,
    start: date,
    end: date,
    *,
    api_key_value: str | None = None,
) -> pd.DataFrame:
    """Return raw hourly readings for one station and one parameter."""
    raise NotImplementedError(
        "collect_air.fetch_station_parameter arrives in P2. P1 builds the skeleton only."
    )
