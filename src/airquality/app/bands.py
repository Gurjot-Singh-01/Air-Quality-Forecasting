"""The CPCB 24-hour PM2.5 bands, their colours, and the helpers the page draws with.

Categories and breakpoints come from the Central Pollution Control Board's National Air
Quality Index (CPCB, 2014) applied to the NAAQS 24-hour PM2.5 standard (CPCB, 2009):
0-30 Good, 31-60 Satisfactory, 61-90 Moderate, 91-120 Poor, 121-250 Very Poor, above
250 Severe. The standard's bins are integers, so a non-integer value is placed in the
first band whose upper edge it does not exceed.

Colours: CPCB publishes the AQI palette as printed swatches, not as hex codes, and no
official hex table was available here. The six values below are the widely used AQI
approximations and are **approximations, not CPCB values**: Good #00E400,
Satisfactory #FFFF00, Moderate #FFA500, Poor #FF0000, Very Poor #800080,
Severe #8B0000.
"""

from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class Band:
    """One CPCB category: its name, its colour, and its closed interval."""

    label: str
    colour: str
    lower: float
    upper: float

    def contains(self, value: float) -> bool:
        return self.lower <= value <= self.upper


#: The six bands, in the CPCB's order. The last is open-ended above 250.
BANDS: tuple[Band, ...] = (
    Band("Good", "#00E400", 0.0, 30.0),
    Band("Satisfactory", "#FFFF00", 30.0, 60.0),
    Band("Moderate", "#FFA500", 60.0, 90.0),
    Band("Poor", "#FF0000", 90.0, 120.0),
    Band("Very Poor", "#800080", 120.0, 250.0),
    Band("Severe", "#8B0000", 250.0, math.inf),
)


def band(value: float) -> tuple[str, str, float, float]:
    """``(label, colour, lower, upper)`` for one 24-hour PM2.5 concentration.

    A negative value cannot occur in a concentration and falls in the lowest band; the
    page clips a negative prediction at zero before asking, and says that it did.
    """
    if not math.isfinite(value):
        raise ValueError(f"a band needs a finite concentration, got {value!r}")
    for candidate in BANDS:
        if value <= candidate.upper:
            return candidate.label, candidate.colour, candidate.lower, candidate.upper
    return BANDS[-1].label, BANDS[-1].colour, BANDS[-1].lower, BANDS[-1].upper


def band_strip() -> tuple[Band, ...]:
    """The coloured scale, lowest band first, for the chart background and its legend."""
    return BANDS


__all__ = ["BANDS", "Band", "band", "band_strip"]
