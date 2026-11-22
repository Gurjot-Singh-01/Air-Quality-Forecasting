"""Model definitions — implemented in P5.

Candidates are chosen for the data, not for fashion: ridge as an interpretable
linear reference, a gradient-boosted tree for the non-linear seasonal signal
(lightgbm, added in P5 with a decision-log entry), and an optional direct
multi-horizon variant. One shared scikit-learn interface keeps the comparison
honest.
"""

from __future__ import annotations

from typing import Any

PHASE = "P5"


def build_model(name: str, **params: Any) -> Any:
    """Return an unfitted estimator for ``name``."""
    raise NotImplementedError("models.build_model arrives in P5.")
