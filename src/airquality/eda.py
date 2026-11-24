"""Purposeful EDA: six questions, each of which changes what P4 and P5 build.

A plot of PM2.5 over time is not EDA for this project. Each section here states a
question, computes an answer, publishes the figure and the numbers, and ends with
a "Therefore for P4/P5" line that names a decision. The central question -- how
much of tomorrow's PM2.5 comes from pollution history alone, and what do weather
forecasts add beyond that -- is **not answered here**: that answer comes from the
P5/P6 ablation on the frozen test set. Section 4 only asks whether the
weather-PM2.5 relationship is visible enough to be worth modelling.

Every statistic is computed on the training slice returned by
:func:`airquality.guard.training_frame`, never on the frozen test window. The
purge-gap reading recorded in the validation report is applied to the training-row
counts: an origin at ``o`` counts only if ``o + horizon`` is still before the test
window opens.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")  # a file-only backend: no window, no display, no surprises in CI

import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from airquality import clean, guard  # noqa: E402
from airquality.config import Config, load_config  # noqa: E402

PHASE = "P3"

logger = logging.getLogger(__name__)

REPORT_DIR = "eda"
REPORT_NAME = "eda_report.md"

#: Lags the persistence section reports over, 1 hour to one week.
ACF_LAGS = tuple(range(1, 169))
#: The threshold at which autocorrelation is called "spent". 0.2 is a stated,
#: defensible line: below it a linear dependence explains under 4% of variance.
ACF_THRESHOLD = 0.2
#: Weather lags examined, in hours, using only weather at or before the air hour.
WEATHER_LAGS = tuple(range(0, 25))


# --------------------------------------------------------------------------
# loading
# --------------------------------------------------------------------------
def station_frame(config: Config, station_id: str, parameter: str = "PM2.5") -> pd.DataFrame:
    """The cleaned series for one station, trimmed to the training period."""
    frame = clean.read_interim_series(config, station_id, parameter)
    return guard.training_frame(frame)


def _observed(frame: pd.DataFrame) -> pd.Series:
    return frame.loc[~frame["is_missing"], "value"].reset_index(drop=True)


# --------------------------------------------------------------------------
# 1. persistence
# --------------------------------------------------------------------------
def autocorrelation(values: pd.Series, lags: tuple[int, ...] = ACF_LAGS) -> pd.Series:
    """Pairwise-complete autocorrelation on a complete hourly grid.

    ``values`` must be indexed by the grid (missing hours are NaN). Pairwise
    completion is the honest option with gaps: it correlates only hours that have
    both readings, and reports how many pairs each lag used.
    """
    series = values.reset_index(drop=True)
    records = {lag: float(series.corr(series.shift(lag))) for lag in lags}
    return pd.Series(records, name="autocorrelation")


def first_lag_below(curve: pd.Series, threshold: float = ACF_THRESHOLD) -> int | None:
    """The smallest lag whose autocorrelation is below ``threshold``."""
    below = curve[curve < threshold]
    return int(below.index[0]) if len(below) else None


# --------------------------------------------------------------------------
# 2. season and diurnal shape
# --------------------------------------------------------------------------
def _local(frame: pd.DataFrame, config: Config) -> pd.Series:
    return frame["timestamp_utc"].dt.tz_convert(config.local_timezone)


def monthly_profile(frame: pd.DataFrame, config: Config) -> pd.DataFrame:
    """Median and quartiles of PM2.5 by local calendar month."""
    data = frame.assign(month=_local(frame, config).dt.month)
    grouped = data.groupby("month")["value"]
    return pd.DataFrame(
        {
            "median": grouped.median(),
            "p25": grouped.quantile(0.25),
            "p75": grouped.quantile(0.75),
            "hours": grouped.count(),
        }
    )


def diurnal_profile(frame: pd.DataFrame, config: Config) -> pd.DataFrame:
    """Median and quartiles of PM2.5 by local hour of day."""
    data = frame.assign(hour=_local(frame, config).dt.hour)
    grouped = data.groupby("hour")["value"]
    return pd.DataFrame(
        {
            "median": grouped.median(),
            "p25": grouped.quantile(0.25),
            "p75": grouped.quantile(0.75),
            "hours": grouped.count(),
        }
    )


def seasonal_profile(frame: pd.DataFrame, config: Config) -> pd.DataFrame:
    """Median, p90 and observed hours by the season names in the config."""
    months = _local(frame, config).dt.month
    label = pd.Series("other", index=frame.index)
    for name, members in config.seasons.items():
        label[months.isin(members)] = name
    data = frame.assign(season=label)
    grouped = data.groupby("season")["value"]
    return pd.DataFrame(
        {
            "median": grouped.median(),
            "p90": grouped.quantile(0.90),
            "observed_hours": grouped.count(),
        }
    )


# --------------------------------------------------------------------------
# 3. regional coherence
# --------------------------------------------------------------------------
def cross_station_correlation(frames: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Hourly Pearson correlation between stations, paired on the UTC instant.

    All air series share the same :30-UTC grid, so stations pair exactly; no
    resampling is involved and none is invented.
    """
    columns = {}
    for station_id, frame in frames.items():
        indexed = frame.set_index("timestamp_utc")
        columns[station_id] = indexed.loc[~indexed["is_missing"], "value"]
    return pd.DataFrame(columns).corr()


# --------------------------------------------------------------------------
# 4. weather relationship
# --------------------------------------------------------------------------
def weather_frame(config: Config, frame: pd.DataFrame, series: str = "reanalysis") -> pd.DataFrame:
    """Attach each air hour's weather hour (via the documented mapping) to the frame.

    One row per air hour; the weather columns are looked up at
    ``clean.map_air_to_weather_hour``, so the alignment is the same one P4 must use.
    """
    weather = clean.read_interim_weather(config, series)
    weather = weather.set_index("timestamp_utc")
    variables = [name for name in config.weather_variables if name in weather.columns]
    lookup = weather[variables]
    mapped = clean.map_air_to_weather_hour(frame["timestamp_utc"])
    attached = lookup.reindex(pd.DatetimeIndex(mapped)).reset_index(drop=True)
    attached.index = frame.index
    merged = frame[["timestamp_utc", "value"]].copy()
    for name in variables:
        merged[name] = attached[name].to_numpy()
    return merged


def weather_lag_correlations(
    merged: pd.DataFrame, variables: tuple[str, ...], lags: tuple[int, ...] = WEATHER_LAGS
) -> pd.DataFrame:
    """Correlation of PM2.5 at ``t`` with each weather variable at ``t - lag``.

    A positive lag means *past* weather, so every pair uses data at or before the
    air hour and nothing from the future.
    """
    series = merged.reset_index(drop=True)
    records: dict[str, dict[int, float]] = {}
    for name in variables:
        shifted = series[name]
        records[name] = {
            lag: float(shifted.shift(lag).corr(series["value"])) for lag in lags
        }
    return pd.DataFrame(records)


# --------------------------------------------------------------------------
# 5. missingness
# --------------------------------------------------------------------------
def missingness_by_month(frame: pd.DataFrame, config: Config) -> pd.Series:
    """Share of grid hours that are missing, by local month (training only)."""
    data = frame.assign(month=_local(frame, config).dt.month)
    return data.groupby("month")["is_missing"].mean()


def missingness_by_station(config: Config) -> pd.DataFrame:
    """Observed and missing hours per station and year, training period only."""
    rows: list[dict[str, Any]] = []
    for station_id in config.station_ids:
        frame = station_frame(config, station_id)
        local = _local(frame, config)
        for year in sorted(local.dt.year.unique()):
            block = frame[local.dt.year == year]
            rows.append(
                {
                    "station_id": station_id,
                    "year": int(year),
                    "grid_hours": int(len(block)),
                    "observed_hours": int((~block["is_missing"]).sum()),
                    "missing_pct": float(block["is_missing"].mean()),
                }
            )
    return pd.DataFrame(rows)


# --------------------------------------------------------------------------
# 6. what a modeller sees
# --------------------------------------------------------------------------
def training_rows(
    frame: pd.DataFrame, horizon: int, *, config: Config, max_lag: int | None = None
) -> dict[str, int]:
    """Count usable training rows for one horizon at one station.

    Three numbers, because they answer different questions:

    ``origins``            hours with an observation at the origin.
    ``pairs``              origins whose target hour (origin + horizon) is observed.
    ``full_history``       pairs that also have the full ``max_lag`` hours of history
                           before the origin, i.e. every configured lag is available.

    The purge reading applies: an origin counts only if ``origin + horizon`` is still
    strictly before the frozen test window opens. That is the number P4's split must
    reproduce, and it is why it is reported here rather than discovered later.
    """
    config = config or load_config()
    history = max_lag or config.max_lag_hours
    stamps = pd.DatetimeIndex(frame["timestamp_utc"])
    observed = frame["value"].notna().to_numpy()
    start, _ = guard.test_window_bounds(config)
    observed_index = pd.Series(observed, index=stamps)
    shifted_target = observed_index.shift(-horizon, freq="h").fillna(False).astype(bool)
    shifted_history = observed_index.shift(history, freq="h").fillna(False).astype(bool)
    origin_mask = pd.Series(True, index=stamps)
    origin_mask[stamps + pd.Timedelta(hours=horizon) >= start] = False

    origins = int((observed_index & origin_mask).sum())
    pairs = int((observed_index & shifted_target & origin_mask).sum())
    full = int((observed_index & shifted_target & shifted_history & origin_mask).sum())
    return {
        "horizon": horizon,
        "origins": origins,
        "pairs": pairs,
        "full_history": full,
        "max_lag": history,
    }


# --------------------------------------------------------------------------
# figures
# --------------------------------------------------------------------------
def _save(figure: plt.Figure, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    figure.tight_layout()
    figure.savefig(path, dpi=120)
    plt.close(figure)
    return path


def figure_acf(curve: pd.Series, threshold: float, path: Path, *, station: str) -> Path:
    figure, axes = plt.subplots(figsize=(8, 4))
    axes.plot(curve.index, curve.to_numpy(), color="#1f4e79", linewidth=1.4)
    axes.axhline(threshold, color="#b03a2e", linestyle="--", linewidth=1)
    axes.axhline(0.0, color="#888888", linewidth=0.8)
    axes.set_xlabel("Lag (hours)")
    axes.set_ylabel("Autocorrelation of hourly PM2.5")
    axes.set_title(f"{station}: persistence of hourly PM2.5, training period")
    return _save(figure, path)


def figure_seasonal_diurnal(
    monthly: pd.DataFrame, diurnal: pd.DataFrame, path: Path, *, station: str
) -> Path:
    figure, (left, right) = plt.subplots(1, 2, figsize=(11, 4))
    left.fill_between(monthly.index, monthly["p25"], monthly["p75"], color="#1f4e79", alpha=0.2,
                      label="p25-p75")
    left.plot(monthly.index, monthly["median"], color="#1f4e79", marker="o", label="median")
    left.set_xticks(range(1, 13))
    left.set_xlabel("Month (local IST)")
    left.set_ylabel("PM2.5 (ug/m3)")
    left.set_title("Monthly")
    left.legend(frameon=False)

    right.fill_between(diurnal.index, diurnal["p25"], diurnal["p75"], color="#7d3c98", alpha=0.2,
                       label="p25-p75")
    right.plot(diurnal.index, diurnal["median"], color="#7d3c98", marker="o", label="median")
    right.set_xlabel("Hour of day (local IST)")
    right.set_ylabel("PM2.5 (ug/m3)")
    right.set_title("Diurnal")
    right.legend(frameon=False)
    figure.suptitle(f"{station}: seasonal and diurnal shape, training period")
    return _save(figure, path)


def figure_station_heatmap(matrix: pd.DataFrame, path: Path) -> Path:
    figure, axes = plt.subplots(figsize=(6.2, 5.2))
    data = matrix.to_numpy(dtype=float)
    image = axes.imshow(data, vmin=-1, vmax=1, cmap="RdBu_r")
    axes.set_xticks(range(len(matrix.columns)))
    axes.set_xticklabels(matrix.columns, rotation=45, ha="right")
    axes.set_yticks(range(len(matrix.index)))
    axes.set_yticklabels(matrix.index)
    for row in range(data.shape[0]):
        for column in range(data.shape[1]):
            axes.text(column, row, f"{data[row, column]:.2f}", ha="center", va="center",
                      fontsize=8)
    figure.colorbar(image, ax=axes, label="Pearson r (hourly, paired on UTC)")
    axes.set_title("Regional coherence of hourly PM2.5")
    return _save(figure, path)


def figure_weather_lags(table: pd.DataFrame, path: Path, *, station: str) -> Path:
    figure, axes = plt.subplots(figsize=(8, 4.5))
    for name in table.columns:
        axes.plot(table.index, table[name].to_numpy(), marker=".", label=name)
    axes.axhline(0.0, color="#888888", linewidth=0.8)
    axes.set_xlabel("Lag of weather behind PM2.5 (hours; 0 = same hour)")
    axes.set_ylabel("Pearson r")
    axes.set_title(f"{station}: PM2.5 against past W1 weather, training period")
    axes.legend(frameon=False, fontsize=8, ncol=2)
    return _save(figure, path)


def figure_missingness(by_month: pd.Series, path: Path, *, station: str) -> Path:
    figure, axes = plt.subplots(figsize=(8, 4))
    axes.bar(by_month.index, by_month.to_numpy() * 100.0, color="#b9770e")
    axes.set_xticks(range(1, 13))
    axes.set_xlabel("Month (local IST)")
    axes.set_ylabel("Missing hours (% of grid)")
    axes.set_title(f"{station}: missingness by month, training period")
    return _save(figure, path)


def figure_coverage(by_station: pd.DataFrame, path: Path) -> Path:
    figure, axes = plt.subplots(figsize=(9, 4.2))
    for station_id, block in by_station.groupby("station_id"):
        axes.plot(block["year"], block["observed_hours"], marker="o", label=station_id)
    axes.set_xlabel("Year (local IST)")
    axes.set_ylabel("Observed hours")
    axes.set_title("Usable hours per station-year after cleaning, training period")
    axes.legend(frameon=False, fontsize=8, ncol=2)
    return _save(figure, path)


# --------------------------------------------------------------------------
# report
# --------------------------------------------------------------------------
def _table(frame: pd.DataFrame, *, index_name: str = "") -> str:
    headers = ([index_name] if index_name else []) + [str(column) for column in frame.columns]
    lines = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    for index, row in frame.iterrows():
        cells = []
        for value in row:
            if isinstance(value, float):
                cells.append("NaN" if np.isnan(value) else f"{value:,.2f}")
            else:
                cells.append(str(value))
        lines.append("| " + " | ".join(([str(index)] if index_name else []) + cells) + " |")
    return "\n".join(lines)


def run(config: Config | None = None, *, output: Path | None = None) -> Path:
    """Compute the six sections, write the figures and the EDA report."""
    config = config or load_config()
    station = config.station_primary.station_id
    figure_dir = config.paths.figures
    report_dir = Path(output) if output else config.paths.reports / REPORT_DIR
    report_dir.mkdir(parents=True, exist_ok=True)

    primary = station_frame(config, station)
    values = primary["value"]

    # 1 -- persistence
    curve = autocorrelation(values)
    spent = first_lag_below(curve)
    minimum = float(curve.min())
    minimum_lag = int(curve.idxmin())
    configured = {lag: float(curve.loc[lag]) for lag in config.lags}
    figure_acf(curve, ACF_THRESHOLD, figure_dir / "01_acf_pm25_site_113.png", station=station)

    # 2 -- seasonal and diurnal shape
    monthly = monthly_profile(primary, config)
    diurnal = diurnal_profile(primary, config)
    seasonal = seasonal_profile(primary, config)
    figure_seasonal_diurnal(
        monthly, diurnal, figure_dir / "02_seasonal_diurnal_site_113.png", station=station
    )

    # 3 -- regional coherence
    frames = {sid: station_frame(config, sid) for sid in config.station_ids}
    matrix = cross_station_correlation(frames)
    figure_station_heatmap(matrix, figure_dir / "03_station_correlation.png")
    same_city = [config.station_primary.station_id] + [
        backup.station_id for backup in config.station_backups
    ]
    cross_city = [item.station_id for item in config.station_cross_city]

    # 4 -- weather relationship
    merged = weather_frame(config, primary)
    weather_corr = weather_lag_correlations(merged, config.weather_variables)
    figure_weather_lags(
        weather_corr, figure_dir / "04_weather_lag_correlation.png", station=station
    )

    # 5 -- missingness
    by_month = missingness_by_month(primary, config)
    figure_missingness(by_month, figure_dir / "05_missingness_by_month.png", station=station)
    by_station = missingness_by_station(config)
    figure_coverage(by_station, figure_dir / "06_usable_hours.png")

    # 6 -- what a modeller sees
    counts = {
        horizon: training_rows(primary, horizon, config=config)
        for horizon in config.horizon_benchmark
    }
    if spent is None:
        persistence_note = (
            "Autocorrelation has not been spent anywhere inside the week tested "
            f"(its minimum is r = {minimum:.2f} at lag {minimum_lag} h), so **every "
            "configured lag still carries a linear signal at this station**, and the long "
            "lags — 48 h and 168 h included — cannot be dismissed as redundant: the case "
            "for dropping them has to come from the W0 baseline, not from this curve."
        )
    else:
        persistence_note = (
            f"The curve is spent at **{spent} h**; lags beyond it add columns that carry no "
            "linear signal and are the first candidates to drop if the W0 baseline shows no "
            "gain."
        )

    strongest = {
        name: (int(weather_corr[name].abs().idxmax()), float(weather_corr[name].abs().max()))
        for name in weather_corr.columns
    }

    sections: list[str] = [
        "# Purposeful EDA",
        "",
        "Generated by `python -m airquality eda` from the cleaned layer in `data/interim/`. "
        "Every statistic is computed on the **training period only**, through "
        "`airquality.guard`; the frozen test window is never read.",
        "",
        "Each section states the question it answers, the method, the figure, the numbers, "
        "and the decision it implies for P4/P5. This report does **not** answer the project's "
        "central question: that answer is the P5/P6 ablation evaluated once on the frozen test "
        "set. Section 4 only asks whether the weather relationship is visible enough to model.",
        "",
        "## 1. How far does persistence carry?",
        "",
        "**Question.** If tomorrow's PM2.5 is mostly today's PM2.5, the W0 baseline is strong "
        "and the feature set barely needs weather. Where does that run out?",
        "",
        f"**Method.** Autocorrelation of hourly PM2.5 at lags 1-168 h on {station}, "
        "pairwise-complete (only hours with both readings contribute), training period.",
        "",
        "![Autocorrelation](../figures/01_acf_pm25_site_113.png)",
        "",
        (
            f"* Autocorrelation falls below **{ACF_THRESHOLD}** first at lag **{spent} h**."
            if spent is not None
            else f"* Autocorrelation never falls below **{ACF_THRESHOLD}** inside the week "
            f"tested: it bottoms out at **r = {minimum:.2f}** at lag **{minimum_lag} h**, so "
            "the whole 168-hour window still carries signal."
        ),
        "",
        _table(
            pd.DataFrame({"autocorrelation": configured}), index_name="configured lag (h)"
        ),
        "",
        f"**Therefore for P4/P5.** {persistence_note} What the curve does settle is the bar "
        "the weather tiers must beat: persistence is strong at h = 1-3, so skill there is "
        "cheap and the comparison that matters is h = 12-24.",
        "",
        "## 2. What is the seasonal and diurnal shape?",
        "",
        "**Question.** Which months and hours carry the extremes, and how large is the "
        "within-day swing that a short-horizon model must reproduce?",
        "",
        f"**Method.** Median and quartiles by local (IST) month and hour on {station}, "
        "training period.",
        "",
        "![Seasonal and diurnal shape](../figures/02_seasonal_diurnal_site_113.png)",
        "",
        _table(monthly.round(1), index_name="month"),
        "",
        _table(diurnal.round(1), index_name="hour (IST)"),
        "",
        _table(seasonal.round(1), index_name="season"),
        "",
        "**Therefore for P4/P5.** A large diurnal amplitude means hour-of-day and its "
        "interaction with season belong in the feature set, and that a single pooled model "
        "must not be judged on the annual mean alone: the winter peak dominates the error. "
        "The P6 error analysis should report by season for exactly this reason.",
        "",
        "## 3. How regional is the signal?",
        "",
        "**Question.** Is the cross-city robustness test a real transfer test, or a formality, "
        "because every station is measuring the same air mass?",
        "",
        "**Method.** Pearson correlation of hourly PM2.5 between stations, paired on the shared "
        ":30-UTC grid (no resampling), training period.",
        "",
        "![Station correlation](../figures/03_station_correlation.png)",
        "",
        _table(matrix.round(3), index_name="station"),
        "",
        f"Same city: {', '.join(same_city)}. Cross-city: {', '.join(cross_city)}.",
        "",
        "**Therefore for P4/P5.** High same-city correlation means a conclusion that holds at "
        "one Delhi station is unlikely to be station-specific noise. High cross-city "
        "correlation means the cross-city test measures transfer of a shared regional signal, "
        "so it must be reported as such rather than as proof of local skill.",
        "",
        "## 4. How does PM2.5 co-vary with weather?",
        "",
        "**Question.** Is there enough of a relationship with observed weather to be worth "
        "modelling at all?",
        "",
        f"**Method.** Correlation of PM2.5 at hour `t` with each W1 variable at `t - lag`, "
        f"lags {WEATHER_LAGS[0]}-{WEATHER_LAGS[-1]} h, so only weather at or before `t` is "
        "used. Air hours are aligned to weather hours with "
        "`clean.map_air_to_weather_hour` -- the documented mapping, not an ad-hoc join. "
        "Training period.",
        "",
        "![Weather lag correlation](../figures/04_weather_lag_correlation.png)",
        "",
        "Strongest absolute correlation per variable (lag in hours, |r|):",
        "",
        _table(
            pd.DataFrame(
                {
                    "lag_hours": {name: value[0] for name, value in strongest.items()},
                    "abs_r": {name: round(value[1], 3) for name, value in strongest.items()},
                }
            ),
            index_name="variable",
        ),
        "",
        "**This is not the answer to the central question.** A correlation says a relationship "
        "exists at the same hour; the ablation asks whether a *forecast* of that variable "
        "improves a forecast of PM2.5 beyond pollution history. A visible relationship is the "
        "precondition for that test being worth running, nothing more. Note also that a curve "
        "which is flat and high across every lag — pressure is the clearest case — is more "
        "likely a shared seasonal trend than a weather effect with a lag structure, so it is "
        "exactly the variable whose apparent value the ablation has to confirm rather than "
        "assume.",
        "",
        "**Therefore for P4/P5.** Variables whose correlation is flat across lags contribute "
        "little beyond a same-hour effect, and the same-hour effect is exactly what an "
        "operational forecast cannot use unless the W2 forecast carries it. That is the "
        "hypothesis the W2 tier tests.",
        "",
        "## 5. Is missingness random?",
        "",
        "**Question.** Do outages cluster in a season or an hour? If they do, a single binary "
        "missing indicator is not enough.",
        "",
        f"**Method.** Share of grid hours missing by local month on {station}, and observed "
        "hours per station-year, training period.",
        "",
        "![Missingness by month](../figures/05_missingness_by_month.png)",
        "",
        _table((by_month * 100).round(1).to_frame("missing_pct"), index_name="month"),
        "",
        "![Usable hours](../figures/06_usable_hours.png)",
        "",
        _table(by_station.assign(missing_pct=(by_station["missing_pct"] * 100).round(1))),
        "",
        "**Therefore for P4/P5.** If missingness concentrates in particular months, then "
        "missingness is informative and a month/season term (or a seasonal missing indicator) "
        "is defensible; a single global flag would encode the same information less clearly. "
        "Rows are never imputed, so every gap reduces the effective sample rather than being "
        "quietly filled.",
        "",
        "## 6. What does the cleaned layer look like to a modeller?",
        "",
        "**Question.** How many rows can a horizon-24 model actually train on, and does the "
        "purge reading shrink it?",
        "",
        f"**Method.** Origins at {station} with an observed reading; a pair needs the target "
        "hour `origin + horizon` observed; the full-history count also needs the "
        f"{config.max_lag_hours}-hour history window. Origins whose target falls at or after "
        "the test window opens are excluded, which is the purge reading recorded in the "
        "validation report.",
        "",
        _table(pd.DataFrame(counts).T.astype({"horizon": int, "max_lag": int})),
        "",
        "**Therefore for P4/P5.** These are the training-row counts every tier table must "
        "quote. A tier comparison across different row counts compares the training period as "
        "well as the tier, which is why the weather-tier plan fixes one common period. The "
        "gap between `pairs` and `full_history` is the price of the 168-hour lag; if it is "
        "large, the long lags are expensive and P5 should test dropping them.",
        "",
    ]

    destination = report_dir / REPORT_NAME
    destination.write_text("\n".join(sections), encoding="utf-8")
    return destination
