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

## Known limitations

- The archive is stale: the station's last reading is 2025-09-01, so forecasts are
  demonstrations on historical data, not current conditions.
- One station, one city. Nothing here generalises to other cities without re-checking.
- Sensor gaps are flagged, not hidden; missingness varies by season.

*(Metrics, intervals and the final model description are added in P8–P9, after the single
final-test evaluation in P7.)*
