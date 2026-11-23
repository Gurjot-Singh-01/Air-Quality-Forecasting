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
- **Final test window moved to 2023-09-01 → 2024-08-31** (training ends
  2023-08-31). The previous window, 2024-09-01 → 2025-08-31, is only 72% covered
  because January–March 2025 are empty at every station, which leaves it with no
  Delhi winter peak; it is now **excluded from evaluation**, and the exclusion is
  documented rather than the period silently dropped.
- **Cross-city station swapped:** `site_272` Kendriya Vidyalaya, Lucknow →
  `site_277` Lalbagh, Lucknow, which has no empty years (`site_272` has three:
  2019, 2020, 2021) and the highest coverage of the Lucknow candidates.
- Added a second archived-forecast series, `jma_seamless` (2016-01 → 2025-08,
  1.0° grid), so the weather-tier comparison can train every tier on a common
  multi-year period. Its effective lead is 0–11 h, inferred rather than measured.
- W2 weather tier restricted to an explicit `gfs_seamless` model; the API
  default is byte-identical to the reanalysis and would leak the future.
- Demo-key restriction restated correctly: all years via `/v1/measurements`,
  bulk Parquet 2024-only.
- Exceedance metric defined as the 24-hour mean above 60 µg/m³.
- Two station names corrected from the station metadata (`site_5964`, `site_5678`).

### Notes
- No data has been downloaded yet. No model exists yet.
