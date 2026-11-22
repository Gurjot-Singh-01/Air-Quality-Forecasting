"""Chronological splits — implemented in P4.

No random splits, ever. Training data ends before the test window starts, with a
purge gap of at least ``max(lag) + max(horizon)`` hours so no training row can
see a test row's inputs or target. The split definition is written to
``data/processed/splits.json`` with a checksum and is frozen after Gate 2.
"""

from __future__ import annotations

from airquality.config import Config

PHASE = "P4"


def build_splits(config: Config) -> dict[str, object]:
    """Return the frozen split definition (train, validation folds, test)."""
    raise NotImplementedError("splits.build_splits arrives in P4.")
