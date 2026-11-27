"""The frozen-test-window guard: "do not peek" as a mechanism, not an instruction.

P3 processes the test window (cleaning is a pure function and the pipeline has to
work there eventually) but **may not compute a single statistic on its values**
before P7. That is easy to promise and easy to break by accident: one groupby over
a full frame and a summary number from the test set has been printed.

So every P3 analysis reads its data through this module. :func:`training_frame`
trims a frame to the training period; :func:`assert_no_test_window` raises if a
frame still contains test-window rows; :func:`training_statistic` refuses to run a
statistic on a frame that reaches into the window. The failure is loud, which is
the point.

Window boundaries
-----------------
``splits.test_start`` / ``splits.test_end`` are calendar dates in the station's
**local** timezone, because that is what "1 September" means for the target's
daily cycle, and because the coverage audit counts local days. Converting them to
UTC puts the boundary at 18:30 UTC on 31 August — the IST hour grid is offset by
30 minutes from the UTC hour grid (see :mod:`airquality.clean`). P4 must use
:func:`test_window_bounds` for its split boundaries rather than re-deriving them,
so the split and the guard cannot drift apart.

The purge gap (a finding carried into P3, recorded not fixed)
-------------------------------------------------------------
``splits.purge_gap_hours`` is 192 h, but the configured dates leave a purge gap of
**zero hours**: train_end is 2023-08-31 and test_start is 2023-09-01. If train_end
means "the last allowed origin", then an origin on 2023-08-31 with horizon 24 has
its target at 2023-09-01 — inside the frozen test window. This module therefore
implements the stricter reading for its own statistics: a row is training data
only while ``timestamp < test_start``, and P3's EDA counts training pairs with
``origin + horizon < test_start``.

**P4 must implement the split explicitly and test it**: the last admissible
training origin for horizon ``h`` is strictly before ``test_start - h hours``.
This module does not build splits (that is P4's ``splits.py``); it only refuses to
compute anything past the boundary.
"""

from __future__ import annotations

from collections.abc import Callable
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from airquality.config import Config, load_config

PHASE = "P3"

#: Column the guard expects in a cleaned frame. Raw frames use ``collected_at``
#: (naive IST) and are not accepted: a naive timestamp cannot be compared with a
#: UTC boundary without silently assuming a timezone, which is the bug this whole
#: phase is trying to prevent.
DEFAULT_COLUMN = "timestamp_utc"


class TestWindowLeakError(ValueError):
    """A frame reaching into the frozen test window was handed to an analysis."""


def test_window_bounds(config: Config | None = None) -> tuple[pd.Timestamp, pd.Timestamp]:
    """Return ``(start, end_exclusive)`` of the frozen test window, in aware UTC.

    The dates in the config are local calendar dates, so they are localised in
    ``target.local_timezone`` first and converted once. Never hardcode either
    boundary in analysis code.
    """
    config = config or load_config()
    zone = ZoneInfo(config.local_timezone)
    start = pd.Timestamp(config.splits.test_start).tz_localize(zone).tz_convert("UTC")
    end = (
        pd.Timestamp(config.splits.test_end) + pd.Timedelta(days=1)
    ).tz_localize(zone).tz_convert("UTC")
    return start, end


def _aware(series: pd.Series, column: str) -> pd.Series:
    """Reject a naive or non-datetime column instead of guessing its timezone."""
    if not pd.api.types.is_datetime64_any_dtype(series):
        raise TypeError(f"{column} must be a datetime column, got {series.dtype}")
    if not isinstance(series.dtype, pd.DatetimeTZDtype):
        raise ValueError(
            f"{column} is timezone-naive: convert it with io.to_utc before it reaches "
            "an analysis, or the training/test comparison is 5.5 hours wrong"
        )
    return series.dt.tz_convert("UTC")


def training_frame(
    frame: pd.DataFrame,
    *,
    column: str = DEFAULT_COLUMN,
    config: Config | None = None,
) -> pd.DataFrame:
    """Return only the rows strictly before the frozen test window.

    A copy, so a caller cannot mutate the frame it was handed. The boundary hour
    itself (18:30 UTC on 31 August, the first test hour) is removed.
    """
    if column not in frame.columns:
        raise KeyError(f"{column} is not in the frame: {list(frame.columns)}")
    start, _ = test_window_bounds(config)
    stamps = _aware(frame[column], column)
    return frame.loc[stamps < start].copy()


def assert_no_test_window(
    frame: pd.DataFrame,
    *,
    column: str = DEFAULT_COLUMN,
    config: Config | None = None,
) -> None:
    """Raise :class:`TestWindowLeakError` if any row lies in the test window.

    Raises rather than trimming: a statistic computed over the test set is
    exactly the accident this guard exists to catch, and silently trimming it
    would hide the bug instead of revealing it.
    """
    if column not in frame.columns:
        raise KeyError(f"{column} is not in the frame: {list(frame.columns)}")
    start, _ = test_window_bounds(config)
    stamps = _aware(frame[column], column)
    inside = stamps >= start
    if bool(inside.any()):
        first = stamps[inside].min()
        raise TestWindowLeakError(
            f"{int(inside.sum())} row(s) reach into the frozen test window "
            f"(first at {first.isoformat()}, window opens {start.isoformat()}). "
            "Use guard.training_frame() to obtain the training slice."
        )


def training_statistic[T](
    frame: pd.DataFrame,
    statistic: Callable[[pd.DataFrame], T],
    *,
    column: str = DEFAULT_COLUMN,
    config: Config | None = None,
) -> T:
    """Apply ``statistic`` to a frame, refusing to run if it contains test rows.

    This is the form for code that is *expected* to be handed a training slice:
    a full frame is a bug, and the error names the row that caused it.
    """
    assert_no_test_window(frame, column=column, config=config)
    return statistic(frame)


# --------------------------------------------------------------------------
# P7: the explicit, audited final-test mode
# --------------------------------------------------------------------------
# The frozen window is read **exactly once** in this project, by P7, and this is the
# only door. It is a separate pair of functions rather than a flag on the ordinary
# ones on purpose: a boolean defaulting to False on the guard every other phase
# calls would be one careless argument away from scoring the test set by accident,
# and a reader of the diff would have no reason to look twice. Here the call site
# has to name the mode, and the mode refuses any window that is not the configured
# one -- so a caller cannot widen it, shift it or pass a "roughly the same" range.
FINAL_TEST_MODE = (
    "P7 final-test mode: the configured frozen window, read once, through "
    "guard.final_test_frame() / guard.assert_final_test_window()."
)


class FinalTestWindowError(ValueError):
    """The final-test mode was asked for a window that is not the frozen one."""


def final_test_bounds(
    config: Config | None = None,
    *,
    window: tuple[object, object] | None = None,
) -> tuple[pd.Timestamp, pd.Timestamp]:
    """The frozen window, or raise if ``window`` is anything other than it.

    ``window`` exists so that the refusal is testable and so that a reader of the
    calling code can see which bounds it believes it is using. It is not an
    override: it must equal :func:`test_window_bounds` exactly, in UTC, or the call
    fails. Naive timestamps are refused rather than localised, because guessing the
    zone is the bug the guard exists to prevent.
    """
    start, end = test_window_bounds(config)
    if window is None:
        return start, end
    given_start = pd.Timestamp(window[0])
    given_end = pd.Timestamp(window[1])
    for label, stamp in (("start", given_start), ("end", given_end)):
        if stamp.tzinfo is None:
            raise FinalTestWindowError(
                f"the final-test {label} {stamp.isoformat()} is timezone-naive: the "
                "frozen window is aware UTC and a naive bound cannot be compared "
                "without assuming a zone"
            )
    given_start = given_start.tz_convert("UTC")
    given_end = given_end.tz_convert("UTC")
    if given_start != start or given_end != end:
        raise FinalTestWindowError(
            "the final-test mode may only read the configured frozen window "
            f"[{start.isoformat()}, {end.isoformat()}); it was handed "
            f"[{given_start.isoformat()}, {given_end.isoformat()}). Shifted, widened or "
            "narrowed windows are refused: a partial window is not the pre-registered "
            "evaluation."
        )
    return start, end


def final_test_frame(
    frame: pd.DataFrame,
    *,
    column: str = DEFAULT_COLUMN,
    config: Config | None = None,
    window: tuple[object, object] | None = None,
) -> pd.DataFrame:
    """Rows of ``frame`` inside the frozen window. **P7 only.**

    A copy, and a loud failure on an empty result: a final evaluation that silently
    scored nothing is worse than one that did not run.
    """
    if column not in frame.columns:
        raise KeyError(f"{column} is not in the frame: {list(frame.columns)}")
    start, end = final_test_bounds(config, window=window)
    stamps = _aware(frame[column], column)
    inside = np.asarray((stamps >= start) & (stamps < end))
    if not bool(inside.any()):
        raise FinalTestWindowError(
            f"no row of {len(frame)} lies inside the frozen window "
            f"[{start.isoformat()}, {end.isoformat()})"
        )
    return frame.loc[inside].copy()


def assert_final_test_window(
    frame: pd.DataFrame,
    *,
    column: str = DEFAULT_COLUMN,
    config: Config | None = None,
    window: tuple[object, object] | None = None,
) -> None:
    """Raise unless **every** row lies inside the configured frozen window.

    The complement of :func:`assert_no_test_window`: a frame handed to the P7 metric
    path must be entirely test-window data, so a training row leaking in is the bug
    this catches. Together the two assertions say "this is training" or "this is the
    frozen window" and leave no unnamed middle.
    """
    if column not in frame.columns:
        raise KeyError(f"{column} is not in the frame: {list(frame.columns)}")
    start, end = final_test_bounds(config, window=window)
    stamps = _aware(frame[column], column)
    outside = np.asarray((stamps < start) | (stamps >= end))
    if bool(outside.any()):
        first = stamps[outside].min() if (stamps[outside] < start).any() else stamps[outside].max()
        raise FinalTestWindowError(
            f"{int(outside.sum())} row(s) of {len(frame)} lie outside the frozen window "
            f"[{start.isoformat()}, {end.isoformat()}) "
            f"(first at {first.isoformat()}). The final-test path scores the frozen "
            "window and nothing else."
        )
