# Changelog

All notable changes to this project are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Planned
- P2: XKDR and Open-Meteo collectors, coverage audit, weather-provenance audit.

## [0.1.0] - 2026-11-21

### Added
- P0 research plan and corrected data-source registry (`PROJECT_STATUS.md`).
- Project skeleton: `src/airquality/` package, `configs/config.yaml`, CLI
  (`config`, `validate`), PowerShell setup script, offline pytest suite, ruff
  and pytest configuration, GitHub Actions workflow.
- `src/airquality/io.py` with the guards found necessary during verification:
  a mandatory `User-Agent`, truncation and zero-row assertions, and a single
  IST→UTC conversion point.
- `docs/data_sources.md` with the XKDR licence, citation, disclaimer and
  timezone note kept verbatim, plus the CC BY 4.0 / ODbL / unverified-terms
  distinction between sources.
- `LICENSE` (MIT for the code only) and this changelog.

### Changed
- Final test window corrected to 2024-09-01 → 2025-08-31; the station has no
  data for January–March 2025.
- W2 weather tier restricted to an explicit `gfs_seamless` model; the API
  default is byte-identical to the reanalysis and would leak the future.
- Demo-key restriction restated correctly: all years via `/v1/measurements`,
  bulk Parquet 2024-only.
- Exceedance metric defined as the 24-hour mean above 60 µg/m³.
- Two station names corrected from the station metadata (`site_5964`, `site_5678`).

### Notes
- No data has been downloaded yet. No model exists yet.
