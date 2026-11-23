# Air Quality Forecasting — hourly PM2.5, Delhi Shadipur

[![licence: MIT](https://img.shields.io/badge/code%20licence-MIT-blue.svg)](LICENSE)
[![data: CC BY 4.0](https://img.shields.io/badge/data-CC%20BY%204.0-lightgrey.svg)](docs/data_sources.md)

**Status: under construction.** The scaffold, configuration and I/O guards exist; data
acquisition starts in P2. Nothing here is a live public-health service.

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

See `PROJECT_STATUS.md` for the current phase, decisions and logs, and `AGENTS.md` for the
working rules.
