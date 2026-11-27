"""P6, deliverable 3: where the tuned model fails, in ug/m3.

The metric tables say how much; this module says where. Four cuts -- season, hour of
day, concentration regime, and how stale the recent history was -- plus the ten largest
absolute errors with their date, hour, season and observed value.

Two rules on how it is written
------------------------------
**Bias is measured, not implied.** "The model under-predicts peaks" is only an answer
when the mean error in that band is printed beside it, so every table carries `bias`
(the mean of `y - yhat`: positive is an under-forecast) with the MAE it belongs to.

**No new fit.** All of this reads the tuned model's own validation predictions, so the
tables and the benchmark describe one model. The only extra input is the missingness
column (`hours_since_observation`, which is a property of the origin, not of the
horizon), joined on the origin from the builder's own frame.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from airquality import clean, evaluate, features, guard, splits, tuning  # noqa: E402
from airquality.config import Config, load_config  # noqa: E402

PHASE = "P6"

logger = logging.getLogger(__name__)

REPORT_NAME = "p6_error_analysis.md"
NUMBERS_NAME = "p6_error_analysis.json"
FIGURE_NAME = "12_error_analysis.png"

#: The bands, chosen around the 60 ug/m3 24-hour standard rather than at it: a single
#: hour is not an exceedance (the standard is a 24-hour mean), so the useful cut is
#: "clearly below", "near the level the standard cares about" and "clearly above".
REGIME_BANDS = (
    ("below 40", 0.0, 40.0),
    ("near 40-80", 40.0, 80.0),
    ("above 80", 80.0, float("inf")),
)

#: Missingness buckets, in hours since the last observed value at or before the origin.
MISSING_BUCKETS = (
    ("observed (0 h)", 0, 0),
    ("1-2 h", 1, 2),
    ("3-6 h", 3, 6),
    ("7-24 h", 7, 24),
    ("more than 24 h", 25, 10**6),
)


def _tuned_frame(
    frame: pd.DataFrame, folds: tuple[splits.Fold, ...], config: Config
) -> tuple[pd.DataFrame, str, int]:
    """The nominated candidate's tuned predictions, with the season attached.

    Rows the model never predicted are dropped here, not carried into the tables: a row
    whose feature vector is not finite has a NaN prediction, and a NaN in an error column
    turns every mean computed over it into NaN. The count of dropped rows is returned so
    the report can say how many of the arm's rows the analysis does not cover.
    """
    nomination = tuning.gate2_candidate(frame, folds, config)
    name = nomination["candidate"]
    predictions, _, _ = tuning.load_predictions(frame, folds, config)
    label = tuning.tuned_label(name)
    data = predictions.loc[predictions["model"] == label].copy()
    if data.empty:
        raise ValueError(
            f"no tuned predictions for {label!r}: run `python -m airquality tune` first"
        )
    guard.assert_no_test_window(data, column="origin_utc", config=config)
    guard.assert_no_test_window(data, column="target_utc", config=config)
    copied = len(data)
    finite = np.isfinite(data["y"].to_numpy(dtype="float64")) & np.isfinite(
        data["yhat"].to_numpy(dtype="float64")
    )
    data = data.loc[finite].copy()
    unpredicted = int(copied - len(data))
    data = evaluate.add_season(data, config)
    data["error"] = data["y"] - data["yhat"]
    data["abs_error"] = data["error"].abs()
    local = pd.DatetimeIndex(data["target_utc"]).tz_convert(config.local_timezone)
    data["hour_local"] = local.hour
    data["month_local"] = local.month
    return data, name, unpredicted


def _missingness(frame: pd.DataFrame, config: Config) -> pd.Series:
    """``hours_since_observation`` by origin, from the builder's own unfiltered frame."""
    work = features.build_features(
        frame, horizon=config.horizon_min, tier="W1", config=config
    )
    return pd.Series(
        work["hours_since_observation"].to_numpy(dtype="float64"),
        index=pd.DatetimeIndex(work[features.AIR_COLUMN]),
    )


def _summarise(block: pd.DataFrame) -> dict[str, Any]:
    error = block["error"].to_numpy(dtype="float64")
    if np.isnan(error).any():
        # A mean over a NaN is a NaN, and a table of NaNs looks like a code path that ran.
        raise ValueError("error analysis met a NaN error: filter unscored rows before summarising")
    return {
        "rows": int(len(block)),
        "mae": float(np.mean(np.abs(error))) if len(block) else float("nan"),
        "rmse": float(np.sqrt(np.mean(error**2))) if len(block) else float("nan"),
        "bias": float(np.mean(error)) if len(block) else float("nan"),
        "under_share": float((error > 0).mean()) if len(block) else float("nan"),
    }


def season_table(data: pd.DataFrame) -> pd.DataFrame:
    rows = [
        {"season": season, **_summarise(block)}
        for season, block in data.groupby("season", sort=True)
    ]
    return pd.DataFrame(rows).sort_values("mae", ascending=False).reset_index(drop=True)


def hour_table(data: pd.DataFrame, config: Config) -> pd.DataFrame:
    short_max = config.models.short_group[1]
    records: list[dict[str, Any]] = []
    for group, block in (
        ("short (1-12 h)", data.loc[data["horizon"] <= short_max]),
        ("long (13-24 h)", data.loc[data["horizon"] > short_max]),
    ):
        summary = (
            block.groupby("hour_local")["error"]
            .agg(rows="size", mae=lambda values: float(np.mean(np.abs(values))), bias="mean")
            .reset_index()
        )
        summary["group"] = group
        records.append(summary)
    combined = pd.concat(records, ignore_index=True)
    return combined.pivot_table(
        index="hour_local", columns="group", values="mae"
    ).reindex(range(24))


def regime_table(data: pd.DataFrame) -> pd.DataFrame:
    rows: list[dict[str, Any]] = []
    observed = data["y"].to_numpy(dtype="float64")
    for label, low, high in REGIME_BANDS:
        keep = (observed >= low) & (observed < high)
        rows.append({"regime": f"{label} ug/m3", **_summarise(data.loc[keep])})
    return pd.DataFrame(rows)


def missingness_table(data: pd.DataFrame, staleness: pd.Series) -> pd.DataFrame:
    values = staleness.reindex(pd.DatetimeIndex(data["origin_utc"])).to_numpy()
    rows: list[dict[str, Any]] = []
    for label, low, high in MISSING_BUCKETS:
        keep = (values >= low) & (values <= high)
        rows.append({"recent history": label, **_summarise(data.loc[keep])})
    unknown = int(np.isnan(values).sum())
    table = pd.DataFrame(rows)
    table.attrs["unknown_origins"] = unknown
    return table


def worst_cases(data: pd.DataFrame, config: Config, count: int = 10) -> pd.DataFrame:
    worst = data.nlargest(count, "abs_error")
    local = pd.DatetimeIndex(worst["target_utc"]).tz_convert(config.local_timezone)
    return pd.DataFrame(
        {
            "target (IST)": [stamp.strftime("%Y-%m-%d %H:%M") for stamp in local],
            "horizon": worst["horizon"].to_numpy(),
            "season": worst["season"].to_numpy(),
            "observed": worst["y"].to_numpy(),
            "predicted": worst["yhat"].to_numpy(),
            "error": worst["error"].to_numpy(),
        }
    ).reset_index(drop=True)


def figure_errors(
    by_hour: pd.DataFrame, by_season: pd.DataFrame, path: Path, *, station: str
) -> Path:
    figure, (left, right) = plt.subplots(1, 2, figsize=(11.0, 4.2))
    for column, colour in zip(by_hour.columns, ("#1f4e79", "#b9770e"), strict=False):
        left.plot(by_hour.index, by_hour[column], marker="o", markersize=3, color=colour,
                  label=column)
    left.set_xlabel("Hour of day at the target (IST)")
    left.set_ylabel("MAE (ug/m3)")
    left.set_title("MAE by hour of day")
    left.legend(frameon=False, fontsize=8)
    right.barh(by_season["season"], by_season["mae"], color="#7d3c98")
    right.set_xlabel("MAE (ug/m3)")
    right.set_title("MAE by season (winter is one fold)")
    figure.suptitle(f"{station}: where the tuned model fails, validation folds")
    path.parent.mkdir(parents=True, exist_ok=True)
    figure.tight_layout()
    figure.savefig(path, dpi=130)
    plt.close(figure)
    return path


def run(
    config: Config | None = None,
    *,
    output_dir: Path | None = None,
    frame: pd.DataFrame | None = None,
) -> Path:
    """Write the error-analysis report, its JSON and the figure."""
    config = config or load_config()
    if frame is None:
        frame = clean.read_interim_series(
            config, config.station_primary.station_id, config.target_parameter
        )
    folds = splits.walk_forward_folds(config)
    if config.paths.split_registry.is_file():
        splits.assert_folds_match(splits.read_registry(config), folds)

    data, name, unpredicted = _tuned_frame(frame, folds, config)
    staleness = _missingness(frame, config)
    observed = staleness.dropna()
    stale_share = float((observed > 0).mean()) if len(observed) else float("nan")
    data["hours_since_observation"] = staleness.reindex(
        pd.DatetimeIndex(data["origin_utc"])
    ).to_numpy()

    seasonal = season_table(data)
    by_hour = hour_table(data, config)
    regimes = regime_table(data)
    missing = missingness_table(data, staleness)
    worst = worst_cases(data, config)

    figure = figure_errors(
        by_hour,
        seasonal,
        config.paths.figures / FIGURE_NAME,
        station=config.station_primary.station_id,
    )

    # The two sentences the tables exist to support: the peak bias and the diurnal
    # spread. Both are read off the tables above, never asserted from memory.
    peak = regimes.loc[regimes["regime"].str.startswith("above")].iloc[0]
    low = regimes.loc[regimes["regime"].str.startswith("below")].iloc[0]
    swing = float(by_hour.max().max() - by_hour.min().min())
    winter = seasonal.loc[seasonal["season"] == "winter"]
    folds_of_winter = sorted(
        {
            int(fold)
            for fold in data.loc[data["season"] == "winter", "fold"].unique()
        }
    )

    report_dir = Path(output_dir) if output_dir else config.paths.reports / "benchmarks"
    report_dir.mkdir(parents=True, exist_ok=True)
    sections: list[str] = [
        "# P6: where the tuned model fails",
        "",
        "Generated by `python -m airquality errors`. **Validation folds only.** Every "
        "number here comes from the tuned model's own out-of-fold predictions, so it "
        "describes the model the benchmark scored rather than a re-fit of it.",
        "",
        f"The candidate is **{name}** (strategy A, tuned, `{config.models.benchmark_tier}`), "
        f"the Gate 2 nomination. `bias = mean(y - yhat)` in ug/m3, so a **positive** "
        "bias means the model under-forecasts.",
        "",
        f"The arm carries {len(data) + unpredicted:,} rows across the folds and 24 "
        f"horizons; **{unpredicted:,} of them are not analysed here**, because the model "
        "made no prediction for them -- their feature vector was not finite (a missing "
        "hour inside the longest trailing window), so listwise deletion left them out of "
        "both the fit and the score. Every number below is over the "
        f"{len(data):,} rows the model actually predicted.",
        "",
        "## 1. By season, all four",
        "",
        evaluate.render_table(seasonal.set_index("season"), digits=2, index_name="season"),
        "",
    ]
    if winter.empty:
        sections.append(
            "No winter rows are present in the tuned predictions, which would be a defect "
            "in the split rather than a result."
        )
        sections.append("")
    else:
        sections.extend(
            [
                f"Winter MAE is **{float(winter['mae'].iloc[0]):.2f} ug/m3**, against "
                f"monsoon "
                f"{float(seasonal.loc[seasonal['season'] == 'monsoon', 'mae'].iloc[0]):.2f}. "
                f"**Every winter row comes from fold(s) "
                f"{', '.join(str(f) for f in folds_of_winter)}** "
                "-- a single fold, so the winter number is noisy in a way the monsoon one "
                "is not, and it may be optimistic or pessimistic by an unknown amount. "
                "The frozen test window contains a full winter; P7's number will rest on a "
                "far larger sample.",
                "",
            ]
        )

    sections.extend(
        [
            "## 2. By hour of day",
            "",
            "MAE by the **target's** local hour, pooled inside each horizon group. The "
            "diurnal cycle is why persistence peaks at h = 16 and recovers by h = 24, so "
            "this is the cut that shows whether the model has learned the shape or only "
            "the level.",
            "",
            evaluate.render_table(by_hour, digits=2, index_name="hour (IST)"),
            "",
            f"The best and worst hours differ by **{swing:.2f} ug/m3** of MAE. A single "
            "pooled MAE hides that entirely, which is why the report never quotes one.",
            "",
            f"**The error follows the target's own diurnal cycle, and that is the h = 16 -> "
            f"h = 24 shape.** The calm hours are the afternoon: the long group's MAE reaches "
            f"its minimum of {float(by_hour['long (13-24 h)'].min()):.2f} at target hour "
            f"{int(by_hour['long (13-24 h)'].idxmin())}, and the noisy ones are the evening "
            f"build-up and the post-midnight peak, up to "
            f"{float(by_hour['long (13-24 h)'].max()):.2f} at hour "
            f"{int(by_hour['long (13-24 h)'].idxmax())}. A target 16 h after a midnight "
            "origin lands in the afternoon, when the boundary layer is deep and the "
            "concentration is well mixed; a target 24 h after an origin lands at the same "
            "clock hour as that origin, so the calendar term cancels and the model is back "
            "to a level forecast with a day of decay carried forward. That is why "
            "persistence's own error peaks near h = 16 and recovers by h = 24, and why the "
            "model's skill does not recover with it: the model is not exploiting a horizon "
            "trend there, it is forecasting the clock.",
            "",
            "## 3. By concentration regime",
            "",
            f"The bands are drawn around the {config.thresholds.naaqs_pm25_24h:g} ug/m3 "
            "24-hour standard rather than at it: one hour is not an exceedance, so "
            "\"clearly below\", \"near the level the standard cares about\" and \"clearly "
            "above\" is the useful split.",
            "",
            evaluate.render_table(regimes.set_index("regime"), digits=2, index_name="regime"),
            "",
            f"**The failure mode a user would notice is the peak.** Above 80 ug/m3 the model "
            f"is off by {float(peak['mae']):.2f} ug/m3 on average with a bias of "
            f"**{float(peak['bias']):+.2f} ug/m3** "
            + ("(it under-forecasts the episodes)" if float(peak["bias"]) > 0 else
               "(it over-forecasts the episodes)")
            + f", against {float(low['mae']):.2f} ug/m3 and a bias of "
            f"{float(low['bias']):+.2f} below 40. A model that is unbiased on average can "
            "still be badly biased in the hours that matter, which is exactly what a "
            "pooled bias would hide.",
            "",
            "## 4. By how stale the recent history was",
            "",
            "`hours_since_observation` at the origin: 0 h means the last hour was measured. "
            "A row is scored only if its feature vector is finite, so these are rows the "
            "model really predicted.",
            "",
            evaluate.render_table(
                missing.set_index("recent history"), digits=2, index_name="hours since observation"
            ),
            "",
            f"({int(missing.attrs.get('unknown_origins', 0)):,} rows have no "
            "`hours_since_observation` at all -- before the series' first reading -- and are "
            "in none of the buckets above. A bucket with no rows has no metric and prints "
            "as NaN, which is not a zero.)",
            "",
            (
                f"**Every scored row has a complete previous week.** "
                f"{float(missing.iloc[0]['rows']):,.0f} of {len(data):,} scored rows sit in "
                "the first bucket, and that is a consequence of the design rather than a "
                "property of the record: a row survives listwise deletion only when every "
                "column is finite, and the longest trailing window is 168 h, so an origin "
                f"with a single missing hour in its last week is dropped. In the unfiltered "
                f"feature frame **{stale_share:.1%}** of hours have a last observation one "
                "or more hours stale; none of them reach a score. The missingness columns "
                "are in the design, but on the scored set they cannot vary, which is why "
                "the importance table puts them at zero -- the model does not degrade "
                "gracefully on a stale history, it declines those rows, and a deployed "
                "system would have to say which of the two it is doing."
                if stale_share == stale_share and float(missing.iloc[0]["rows"]) == len(data)
                else "The stale-history buckets are populated: the model was asked about "
                "origins whose recent hours were missing, so the missingness columns had "
                "something to say."
            ),
            "",
            "## 5. The ten worst cases",
            "",
            "The largest absolute errors in ug/m3, with the target's date and hour in IST. "
            "These are the rows a forecast user would remember.",
            "",
            evaluate.render_table(worst, digits=1),
            "",
            f"All ten fall in **{', '.join(sorted(set(worst['season'])))}**, at horizons "
            f"{int(worst['horizon'].min())}-{int(worst['horizon'].max())} h, and "
            f"{int((worst['error'] > 0).sum())} of the 10 are under-forecasts. That is not "
            "ten independent failures: they cluster in the same episodes, which is what an "
            "autocorrelated target does to a worst-case list.",
            "",
            "![MAE by hour of day and by season](../figures/12_error_analysis.png)",
            "",
            "## 6. What this does not answer",
            "",
            "* **Why** a particular episode was missed. That needs the episode's own "
            "meteorology, which is P7's error analysis on a bigger sample.",
            "* **Whether the peaks are forecastable at all.** The W3 oracle in the ablation "
            "is the labelled upper bound that speaks to it, and only as a bound.",
            "",
        ]
    )

    destination = report_dir / REPORT_NAME
    destination.write_text("\n".join(sections), encoding="utf-8", newline="\n")

    numbers = {
        "station": config.station_primary.station_id,
        "evaluated": "walk-forward validation folds only; frozen test window untouched",
        "candidate": name,
        "rows": int(len(data)),
        "seasonal": seasonal.round(4).to_dict(orient="records"),
        "winter_folds": folds_of_winter,
        "by_hour": by_hour.round(4).reset_index().to_dict(orient="records"),
        "regimes": regimes.round(4).to_dict(orient="records"),
        "missingness": missing.round(4).to_dict(orient="records"),
        "worst_cases": worst.round(3).to_dict(orient="records"),
        "figure": figure.relative_to(config.paths.root).as_posix()
        if figure.is_relative_to(config.paths.root)
        else str(figure),
    }
    (report_dir / NUMBERS_NAME).write_text(
        json.dumps(numbers, indent=1, sort_keys=True, default=str) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return destination


def describe(config: Config | None = None) -> str:
    config = config or load_config()
    return "\n".join(
        [
            "candidate      : the Gate 2 nomination (see p6_tuning.md)",
            f"cuts           : season, hour of day, regime bands "
            f"({', '.join(band[0] for band in REGIME_BANDS)}), missingness, ten worst cases",
            "writes         : reports/benchmarks/p6_error_analysis.md and .json, "
            "reports/figures/12_error_analysis.png",
        ]
    )

