# Model card (stub — written in P9)

## Intended use

Demonstration of a 24-hour PM2.5 forecasting pipeline for one Indian monitoring station. It
answers a research question; it is **not** a public-health warning system and must not be used
to decide whether to go outside, close a school or issue an advisory.

## Data

- Target: hourly PM2.5 at CPCB Shadipur, Delhi (`site_113`), from the India Air Quality
  Database, XKDR Forum (CC BY 4.0).
- Weather: Open-Meteo (CC BY 4.0), in W0–W3 tiers as defined in `PROJECT_STATUS.md`.
- **No warranty.** XKDR publishes the data as received; readings are preliminary and not
  validated for regulatory, legal or health decisions.

## Evaluation period

The final test set is **2023-09-01 → 2024-08-31**; training ends 2023-08-31 and the model is
evaluated on the test window once.

**The period 2024-09-01 → 2025-08-31 is excluded from evaluation.** It exists in the record,
but January, February and March 2025 return zero rows for every parameter at every station in
the public CPCB archive as re-published by XKDR, which leaves that window 72% covered and with
no January or February — no Delhi winter peak. Evaluating on the observed hours would
systematically understate the error and distort every exceedance metric, so the window is
stated here as excluded rather than quietly used. This is a property of the source archive,
not of this pipeline.

## Known limitations

- The archive is stale: the newest hour whose previous 168 hours are complete is
  2026-11-08 13:30 UTC (the archive's edge), so forecasts are demonstrations on historical
  data, not current conditions.
- **The app and the evaluation are on different periods.** The app's demonstration forecast
  runs from the archive's edge (2026-11-08), while the evaluated test set ends
  2024-08-31. A forecast shown in the app is not a test-set forecast, and its accuracy is not
  a test-set metric; the Data-and-limits page (P8) must say so plainly instead of letting the
  two be conflated.
- One station, one city. Nothing here generalises to other cities without re-checking.
- Sensor gaps are flagged, not hidden; missingness varies by season.

*(Metrics, intervals and the final model description are added in P8–P9, after the single
final-test evaluation in P7.)*
