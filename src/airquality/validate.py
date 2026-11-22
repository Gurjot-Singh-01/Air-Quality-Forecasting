"""Data validation — implemented in P3.

Produces a validation report rather than deleting rows: units, duplicate
timestamps, negative concentrations, physically impossible jumps, coverage per
month, and the hours that are simply missing. Every finding is counted and
written to ``reports/`` so the cleaning step can be defended later.
"""

from __future__ import annotations

import pandas as pd

PHASE = "P3"


def validate_raw(frame: pd.DataFrame) -> pd.DataFrame:
    """Return one row per check with its count and examples."""
    raise NotImplementedError("validate.validate_raw arrives in P3.")
