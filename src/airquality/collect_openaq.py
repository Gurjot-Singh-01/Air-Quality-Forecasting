"""OpenAQ collector — implemented in P2, cross-validation only.

OpenAQ is an independent re-derivation of the same CPCB feed. It is used to
check that a sample of XKDR readings agrees, and to report agreement statistics.
It is **not** a training input, so its per-location licences can never reach a
committed artefact.

Constraints from verification (2026-11-20): a key is required (401 without one),
the limit is 60 requests/minute and 2,000/hour, and each location carries its own
licence. Query a sample, not the archive.
"""

from __future__ import annotations

from datetime import date

import pandas as pd

PHASE = "P2"


def fetch_sensor_measurements(
    sensor_id: int,
    start: date,
    end: date,
    *,
    api_key_value: str | None = None,
) -> pd.DataFrame:
    """Return a sample of hourly measurements for one OpenAQ sensor."""
    raise NotImplementedError("collect_openaq.fetch_sensor_measurements arrives in P2.")


def compare_with_xkdr(air: pd.DataFrame, openaq: pd.DataFrame) -> pd.DataFrame:
    """Join both sources on UTC hour and report disagreement statistics."""
    raise NotImplementedError("collect_openaq.compare_with_xkdr arrives in P2.")
