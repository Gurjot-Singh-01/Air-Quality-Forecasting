# Air Quality Forecasting — hourly PM2.5, Delhi Shadipur

[![licence: MIT](https://img.shields.io/badge/code%20licence-MIT-blue.svg)](LICENSE)
[![data: CC BY 4.0](https://img.shields.io/badge/data-CC%20BY%204.0-lightgrey.svg)](docs/data_sources.md)

**What this is.** Hourly PM2.5 forecasts 1–24 h ahead at CPCB Shadipur, Delhi (`site_113`),
trained on 2015-03 → 2023-08 and evaluated once on the frozen window 2023-09-01 → 2024-08-31.
A demonstration on a published archive — not a live public-health service, and nothing here is current.

**Headline.** A ridge regression on lagged PM2.5 beats persistence on MAE at **24 of 24 horizons**:
**41.27 vs 57.13 µg/m³ at h = 12**, **42.71 vs 47.97 at h = 24**; the 24-hour-mean exceedance
(> 60 µg/m³) reaches **F1 0.954** at h = 24.

**The honest headline.** On the frozen window the weather block is **not separable from noise** —
every tier interval contains zero (h = 12: +0.233 [−0.113, +0.590]). Pollution history does the
work; the four tiers exist to make that checkable.

**Limitations.** One station, one year, one seed · the last observation is 2025-09-01 · 16.5 % of
test-window rows are declined for a stale history, not imputed · no live feed, no deployment, CI
has never run.

**Run it.** `.\scripts\setup.ps1`, then `.\.venv\Scripts\python.exe -m airquality app` for the
seven-page local app; `python -m airquality --help` for the pipeline (collect → clean → splits →
features → benchmark → final → app-data).

**Read more.** [Evaluation report](docs/evaluation_report.md) · [Model card](docs/model_card.md) ·
[Final evaluation](reports/final/final_evaluation.md).

![The app's Forecast page](docs/images/app_forecast.png)

*The Forecast page on the demo origin: the model's 24 hourly predictions against persistence, with
the declines and the staleness label the interface refuses to hide.*

## The question this project is built around

> **How much of tomorrow's PM2.5 can be predicted from the pollution history alone, and
> what do weather forecasts add beyond that?**

Everything else — the models, the features, the evaluation — exists to answer that question
honestly. The comparison is run as four explicitly labelled tiers:

| Tier | Weather input | What it represents |
|---|---|---|
| W0 | none | pollution history only |
| W1 | observations/reanalysis up to the forecast origin | what you knew at issue time |
| W2 | archived forecast issued at or before the origin | what is genuinely deployable |
| W3 | future observed weather | an oracle, reported once as a labelled upper bound |

## What it forecasts

Hourly PM2.5 (µg/m³) at CPCB station **Shadipur, Delhi** (`site_113`) for horizons 1–24 h,
trained on **2015-01-01 → 2023-08-31** (the first PM2.5 reading at this station is
2015-03-23) and evaluated once on a frozen **2023-09-01 → 2024-08-31** test window.
Validation is chronological with a purge gap, never random. The headline exceedance metric is
the **24-hour mean above 60 µg/m³**, because that is the form the Indian NAAQS standard takes.

**The most recent twelve months are excluded from evaluation, deliberately.** January, February
and March 2025 return zero rows for every parameter at every station in the public CPCB archive
as re-published by XKDR, so the window 2024-09-01 → 2025-08-31 is only 72% covered and contains
no January or February at all — no Delhi winter peak. Evaluating on the hours that happen to be
present would understate the error, which is worse than a smaller test set. That period is
stated, not silently dropped. See `reports/audit/air_coverage.md`.

## Data and licences

- **Air quality:** *India Air Quality Database, XKDR Forum* (CC BY 4.0), built from CPCB's
  CAAQMS network and the US Department of State via AirNow. See
  [`docs/data_sources.md`](docs/data_sources.md) for the required attribution and XKDR's
  no-warranty notice.
- **Weather:** Open-Meteo (CC BY 4.0).

**The code is MIT; the data is not.** `LICENSE` covers the source code only. Anything derived
from XKDR remains CC BY 4.0 and must carry its attribution.

## Quick start

```powershell
.\scripts\setup.ps1          # create .venv and install pinned requirements
.\.venv\Scripts\Activate.ps1
python -m airquality config      # print the resolved configuration
python -m airquality validate    # check it for internal consistency
python -m pytest -q              # offline test suite
```

Copy `.env.example` to `.env` and add `XKDR_API_KEY` (and optionally `OPENAQ_API_KEY`) for
full history. Without a key the code falls back to XKDR's public demo key, which is capped at
10,000 rows per query and cannot download non-2024 bulk Parquet.

## Repository layout

```
configs/config.yaml     every tunable number in the project
src/airquality/         config, io guards, collectors, features, models, CLI
tests/                  offline tests; no network in CI
docs/                   data sources, data dictionary, model card, learning notes
data/raw|interim|processed/   git-ignored data layers
data/app/               small committed artefacts the app needs
```

See `AGENTS.md` for the working rules.
