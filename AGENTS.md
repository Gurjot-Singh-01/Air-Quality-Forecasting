# Rules for AI tools working on this repository

1. Read `PROJECT_STATUS.md` before doing anything. Update it after every task.
2. Do not start a phase that has not been approved; stop at the gates (Gate 0 plan, Gate 1 data source and station, Gate 2 final model, Gate 3 pre-release).
3. Never use data after the forecast origin time `t` to build features. Never touch the final test set before the final-test phase (P7).
4. Never claim something ran, passed or downloaded unless you ran it in this session. Label statements VERIFIED, ASSUMED or UNVERIFIED in `PROJECT_STATUS.md`.
5. Never hardcode secrets or paths; use `.env` (with `.env.example` committed) and `configs/config.yaml`. Never commit raw data, keys or large files.
6. Keep code simple and readable; no new dependency without a reason recorded in the decision log.
7. Do not push, tag or deploy. Prepare and explain; the owner does it.
8. Teach: explain important decisions briefly and write details to `docs/learning/`.

## Project-specific facts to keep in mind

- Target: hourly PM2.5 (µg/m³) at Delhi Shadipur (XKDR `site_113`), horizons 1–24 h. Exceedance threshold 60 µg/m³ (India NAAQS 24-hour PM2.5).
- Primary data: XKDR India Air Quality Database (CC BY 4.0), `/v1/measurements`, `collected_at` is **naive IST** — convert to UTC on ingest and test it.
- Weather: Open-Meteo. Reanalysis for W1, Historical Forecast API for W2 (real data from 2017 only). Never use future observed/reanalysis weather as a feature (W3 is an oracle, reported once and labelled).
- Secondary data: Vonter CPCB archive (ODbL-1.0, share-alike). Anything derived from it must stay git-ignored.
- `_probe/` is scratch, git-ignored, and contains a script (`extract_station_pm25.py`) that must not be re-run.
- Machine: Windows, 8 GB RAM, no GPU. Parquet + DuckDB + downcast dtypes; fetch in month-sized chunks.
