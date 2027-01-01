# Air Quality Forecasting — hourly PM2.5, Delhi Shadipur

[![licence: MIT](https://img.shields.io/badge/code%20licence-MIT-blue.svg)](LICENSE)
[![data: CC BY 4.0](https://img.shields.io/badge/data-CC%20BY%204.0-lightgrey.svg)](docs/data_sources.md)
[![CI](https://github.com/Gurjot-Singh-01/Air-Quality-Forecasting/actions/workflows/ci.yml/badge.svg)](https://github.com/Gurjot-Singh-01/Air-Quality-Forecasting/actions/workflows/ci.yml)

**What this is.** This project asks how much of tomorrow's PM2.5 can be forecast from pollution
history alone, and what weather forecasts add on top of it. It fits a ridge model per horizon
at CPCB Shadipur, Delhi (`site_113`) on data before 2023-09 and evaluates it once on a frozen
window it never saw. The answer is that pollution history does essentially all the work: on
that window the weather block cannot be shown to add anything beyond noise. Everything here
is an offline replay on archived data, not a live service.

**Headline.** The model beats persistence on MAE at **24 of 24 horizons**: **20.58 vs
21.93 µg/m³ at h = 1** (only about 6 % better), **41.27 vs 57.13 at h = 12**, and
**42.71 vs 47.97 at h = 24** (about 11 % better). R² is about **0.54** at the headline
horizons, and the 90 % block-conformal interval is about **±48 µg/m³**. Against seasonal
persistence (the same hour yesterday) the model is also lower at every horizon (for example
41.27 vs 62.50 at h = 12). The 24-hour-mean exceedance (> 60 µg/m³) reaches **F1 0.954** at
h = 24, but about 77 % of the scored rows exceed the threshold and climatology already scores
**F1 0.935** on the same rows, so that event metric is not strong evidence of skill.

**The honest headline.** On the frozen window the weather block is **not separable from noise** —
every tier interval contains zero (h = 12: +0.233 [−0.113, +0.590]; h = 24: +0.172
[−0.334, +0.745]; winter: +0.403 [−0.003, +0.821]). This contradicts the validation folds,
where weather added 0.66 µg/m³ [0.27, 1.07] at h = 12. Pollution history does the work; the
four tiers exist to make that checkable.

**Limitations.** One station, one 12-month window (2023-09-01 → 2024-08-31), one seed · the
model was fitted before 2023-09 and has not been refitted · the archive's edge is 2026-11-08 ·
the model declines origins with missing history (at the demo origin, 88 of 169 selectable
origins over the last seven days are served and 81 declined; on the frozen window at h = 24,
1,346 of 8,167 rows were declined, 16.48 %) · sharp peaks can be badly under-forecast (the scored hour: 756.8 µg/m³ observed vs 165.0
predicted) · a
linear model can produce negative values · no live feed.

**Run it.** See [Quick start](#quick-start) below. On Windows PowerShell,
`.\scripts\setup.ps1` creates `.venv` and installs the pinned requirements; activate the
environment and run `python -m airquality app` for the seven-page local app. `python -m
airquality --help` lists the pipeline (collect → clean → splits → build-features → train →
final → app-data).

**Live demo (archived data):** https://air-quality-forecasting01.streamlit.app

**Read more.** [Evaluation report](docs/evaluation_report.md) · [Model card](docs/model_card.md) ·
[Final evaluation](reports/final/final_evaluation.md).

![The app's Forecast page](docs/images/app_forecast.png)

*The Forecast page on the demo origin: the model's 24 hourly predictions (clipped at zero) with
the 90 % block-conformal half-width band, drawn over the CPCB colour bands. The dashed line
marks the origin.*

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

**The next twelve months are not used for evaluation.** The window 2024-09-01 → 2025-08-31
was originally excluded on 2026-11-23 because of gaps: January, February and March 2025 then
returned zero rows for every parameter at every station in the public CPCB archive as
re-published by XKDR. The archive has since been back-filled: the regenerated
`reports/audit/air_coverage.md` now shows 8,022 of 8,760 hours (91.6 %) at `site_113`. The
window stays unused — this project has not refitted the model or re-run its final
evaluation to look for a better number.

## Data and licences

- **Air quality:** *India Air Quality Database, XKDR Forum* (CC BY 4.0), built from CPCB's
  CAAQMS network and the US Department of State via AirNow. See
  [`docs/data_sources.md`](docs/data_sources.md) for the required attribution and XKDR's
  no-warranty notice.
- **Weather:** Open-Meteo (CC BY 4.0).

**The code is MIT; the data is not.** `LICENSE` covers the source code only. Anything derived
from XKDR remains CC BY 4.0 and must carry its attribution.

## Quick start

```bash
python -m venv .venv
# Windows (cmd/PowerShell):
.venv\Scripts\activate
# macOS/Linux:
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pip install -e . --no-deps
python -m airquality config      # print the resolved configuration
python -m airquality validate    # check it for internal consistency
python -m pytest -q              # offline test suite
python -m airquality app         # the seven-page app on 127.0.0.1:8501
```

On Windows PowerShell, `.\scripts\setup.ps1` also creates `.venv` and installs the pinned
requirements. On macOS/Linux, use `python` (or `python3` if that is the command on your PATH).

Copy `.env.example` to `.env` and add `XKDR_API_KEY` (and optionally `OPENAQ_API_KEY`) for
full history. Without a key the code falls back to XKDR's public demo key, which is capped at
10,000 rows per query and cannot download non-2024 bulk Parquet.

## What you can and cannot reproduce from a clone

- **The app runs from the committed files.** `data/app/` and
  `reports/final/final_evaluation.json` are committed; the app reads them, calls no API and
  needs no key.
- **The full pipeline needs the data layers.** Re-running collection requires `XKDR_API_KEY`
  in `.env`; `data/raw/` and `data/interim/` are not committed and are rebuilt with
  `collect-air`, `collect-weather` and `clean`.
- **The frozen evaluation is not re-run to tune anything.** `python -m airquality final`
  reads the frozen window once and writes `reports/final/` and the model artefact; the hashes
  in `data/app/README.md` identify the published files.

## CI
`.github/workflows/ci.yml` runs lint and the offline tests on Python 3.12, 3.13 and 3.15.

## Repository layout

```
configs/config.yaml     every tunable number in the project
src/airquality/         config, io guards, collectors, features, models, CLI
tests/                  offline tests; no network in CI
docs/                   data sources, data dictionary, model card
data/raw|interim|processed/   git-ignored data layers
data/app/               small committed artefacts the app needs
```