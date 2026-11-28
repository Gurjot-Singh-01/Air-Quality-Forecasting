"""The evaluation tables, read from the published JSON and never recomputed.

P8 §7.2: the app may *display* published evaluation numbers; it may not compute new ones
from the frozen window. So every function here takes the parsed
``reports/final/final_evaluation.json`` and reshapes it. There is no call to
``airquality.evaluate``, no residual arithmetic on ``y`` and ``yhat``, and no window read.

Two presentation rules from the report carry over, because they are the ones a reader
would otherwise have to reconstruct:

* **Every table states its row count.** The ``rows`` column is carried through, never
  dropped for a cleaner look.
* **The reference behind a skill column is named.** ``skill_vs_persistence`` is measured
  against the newest observation the model could see (``lag_1``, one hour before the
  origin), not against the ``persistence`` row printed beside it, which is the stronger
  origin-hour forecast. ``docs/evaluation_report.md`` §2.1 has the reconciliation.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from airquality import baselines
from airquality.config import Config, load_config

#: The four seasons, in the order the report uses.
SEASON_ORDER = ("winter", "pre_monsoon", "monsoon", "post_monsoon")

#: The reference behind the skill column, in the words the interface uses.
SKILL_REFERENCE = (
    "skill_vs_persistence is 1 - MSE(model) / MSE(persistence), where the persistence "
    "term is built from lag_1 -- the value one hour before the origin, the newest "
    "observation the model was allowed to see. It is not the `persistence` row printed "
    "beside it, which is the forecast from the origin hour itself and is one hour fresher. "
    "See docs/evaluation_report.md section 2.1."
)


def candidate_label(evaluation: dict[str, Any]) -> str:
    """The nominated model's label as the published tables spell it."""
    return f"{evaluation['candidate']} ({evaluation.get('strategy', 'A')}, tuned)"


def _frame(records: list[dict[str, Any]]) -> pd.DataFrame:
    return pd.DataFrame(records) if records else pd.DataFrame()


def metrics_frame(evaluation: dict[str, Any]) -> pd.DataFrame:
    """All 96 published metric rows: 24 horizons x 4 arms."""
    return _frame(evaluation.get("metrics", []))


def per_horizon_table(evaluation: dict[str, Any]) -> pd.DataFrame:
    """The candidate's 24 rows with the persistence reference beside them.

    The comparison the headline rests on: same rows, same horizons, the stronger
    baseline printed next to the model.
    """
    metrics = metrics_frame(evaluation)
    if metrics.empty:
        return pd.DataFrame()
    label = candidate_label(evaluation)
    model = metrics.loc[metrics["model"] == label].set_index("horizon")
    reference = metrics.loc[metrics["model"] == "persistence"].set_index("horizon")
    rows: list[dict[str, Any]] = []
    for horizon in sorted(model.index):
        if horizon not in reference.index:
            continue
        left = model.loc[horizon]
        right = reference.loc[horizon]
        rows.append(
            {
                "horizon": int(horizon),
                "rows": int(left["rows"]),
                "mae": float(left["mae"]),
                "persistence_mae": float(right["mae"]),
                "mae_gain": float(right["mae"]) - float(left["mae"]),
                "rmse": float(left["rmse"]),
                "bias": float(left["bias"]),
                "r2": float(left["r2"]),
                "skill_vs_lag1": float(left["skill_vs_persistence"]),
            }
        )
    table = pd.DataFrame(rows)
    table["beats_persistence"] = table["mae"] < table["persistence_mae"]
    return table


def headline(evaluation: dict[str, Any], horizon: int) -> dict[str, Any]:
    """One horizon's numbers, as the Overview page quotes them."""
    table = per_horizon_table(evaluation)
    row = table.loc[table["horizon"] == int(horizon)]
    if row.empty:
        raise KeyError(f"h={horizon} is not in the published per-horizon table")
    record = row.iloc[0].to_dict()
    for key in ("horizon", "rows"):
        record[key] = int(record[key])
    return record


def wins_at_every_horizon(evaluation: dict[str, Any]) -> int:
    """How many of the 24 horizons beat the persistence row on MAE. Should be 24."""
    table = per_horizon_table(evaluation)
    return int(table["beats_persistence"].sum())


def group_table(evaluation: dict[str, Any]) -> pd.DataFrame:
    """Pooled short/long metrics for the candidate and its references."""
    frame = _frame(evaluation.get("groups", []))
    if frame.empty:
        return frame
    keep = ["group", "model", "rows", "mae", "rmse", "bias", "r2", "skill_vs_persistence"]
    return frame.loc[:, [column for column in keep if column in frame.columns]].rename(
        columns={"skill_vs_persistence": "skill_vs_lag1"}
    )


def event_table(evaluation: dict[str, Any], horizon: int = 24) -> pd.DataFrame:
    """The 24-hour-mean exceedance confusion at one horizon, all four arms."""
    frame = _frame(evaluation.get("event", []))
    if frame.empty:
        return frame
    block = frame.loc[frame["horizon"] == int(horizon)]
    keep = [
        "model",
        "rows",
        "tp",
        "fp",
        "fn",
        "tn",
        "precision",
        "recall",
        "f1",
        "actual_rate",
        "predicted_rate",
    ]
    return block.loc[:, [column for column in keep if column in block.columns]].reset_index(
        drop=True
    )


def day_table(evaluation: dict[str, Any], horizon: int = 24) -> pd.DataFrame:
    """Exceedance days at one horizon: a local day whose own daily mean passes."""
    frame = _frame(evaluation.get("days", []))
    if frame.empty:
        return frame
    block = frame.loc[frame["horizon"] == int(horizon)]
    keep = [
        "model",
        "days",
        "days_actual",
        "days_predicted",
        "tp",
        "fp",
        "fn",
        "tn",
        "precision",
        "recall",
        "f1",
        "rows",
    ]
    return block.loc[:, [column for column in keep if column in block.columns]].reset_index(
        drop=True
    )


def seasonal_table(evaluation: dict[str, Any]) -> pd.DataFrame:
    """Per-season MAE, RMSE and bias for every arm, target-hour seasons."""
    frame = _frame(evaluation.get("seasonal", []))
    if frame.empty:
        return frame
    frame = frame.copy()
    frame["season"] = pd.Categorical(frame["season"], categories=list(SEASON_ORDER), ordered=True)
    keep = ["season", "model", "rows", "mae", "rmse", "bias"]
    return frame.loc[:, [column for column in keep if column in frame.columns]].sort_values(
        ["season", "model"]
    ).reset_index(drop=True)


def seasonal_candidate_table(evaluation: dict[str, Any]) -> pd.DataFrame:
    """The candidate's four seasons alone, with the validation estimate beside winter."""
    label = candidate_label(evaluation)
    table = seasonal_table(evaluation)
    block = table.loc[table["model"] == label].reset_index(drop=True)
    return block.loc[:, ["season", "rows", "mae", "rmse", "bias"]]


def coverage_table(evaluation: dict[str, Any]) -> pd.DataFrame:
    """Block conformal against i.i.d. split conformal, per level and horizon group."""
    frame = _frame(evaluation.get("interval_coverage", []))
    if frame.empty:
        return frame
    block = frame.loc[frame["method"] == "block conformal"].set_index(["group", "level"])
    iid = frame.loc[frame["method"] != "block conformal"].set_index(["group", "level"])
    rows: list[dict[str, Any]] = []
    for key in sorted(block.index, key=lambda item: (item[0], item[1])):
        group, level = key
        left = block.loc[key]
        right = iid.loc[key] if key in iid.index else None
        rows.append(
            {
                "group": group,
                "level": float(level),
                "nominal": float(left["nominal"]),
                "block_coverage": float(left["coverage"]),
                "block_gap": float(left["gap"]),
                "block_width": float(left["width"]),
                "iid_coverage": float(right["coverage"]) if right is not None else float("nan"),
                "iid_gap": float(right["gap"]) if right is not None else float("nan"),
                "iid_width": float(right["width"]) if right is not None else float("nan"),
                "rows": int(left["rows"]),
            }
        )
    table = pd.DataFrame(rows)
    table["block_meets_nominal"] = table["block_gap"] >= 0.0
    table["iid_meets_nominal"] = table["iid_gap"] >= 0.0
    return table


def coverage_scorecard(evaluation: dict[str, Any]) -> dict[str, Any]:
    """How many of the level x group cells each method reaches nominal coverage.

    A method that misses nominal is named a failed method in those words on the page --
    the report does not soften it, and neither does this.
    """
    table = coverage_table(evaluation)
    if table.empty:
        return {"cells": 0, "block_met": 0, "iid_met": 0, "block_misses": [], "iid_misses": []}
    return {
        "cells": int(len(table)),
        "block_met": int(table["block_meets_nominal"].sum()),
        "iid_met": int(table["iid_meets_nominal"].sum()),
        "block_misses": [
            f"{row.group}, {int(row.level * 100)} %: {row.block_coverage:.3f}"
            for row in table.loc[~table["block_meets_nominal"]].itertuples()
        ],
        "iid_misses": [
            f"{row.group}, {int(row.level * 100)} %: {row.iid_coverage:.3f}"
            for row in table.loc[~table["iid_meets_nominal"]].itertuples()
        ],
    }


def coverage_seasonal_table(evaluation: dict[str, Any]) -> pd.DataFrame:
    """Seasonal coverage of the block method, against nominal. No i.i.d. arm was run."""
    frame = _frame(evaluation.get("interval_seasonal", []))
    if frame.empty:
        return frame
    frame = frame.copy()
    frame["season"] = pd.Categorical(
        frame["season"], categories=list(SEASON_ORDER), ordered=True
    )
    keep = ["season", "level", "rows", "nominal", "coverage", "gap", "width"]
    table = frame.loc[:, [column for column in keep if column in frame.columns]]
    table = table.sort_values(["season", "level"]).reset_index(drop=True)
    table["meets_nominal"] = table["gap"] >= 0.0
    return table


def seasonal_shortfalls(evaluation: dict[str, Any]) -> list[str]:
    """Every season x level cell where the block method misses its nominal coverage."""
    table = coverage_seasonal_table(evaluation)
    if table.empty:
        return []
    missed = table.loc[~table["meets_nominal"]]
    return [
        f"{row.season} at {int(row.level * 100)} %: {row.coverage:.3f} against "
        f"{row.nominal:.2f} ({row.gap * 100:+.1f} points, {int(row.rows):,} rows)"
        for row in missed.itertuples()
    ]


def tier_table(evaluation: dict[str, Any]) -> pd.DataFrame:
    """The pre-registered W0-vs-W1 replication on the frozen window."""
    frame = _frame(evaluation.get("tier_gaps", []))
    if frame.empty:
        return frame
    keep = ["cut", "rows", "mae_gap", "gap_low", "gap_high", "includes_zero", "mse_gain", "blocks"]
    return frame.loc[:, [column for column in keep if column in frame.columns]].rename(
        columns={
            "mae_gap": "mae_gap_w1_minus_w0",
            "gap_low": "low",
            "gap_high": "high",
            "includes_zero": "interval_includes_zero",
            "mse_gain": "mse_gain_w1_over_w0",
        }
    )


def w2_table(evaluation: dict[str, Any]) -> pd.DataFrame:
    """The W2 diagnostic inside its archived lead, against W1."""
    frame = _frame(evaluation.get("w2_gaps", []))
    if frame.empty:
        return frame
    keep = ["cut", "rows", "mae_gap", "gap_low", "gap_high", "includes_zero", "mse_gain", "blocks"]
    return frame.loc[:, [column for column in keep if column in frame.columns]].rename(
        columns={
            "mae_gap": "mae_gap_w2_minus_w1",
            "gap_low": "low",
            "gap_high": "high",
            "includes_zero": "interval_includes_zero",
            "mse_gain": "mse_gain_w2_over_w1",
        }
    )


def sensitivity_table(evaluation: dict[str, Any]) -> pd.DataFrame:
    """The boosting sensitivity arm at the headline horizons, on identical rows."""
    return _frame(evaluation.get("sensitivity", []))


def coverage_frame(evaluation: dict[str, Any]) -> pd.DataFrame:
    """Window coverage: observed hours of grid hours, per season, with usable days."""
    return _frame(evaluation.get("coverage", []))


def coverage_row(evaluation: dict[str, Any], season: str = "ALL") -> dict[str, Any]:
    frame = coverage_frame(evaluation)
    if frame.empty:
        return {}
    row = frame.loc[frame["season"] == season]
    return {} if row.empty else row.iloc[0].to_dict()


def stale_history(evaluation: dict[str, Any]) -> dict[str, Any]:
    """The decline evidence the Data-and-limits page states."""
    return dict(evaluation.get("stale_history", {}))


# --------------------------------------------------------------------------
# the committed slice
# --------------------------------------------------------------------------
#: The project's own definition of a usable day (P7 uses it for exceedance days): a local
#: day with at least 18 of its 24 hours present. It is also the right bar for the chart,
#: because this record has **no** seven-day run with every hour present -- the longest run
#: of fully complete local days is three, at both headline horizons. Filling the gap would
#: be imputation by another name, so the week is drawn on usable days and says so.
USABLE_DAY_HOURS = 18


def complete_week(
    slice_frame: pd.DataFrame,
    season: str,
    horizon: int,
    config: Config | None = None,
    *,
    min_day_hours: int = USABLE_DAY_HOURS,
) -> pd.DataFrame:
    """One week of the slice for the chart: seven consecutive *usable* local days.

    A chart drawn across a day with four observations invites the reader to read a gap as
    a fall, so the window has to be seven consecutive days that each clear the usable-day
    bar. It returns an empty frame rather than a partial week when no such window exists.
    """
    config = config or load_config()
    block = slice_frame.loc[
        (slice_frame["season"] == season) & (slice_frame["horizon"] == int(horizon))
    ].copy()
    if block.empty:
        return block
    local_day = pd.DatetimeIndex(block["origin_utc"]).tz_convert(config.local_timezone).normalize()
    counts = pd.Series(1, index=local_day).groupby(level=0).sum()
    counts = counts.reindex(
        pd.date_range(counts.index.min(), counts.index.max(), freq="D"), fill_value=0
    )
    run = 0
    start: pd.Timestamp | None = None
    first: pd.Timestamp | None = None
    for day, hours in counts.items():
        if hours >= min_day_hours:
            run += 1
            if run == 1:
                start = day
            if run == 7:
                first = start
                break
        else:
            run = 0
            start = None
    if first is None:
        return block.iloc[0:0]
    mask = (local_day >= first) & (local_day <= first + pd.Timedelta(days=6))
    return block.loc[mask].sort_values("origin_utc").reset_index(drop=True)


def slice_summary(slice_frame: pd.DataFrame) -> pd.DataFrame:
    """Rows per horizon and season in the committed slice, with the total."""
    if slice_frame.empty:
        return pd.DataFrame()
    table = (
        slice_frame.groupby(["horizon", "season"], observed=True)
        .size()
        .reset_index(name="rows")
        .sort_values(["horizon", "season"])
    )
    total = pd.DataFrame(
        [
            {
                "horizon": int(slice_frame["horizon"].max()),
                "season": "all",
                "rows": int(len(slice_frame)),
            }
        ]
    )
    _ = total  # the caller states the total; the table states its own rows per cell.
    return table


def slice_weeks(slice_frame: pd.DataFrame, config: Config | None = None) -> pd.DataFrame:
    """One complete week per season per horizon, with its season label, or fewer rows."""
    config = config or load_config()
    blocks: list[pd.DataFrame] = []
    for horizon in sorted(slice_frame["horizon"].unique()):
        for season in SEASON_ORDER:
            week = complete_week(slice_frame, season, int(horizon), config)
            if not week.empty:
                blocks.append(week)
    return pd.concat(blocks, ignore_index=True) if blocks else slice_frame.iloc[0:0]


_ = (baselines, np)  # names kept for callers importing them from this module
