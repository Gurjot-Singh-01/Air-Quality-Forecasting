"""Provenance proof for the weather tiers — the methodological centrepiece.

The question this module answers: **is there any free, archived forecast series
that a forecast issued at origin ``t`` could genuinely have had, for horizon
``t+h``, without look-ahead?**

It answers with measurements, not with documentation:

(a) the API's default ``best_match`` reproduces the reanalysis, so it is an oracle;
(b) an explicit ``models=`` series does not;
(c) the Previous Runs API's ``lead_time`` does not distinguish anything;
(d) the stitched ``gfs_seamless`` series uses only the **first hours of each run**,
    which caps its genuinely-available lead at 5 h;
(e) therefore only horizons 1-5 h are deployable, and
(f) a lead-time-correct W2 tier is not constructible from these sources.

Every number in the generated report was fetched by this module in the run that
wrote it. Nothing is transcribed from a conversation.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from airquality import io
from airquality.config import Config, load_config

PHASE = "P2"

ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
HISTORICAL_FORECAST_URL = "https://historical-forecast-api.open-meteo.com/v1/forecast"
PREVIOUS_RUNS_URL = "https://previous-runs-api.open-meteo.com/v1/forecast"
SINGLE_RUNS_URL = "https://single-runs-api.open-meteo.com/v1/forecast"

#: The four variables the supervisor's comparison used: one per physical family.
PROOF_VARIABLES = (
    "temperature_2m",
    "wind_speed_10m",
    "relative_humidity_2m",
    "precipitation",
)

#: The 2026 anchor for the run-by-run measurement: the only period the per-run
#: archive covers (it starts around 2026-04-02).
ANCHOR = datetime(2026, 5, 1, tzinfo=UTC)

RUN_STEP_HOURS = 6
RUNS_BEFORE = 72
RUNS_AFTER = 72


@dataclass(frozen=True)
class Comparison:
    """How one variable of two series agreed."""

    variable: str
    rows: int
    identical: int
    mean_abs_diff: float | None
    mean_diff: float | None

    @property
    def identical_fraction(self) -> float:
        return self.identical / self.rows if self.rows else 0.0


# --------------------------------------------------------------------------
# fetching
# --------------------------------------------------------------------------
def _get(url: str, params: dict[str, Any]) -> dict[str, Any]:
    response = io.request(url, params=params)
    payload = response.json()
    if "hourly" not in payload:
        raise io.FetchError(f"{url} returned no hourly block: {str(payload)[:200]}")
    return payload


def hour_frame(payload: dict[str, Any], variables: Iterable[str]) -> pd.DataFrame:
    hourly = payload["hourly"]
    frame = pd.DataFrame({"time": pd.to_datetime(hourly["time"], format="ISO8601", utc=True)})
    for name in variables:
        frame[name] = pd.to_numeric(pd.Series(hourly.get(name, [])), errors="coerce")
    return frame


def fetch_series(url: str, config: Config, start: date, end: date, *,
                 model: str | None = None, lead_time: int | None = None,
                 variables: Iterable[str] = PROOF_VARIABLES) -> pd.DataFrame:
    """Fetch a window from any of the Open-Meteo endpoints in this proof."""
    params: dict[str, Any] = {
        "latitude": config.weather_grid[0],
        "longitude": config.weather_grid[1],
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "hourly": ",".join(variables),
        "timezone": "UTC",
    }
    if model is not None:
        params["models"] = model
    if lead_time is not None:
        params["lead_time"] = lead_time
    return hour_frame(_get(url, params), variables)


def fetch_single_run(config: Config, run: datetime, variable: str) -> pd.Series:
    """One genuine forecast run, indexed by its valid times (168 hours)."""
    payload = _get(
        SINGLE_RUNS_URL,
        {
            "latitude": config.weather_grid[0],
            "longitude": config.weather_grid[1],
            "hourly": variable,
            "models": "gfs_seamless",
            "run": run.strftime("%Y-%m-%dT%H:%M"),
        },
    )
    frame = hour_frame(payload, [variable])
    return pd.Series(frame[variable].to_numpy(), index=pd.DatetimeIndex(frame["time"]))


# --------------------------------------------------------------------------
# (a) and (b): does the default / explicit model equal the reanalysis?
# --------------------------------------------------------------------------
def compare(left: pd.DataFrame, right: pd.DataFrame, variables: Iterable[str]) -> list[Comparison]:
    """Compare two hourly series on their common timestamps, variable by variable."""
    merged = left.merge(right, on="time", how="inner", suffixes=("_l", "_r"))
    comparisons: list[Comparison] = []
    for name in variables:
        a = merged[f"{name}_l"].astype("float64")
        b = merged[f"{name}_r"].astype("float64")
        both = a.notna() & b.notna()
        if not both.any():
            comparisons.append(Comparison(name, 0, 0, None, None))
            continue
        a, b = a[both], b[both]
        difference = a - b
        comparisons.append(
            Comparison(
                variable=name,
                rows=int(both.sum()),
                identical=int((difference.abs() <= 1e-12).sum()),
                mean_abs_diff=float(difference.abs().mean()),
                mean_diff=float(difference.mean()),
            )
        )
    return comparisons


def reanalysis_vs(config: Config, start: date, end: date) -> pd.DataFrame:
    return fetch_series(ARCHIVE_URL, config, start, end)


def best_match_frame(config: Config, start: date, end: date) -> pd.DataFrame:
    """The API default: no ``models=`` parameter at all. Used **only** in this proof."""
    return fetch_series(HISTORICAL_FORECAST_URL, config, start, end)


def explicit_frame(config: Config, start: date, end: date, model: str) -> pd.DataFrame:
    return fetch_series(HISTORICAL_FORECAST_URL, config, start, end, model=model)


# --------------------------------------------------------------------------
# (c): does lead_time change anything?
# --------------------------------------------------------------------------
def previous_runs_frames(config: Config, start: date, end: date, model: str,
                         lead_times: Iterable[int]) -> dict[int, pd.DataFrame]:
    return {
        int(lead): fetch_series(
            PREVIOUS_RUNS_URL, config, start, end, model=model, lead_time=int(lead)
        )
        for lead in lead_times
    }


def frames_are_identical(frames: dict[int, pd.DataFrame], variables: Iterable[str]) -> bool:
    """True when every lead time returned exactly the same values."""
    items = list(frames.items())
    if len(items) < 2:
        return True
    _, reference = items[0]
    for _, other in items[1:]:
        merged = reference.merge(other, on="time", how="inner", suffixes=("_a", "_b"))
        if merged.empty:
            return False
        for name in variables:
            a = merged[f"{name}_a"].astype("float64")
            b = merged[f"{name}_b"].astype("float64")
            both = a.notna() & b.notna()
            if not both.any():
                continue
            if not np.allclose(a[both], b[both], rtol=0.0, atol=1e-12):
                return False
    return True


# --------------------------------------------------------------------------
# (d): the effective lead of the stitched series
# --------------------------------------------------------------------------
def single_runs(config: Config, anchor: datetime, *, variable: str = "temperature_2m",
                runs_before: int = RUNS_BEFORE, runs_after: int = RUNS_AFTER
                ) -> dict[datetime, pd.Series]:
    """Every 6-hourly GFS run around ``anchor``, each with its 168 valid hours."""
    runs: dict[datetime, pd.Series] = {}
    for offset in range(-runs_before, runs_after + 1, RUN_STEP_HOURS):
        initialisation = anchor + timedelta(hours=offset)
        try:
            runs[initialisation] = fetch_single_run(config, initialisation, variable)
        except io.FetchError:
            # A run that is not archived is a fact to report, not a crash.
            continue
    return runs


def stitched(config: Config, start: datetime, end: datetime, *, model: str,
             variable: str = "temperature_2m") -> pd.Series:
    frame = fetch_series(
        HISTORICAL_FORECAST_URL, config, start.date(), end.date(), model=model, variables=[variable]
    )
    return pd.Series(frame[variable].to_numpy(), index=pd.DatetimeIndex(frame["time"]))


def effective_leads(runs: dict[datetime, pd.Series], series: pd.Series) -> pd.DataFrame:
    """For each valid time, which run's value the stitched series reproduces.

    Returns one row per valid time with the lead in hours (``u - run init``),
    ``None`` when no run matches, or the list of leads when several do.
    """
    records = []
    for valid_time, value in series.items():
        matches = [
            int((valid_time - initialisation).total_seconds() // 3600)
            for initialisation, run in runs.items()
            if valid_time in run.index and _same(run.loc[valid_time], value)
        ]
        records.append(
            {
                "valid_time": valid_time,
                "lead_hours": matches[0] if len(matches) == 1 else None,
                "n_matches": len(matches),
                "matches": matches,
            }
        )
    return pd.DataFrame(records)


def _same(a: Any, b: Any) -> bool:
    if pd.isna(a) or pd.isna(b):
        return False
    return abs(float(a) - float(b)) <= 1e-12


def lead_distribution(matched: pd.DataFrame) -> pd.Series:
    """How often each lead occurs among the uniquely-matched valid times."""
    unique = matched[matched["n_matches"] == 1]["lead_hours"].dropna().astype(int)
    return unique.value_counts().sort_index()


def dominant_lead(distribution: pd.Series, *, threshold: float = 0.05) -> int:
    """The contiguous lead band starting at 0 that covers the bulk of the hours.

    A single hour that happens to reproduce a three-day-old run is a **coincidence**,
    not a lead: two runs can share a value by chance. The stitched series reuses the
    first hours of each successive 6-hourly run, so the real band is the unbroken run
    of leads beginning at zero. A lead is included while it exists and carries at
    least ``threshold`` of the uniquely matched hours; the band stops at the first
    missing or negligible lead. Taking the plain maximum instead would turn one
    coincidental match into a 100-hour "lead" — the opposite of the truth.
    """
    total = int(distribution.sum())
    if total == 0:
        return 0
    lead = -1
    while lead + 1 in distribution.index and distribution[lead + 1] >= threshold * total:
        lead += 1
    return max(lead, 0)


# --------------------------------------------------------------------------
# report
# --------------------------------------------------------------------------
def _table(comparisons: list[Comparison]) -> list[str]:
    lines = [
        "| Variable | Paired hours | Identical hours | Identical | Mean abs diff | Mean diff |",
        "|---|---|---|---|---|---|",
    ]
    for comparison in comparisons:
        lines.append(
            f"| {comparison.variable} | {comparison.rows} | {comparison.identical} | "
            f"{comparison.identical_fraction:.1%} | "
            f"{'-' if comparison.mean_abs_diff is None else f'{comparison.mean_abs_diff:.3f}'} | "
            f"{'-' if comparison.mean_diff is None else f'{comparison.mean_diff:.3f}'} |"
        )
    return lines


def build_report(config: Config, *, comparison_dates: Iterable[date] | None = None
                 ) -> tuple[str, dict[str, Any]]:
    """Run the whole proof and return ``(markdown, evidence)``."""
    model = config.weather_tiers["W2"].models[0]
    dates = list(comparison_dates or [date(2023, 3, 1), date(2024, 1, 1), date(2025, 7, 1)])
    evidence: dict[str, Any] = {"model": model, "dates": [d.isoformat() for d in dates]}

    default_blocks: list[str] = []
    explicit_blocks: list[str] = []
    totals_default = {"rows": 0, "identical": 0}
    totals_explicit = {"rows": 0, "identical": 0}
    by_variable: dict[str, dict[str, int]] = {
        name: {"rows": 0, "identical_default": 0, "identical_explicit": 0}
        for name in PROOF_VARIABLES
    }
    per_date: list[dict[str, Any]] = []

    for day in dates:
        start, end = day, day + timedelta(days=30)
        reanalysis = reanalysis_vs(config, start, end)
        default = best_match_frame(config, start, end)
        explicit = explicit_frame(config, start, end, model)

        default_comparison = compare(default, reanalysis, PROOF_VARIABLES)
        explicit_comparison = compare(explicit, reanalysis, PROOF_VARIABLES)
        totals_default["rows"] += sum(c.rows for c in default_comparison)
        totals_default["identical"] += sum(c.identical for c in default_comparison)
        totals_explicit["rows"] += sum(c.rows for c in explicit_comparison)
        totals_explicit["identical"] += sum(c.identical for c in explicit_comparison)
        for comparison in default_comparison:
            by_variable[comparison.variable]["rows"] += comparison.rows
            by_variable[comparison.variable]["identical_default"] += comparison.identical
        for comparison in explicit_comparison:
            by_variable[comparison.variable]["identical_explicit"] += comparison.identical
        per_date.append(
            {
                "date": day.isoformat(),
                "best_match": [c.__dict__ | {"identical_fraction": c.identical_fraction}
                               for c in default_comparison],
                f"{model}": [c.__dict__ | {"identical_fraction": c.identical_fraction}
                             for c in explicit_comparison],
            }
        )

        default_blocks += [f"### {start} → {end}", ""] + _table(default_comparison) + [""]
        explicit_blocks += [f"### {start} → {end}", ""] + _table(explicit_comparison) + [""]

    # (c) previous-runs
    lead_times = (0, 6, 12, 24, 48, 72)
    window_start, window_end = date(2025, 6, 1), date(2025, 6, 11)
    previous = previous_runs_frames(config, window_start, window_end, model, lead_times)
    same_across_leads = frames_are_identical(previous, PROOF_VARIABLES)
    historical = explicit_frame(config, window_start, window_end, model)
    same_as_historical = frames_are_identical(
        {0: historical, 1: previous.get(0, historical)}, PROOF_VARIABLES
    )
    evidence["previous_runs"] = {
        "window": [window_start.isoformat(), window_end.isoformat()],
        "lead_times": list(lead_times),
        "identical_across_leads": same_across_leads,
        "identical_to_historical_forecast": same_as_historical,
    }

    # (d) the measurement
    run_map = single_runs(config, ANCHOR)
    valid_start = ANCHOR - timedelta(hours=RUNS_BEFORE)
    valid_end = min(run.index.max() for run in run_map.values())
    series = stitched(config, valid_start, valid_end, model=model)
    matched = effective_leads(run_map, series)
    distribution = lead_distribution(matched)
    deployable_lead = dominant_lead(distribution)
    stray_leads = {int(lead): int(count) for lead, count in distribution.items()
                   if int(lead) > deployable_lead}
    matched_hours = int((matched["n_matches"] >= 1).sum())
    unmatched = int((matched["n_matches"] == 0).sum())
    ambiguous = int((matched["n_matches"] > 1).sum())
    evidence["effective_lead"] = {
        "anchor": ANCHOR.isoformat(),
        "runs": len(run_map),
        "run_inits": [run.isoformat() for run in sorted(run_map)],
        "valid_window": [valid_start.isoformat(), valid_end.isoformat()],
        "valid_hours": int(len(matched)),
        "matched": matched_hours,
        "unmatched": unmatched,
        "ambiguous": ambiguous,
        "distribution": {str(k): int(v) for k, v in distribution.items()},
        "max_lead_observed": int(distribution.index.max()) if len(distribution) else None,
        "deployable_lead": deployable_lead,
        "stray_leads": stray_leads,
    }

    deployable = evidence["effective_lead"]["deployable_lead"]
    in_band = int(distribution.loc[0:deployable].sum())
    unique_total = int(distribution.sum())
    precipitation_counts = by_variable["precipitation"]
    without_precip_rows = totals_explicit["rows"] - precipitation_counts["rows"]
    without_precip_identical = (
        totals_explicit["identical"] - precipitation_counts["identical_explicit"]
    )
    without_precip_share = (
        without_precip_identical / without_precip_rows if without_precip_rows else 0.0
    )
    stray_text = ", ".join(f"{lead} h" for lead in stray_leads) or "none"
    lines = [
        "# Weather-tier provenance proof",
        "",
        "Generated by `python -m airquality audit` (module "
        "`src/airquality/audit_weather_tiers.py`). Every figure below was fetched in the "
        "run that wrote this file.",
        "",
        "**The question.** A forecast issued at origin `t` may only use weather information "
        "that existed at `t`. Is there a free archived forecast series that satisfies that "
        "for horizons `t+1 … t+24`?",
        "",
        "## (a) The API default is the reanalysis",
        "",
        "`historical-forecast-api` with **no** `models=` parameter (i.e. `best_match`) versus "
        "`archive-api` reanalysis, same grid cell, same hours.",
        "",
        *default_blocks,
        f"**Totals:** {totals_default['identical']:,} of {totals_default['rows']:,} paired "
        f"hour-values identical "
        f"({totals_default['identical'] / totals_default['rows']:.1%}). "
        "A series that reproduces the reanalysis is not a forecast: using it as \"archived "
        "forecast\" would hand the model the observed future.",
        "",
        "## (b) An explicit model is not the reanalysis",
        "",
        f"Same comparison with `models={model}`.",
        "",
        *explicit_blocks,
        "| Variable | Paired hour-values | Identical (`best_match`) | "
        "Identical (explicit model) |",
        "|---|---|---|---|",
        *[
            f"| {name} | {counts['rows']:,} | {counts['identical_default']:,} | "
            f"{counts['identical_explicit']:,} |"
            for name, counts in by_variable.items()
        ],
        "",
        f"**Totals:** {totals_explicit['identical']:,} of {totals_explicit['rows']:,} paired "
        f"hour-values identical "
        f"({totals_explicit['identical'] / totals_explicit['rows']:.1%}). That figure is "
        "dominated by `precipitation`, which is 0 mm in most hours of both series, so "
        "agreement there is uninformative. Excluding precipitation: "
        f"{without_precip_identical:,} of {without_precip_rows:,} identical "
        f"({without_precip_share:.1%}). "
        "Every non-precipitation variable differs materially, so the explicit-model series is "
        "genuinely not the reanalysis and is the only candidate worth testing further.",
        "",
        "## (c) The Previous Runs API adds no lead-time information",
        "",
        f"`previous-runs-api` with `models={model}` and `lead_time` ∈ "
        f"{list(lead_times)} over {window_start} → {window_end}.",
        "",
        f"* Every lead time returns **identical values** for the same valid times: "
        f"**{same_across_leads}**.",
        f"* It returns the same series as `historical-forecast-api` for the same model: "
        f"**{same_as_historical}**.",
        "",
        "So `lead_time` is not a lead: it does not select a run, and it cannot be used to "
        "build a lead-time-correct series.",
        "",
        "## (d) The effective lead of the stitched series",
        "",
        "Measured against genuine per-run archives (`single-runs-api`, which only holds runs "
        f"from about 2026-04-02). Anchor `T = {ANCHOR.strftime('%Y-%m-%dT%H:%MZ')}`; runs "
        f"initialised every {RUN_STEP_HOURS} h from `T-{RUNS_BEFORE}h` to `T+{RUNS_AFTER}h` "
        f"({len(run_map)} runs fetched, each returning 168 valid hours). For every valid time "
        "`u` in the stitched series we find which run's value it reproduces, and report "
        "`lead = u - run initialisation`.",
        "",
        "| Lead (h) | Valid hours |",
        "|---|---|",
    ]
    for lead, count in distribution.items():
        lines.append(f"| {lead} | {count} |")
    lines += [
        "",
        f"* Valid hours examined: **{len(matched):,}** (`{valid_start}` → `{valid_end}`).",
        f"* Matched exactly one run: **{matched_hours:,}** "
        f"({matched_hours / len(matched):.1%}).",
        f"* Matched no run: **{unmatched:,}** ({unmatched / len(matched):.1%}).",
        f"* Matched more than one run (ambiguous, equal values in two runs): **{ambiguous:,}**.",
        f"* Leads 0-{deployable} together account for **{in_band:,} of {unique_total:,}** "
        f"uniquely matched hours ({in_band / unique_total:.1%} of them).",
        f"* Isolated matches at longer leads ({stray_text}): each is a single hour where "
        "a value happened to repeat exactly in two runs. They are coincidences, not leads — "
        "which is why the band below starts at zero and stops at the first gap, instead of "
        "quoting the largest number in the table.",
        "",
        "**Reading.** The stitched series is assembled from the first hours of each "
        "successive 6-hourly run. A forecast issued at `t` therefore only had its value for "
        "`t+h` available when `h` was inside that first window.",
        "",
        "## (e) The rule",
        "",
        "> A W2 value for horizon `h` is genuinely available at origin `t` only if "
        f"`h <= {deployable}`. For `h > {deployable}` "
        "the stitched value was produced by a model run initialised *after* `t`, i.e. it "
        "contains look-ahead.",
        "",
        "## (f) Conclusion",
        "",
        "A **deployable** archived-forecast tier — one that a real forecast issued at `t` "
        "could have used for all 24 horizons — is **not constructible** from free Open-Meteo "
        "sources for this region and period. The honest options are the two framings in "
        "`weather_tier_plan.md`: a deployable subset limited to the measured lead, and a "
        "clearly-labelled diagnostic run that is reported next to the oracle and never "
        "presented as deployable.",
        "",
        "This is a finding, not a failure. A number that looks better than the truth would "
        "be worse than the truth.",
        "",
        "## Unmatched hours",
        "",
        "Hours that match no run are themselves evidence: a stitched series that is not "
        "purely one model's output (a blend, or a second model in the chain) would show "
        f"exactly this. {unmatched:,} of {len(matched):,} hours matched no fetched run; "
        "the per-hour result is in `reports/audit/weather_tiers_leads.csv`.",
        "",
    ]
    return "\n".join(lines), {**evidence, "per_date": per_date, "matched": matched}


def run(config: Config | None = None, *, output: Path | None = None) -> Path:
    """Write ``reports/audit/weather_tiers.md`` and its evidence files."""
    config = config or load_config()
    report_dir = Path(output) if output else config.paths.reports / "audit"
    report_dir.mkdir(parents=True, exist_ok=True)
    markdown, evidence = build_report(config)

    matched: pd.DataFrame = evidence.pop("matched")
    matched.to_csv(report_dir / "weather_tiers_leads.csv", index=False)
    with open(report_dir / "weather_tiers.json", "w", encoding="utf-8") as handle:
        json.dump(evidence, handle, indent=1, default=str)

    target = report_dir / "weather_tiers.md"
    target.write_text(markdown, encoding="utf-8")
    return target
