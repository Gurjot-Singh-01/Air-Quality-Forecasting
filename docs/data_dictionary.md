# Data dictionary

The columns are defined by the cleaning step (`src/airquality/clean.py`), so this
document describes the real files rather than an intention. Two tables come out of
cleaning: air quality in `data/interim/air/<station_id>/<parameter>/<year>.parquet`
and weather in `data/interim/weather/<series>/<year>.parquet`. Both are git-ignored
and rebuilt with `python -m airquality clean`.

Conventions, fixed once:

- **Storage is UTC.** Local time exists only for display. The air source publishes a
  naive IST wall clock; the cleaned layer converts it once, in `io.to_utc`, and
  asserts the result is tz-aware UTC.
- **The air grid sits on :30 UTC.** IST is UTC+5:30, so 2015-03-23 17:00 IST is
  2015-03-23 11:30 UTC. The weather grid sits on :00 UTC. Neither grid is resampled
  to the other; `clean.map_air_to_weather_hour` is the one documented alignment.
- **Missing hours are explicit rows**, not absent rows. Nothing is imputed,
  interpolated or forward-filled, and `is_imputed` says so on every row.
- **A flag is a claim, not a correction.** A flagged value keeps the value the
  instrument reported. No column may be derived from data after a forecast origin.

## Air quality table

One row per (station, parameter, hour) over a complete local calendar year.
Partitioned by station, parameter and year.

| Column | dtype | Unit | Meaning |
|---|---|---|---|
| `station_id` | `str` | — | XKDR station id (`site_113` is the primary station, Delhi Shadipur). |
| `parameter` | `str` | — | `PM2.5` is the target; `PM10` is collected for the primary station only. |
| `unit` | `str` | — | As published by the source: `µg/m³`. |
| `timestamp_utc` | `datetime64[us, UTC]` | — | Start of the hour, aware UTC, sorted ascending, unique. Never naive. |
| `value` | `float32` | µg/m³ | Concentration as published. NaN where the hour was not observed, or where a negative reading was emptied and counted. |
| `is_missing` | `bool` | — | True when the hour is on the grid but nothing was reported. The value is NaN. |
| `is_sentinel` | `bool` | — | Instrument ceiling: `value >= qc.sentinel_min` (999.0 µg/m³). 999.99 is a CPCB saturation code, not a measurement. **The value is kept unchanged.** |
| `is_stuck` | `bool` | — | Inside a run of at least `qc.stuck_run_min_hours` (6) identical consecutive values. A missing hour breaks a run. **The value is kept unchanged.** |
| `is_out_of_range` | `bool` | — | Negative (the cell is emptied to NaN and counted) or above `qc.plausible_max` (2000 µg/m³, kept and flagged). |
| `is_imputed` | `bool` | — | Always False. It exists so "no imputation" is checkable rather than promised. |

Notes on the flags:

- A sentinel is **censored**, not extreme. Delhi's real p95 is about 320 µg/m³, so a
  blanket "above 500 is impossible" rule would delete genuine pollution episodes.
- Negative concentrations were audited at **zero** in the whole record. The rule is
  implemented anyway and counted in the validation report, so a reader can see the
  rule ran rather than being skipped.
- `is_stuck` and `is_sentinel` are inputs to the P4 decision about which rows a model
  may learn from. They are never used to delete rows here.

## Weather table

One row per (series, hour) over a complete UTC calendar year. Partitioned by series
and year. Series: `reanalysis` (W1), `forecast_model` (`gfs_seamless`, W2), and
`forecast_model_jma` (`jma_seamless`, the W2 series that reaches 2016).

| Column | dtype | Unit | Meaning |
|---|---|---|---|
| `series` | `str` | — | `reanalysis`, `forecast_model`, or `forecast_model_jma`. |
| `timestamp_utc` | `datetime64[us, UTC]` | — | Start of the hour, aware UTC, unique. |
| `is_missing` | `bool` | — | True when the hour is on the grid but no value was fetched. |
| `temperature_2m` | `float32` | °C | Air temperature at 2 m. |
| `relative_humidity_2m` | `float32` | % | Relative humidity at 2 m. |
| `wind_speed_10m` | `float32` | km/h | Wind speed at 10 m. |
| `wind_direction_10m` | `float32` | degrees | Wind direction at 10 m, meteorological convention. |
| `precipitation` | `float32` | mm | Total precipitation in the hour. |
| `pressure_msl` | `float32` | hPa | Mean sea-level pressure. |

Weather carries no instrument flags: these columns are model or reanalysis output,
not a sensor that can saturate or stick. The QC flags above apply to the air table
only.

## Joining the two tables

The grids do not share instants, and a naive join is the project's most expensive
silent bug:

| Join | Result |
|---|---|
| Raw IST label matched to the UTC weather clock | finds a partner for almost every hour, and every partner is 5.5 h wrong |
| Correct UTC conversion, matched on the exact instant | **zero matches**, because air is on :30 and weather on :00 |
| `clean.map_air_to_weather_hour` (the UTC hour containing the air hour's midpoint) | correct; 100.00 % of observed training hours find a weather hour |

So every weather join goes through that function. `sql/05_weather_join_coverage.sql`
reproduces the three counts from the raw layer, and
`reports/validation/validation_report.md` publishes them.

## Related columns the model layer will add (P4, not yet built)

Features, splits and targets do not exist yet. When they do, this document gains
their columns; nothing here is derived from data after the forecast origin, and the
frozen test window is defined by `guard.test_window_bounds`, not re-derived per
module.
