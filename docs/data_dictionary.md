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

## Feature table

The feature builder (`features.build_features`) is in-memory: one row per origin for one
(tier, horizon) pair, built by the model stages (`evaluate`, `train`, `final`) and summarised
by `python -m airquality build-features`. It is not persisted as a Parquet file. The first
three columns are always:

| Column | dtype | Meaning |
|---|---|---|
| `timestamp_utc` | `datetime64[us, UTC]` | Origin hour (`:30` UTC). Every feature uses only data at or before it. |
| `target_utc` | `datetime64[us, UTC]` | `origin + horizon`, the hour being predicted. |
| `y` | `float` | Observed PM2.5 at `target_utc`, in µg/m³; NaN when missing, censored or stuck. |

Feature columns follow in the plan's order (`features.feature_plan`):

- **W0 (pollution history, calendar, missingness):** lags `lag_1`, `lag_2`, `lag_3`, `lag_6`,
  `lag_12`, `lag_24`, `lag_48`, `lag_168`; trailing windows `roll_mean_*`, `roll_std_*` and
  `obs_share_*` for windows 3, 6, 12, 24 and 168; `missing_flag` and
  `hours_since_observation`; `hour_of_day`, `month`, `hour_sin`, `hour_cos`; and one-hot
  `season_winter`, `season_pre_monsoon`, `season_monsoon`, `season_post_monsoon`.
- **W1 adds reanalysis at or before the origin:** `w1_temperature_2m`,
  `w1_relative_humidity_2m`, `w1_wind_speed_10m`, `w1_wind_sin`, `w1_wind_cos`,
  `w1_precipitation`, `w1_pressure_msl` (wind direction enters as sin/cos).
- **W2 adds the archived forecast valid at `origin + horizon`**, with the same names under
  `w2_*`, only while the horizon is inside the source's lead (GFS 5 h, JMA 11 h).

Nothing is derived from data after the forecast origin; sentinel values are masked in
features and excluded as targets, and missing hours are never imputed. The frozen test
window is defined by `guard.test_window_bounds`, not re-derived per module.

## Split registry (`data/splits/splits.json`)

The committed JSON written by `python -m airquality splits`. Top-level keys: `version`,
`timezone`, `config` (the dates, `n_folds`, `purge_gap_hours`, `max_horizon`,
`max_lag_hours`), `test_window` (`start_utc`, `end_utc`), `purge` (`rule` and
`last_admissible_origin_utc` per horizon), `folds`, `note` and `sha256` (checksum of the
payload). Each fold carries `fold`, `train_start_utc`, `train_end_utc`, `val_start_utc`,
`val_end_utc`, `purge_gap_hours` and `rows` (measured counts at `max_horizon`:
`train_origins`, `train_pairs`, `train_full_history`, `val_origins`, `val_pairs`,
`val_full_history`). It is a frozen artefact: read it, do not edit it.

## Evaluation tables

`reports/final/final_evaluation.json` is the machine-readable final evaluation. Its lists
share the record shapes below (`reports/final/final_evaluation.md` renders them as tables):

| Key | One record per | Fields |
|---|---|---|
| `metrics` | model × horizon (1–24) | `model`, `horizon`, `rows`, `mae`, `rmse`, `bias`, `r2`, `skill_vs_persistence` |
| `days` | model × horizon | `model`, `horizon`, `rows`, `days`, `days_actual`, `days_predicted`, `tp`, `fp`, `fn`, `tn`, `precision`, `recall`, `f1`, `actual_rate`, `predicted_rate` |
| `event` | model × horizon | the same confusion counts and rates without the `days*` fields |
| `groups` | model × horizon group | `model`, `group`, `horizons`, `horizon`, `rows`, `mae`, `rmse`, `bias`, `r2`, `skill_vs_persistence` |
| `sensitivity` | horizon | `horizon`, `rows`, `candidate_mae`, `sensitivity_mae`, `mae_difference`, `candidate_skill`, `sensitivity_skill`, `skill_difference` |
| `tier_gaps`, `w2_gaps` | cut | `cut`, `rows`, `blocks`, `mae_gap`, `gap_low`, `gap_high`, `mse_gain`, `mse_low`, `mse_high`, `includes_zero` |
| `interval_coverage` | level × method × group | `level`, `nominal`, `method`, `group`, `rows`, `coverage`, `width`, `gap` |
| `interval_seasonal` | level × season | `level`, `nominal`, `season`, `rows`, `coverage`, `width`, `gap` |
| `seasonal` | model × season | `model`, `season`, `folds`, `rows`, `mae`, `rmse`, `bias` |
| `coverage` | season | `season`, `grid_hours`, `observed_hours`, `observed_pct`, `days_18h` |
| `stale_history` | the h = 24 decline audit | `horizon`, `window_rows_with_observed_target`, `scored`, `declined`, `declined_share`, `policy`, `columns_with_missing_values`, `hours_since_observation_zero_share`, `missing_flag_share` |

`bias` is `mean(observed − predicted)` in µg/m³; `skill_vs_persistence` is
`1 − MSE(model) / MSE(persistence)`. `data/app/evaluation_slice.parquet` is the display
slice: `origin_utc`, `target_utc`, `horizon`, `model`, `y`, `yhat`, `persistence`, `season`.

## App artefacts (`data/app/`, committed, CC BY 4.0)

`data/app/README.md` is the full description and `provenance.json` the licence record. In brief:

- `final_model.json`: `entries[0..23]`, one per horizon, each with the ordered feature
  `columns`, the standardiser's mean and scale, ridge coefficients, intercept, training rows,
  parameters and checksums.
- `demo_inputs.parquet`: tidy long table with `kind` (`air`, `weather`, `origin`, `meta`),
  `timestamp_utc`, `name`, `value`, `text`.
- `delhi_stations.parquet`: `station_id`, `station_name`, `latitude`, `longitude`,
  `value_ug_m3`, `observed_utc`, `band_label`, `band_colour`.
- `evaluation_slice.parquet`: the eight columns listed above, h = 12 and h = 24 only.
- `provenance.json`: `budget`, `files[]` (path, bytes, rows, sha256, licence, sources,
  attribution, selection rule), `licences`, `phase`, `statement`, `written_at`.
