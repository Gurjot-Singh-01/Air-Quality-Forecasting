# Data sources, licences and obligations

This file is the licence record for the project. **Nothing derived from a source may be
committed until its obligations are written down here.** It is not legal advice.

Two licences apply to this repository, and they cover different things:

- **Code:** MIT (`LICENSE`).
- **Data distributed with this repository** (for example small derived samples under
  `data/app/` or figures under `reports/`): derives from the India Air Quality Database,
  XKDR Forum, and stays **CC BY 4.0**.

---

## 1. XKDR India Air Quality Database — primary pollution source

- **URL:** <https://airquality.xkdr.org>
- **Access:** REST API (`/v1/meta`, `/v1/stations`, `/v1/parameters`, `/v1/measurements`,
  `/v1/files`) plus monthly bulk Parquet. A key is required for `/v1/measurements`; a public
  demo key exists and is row-capped at 10,000 rows per query.
- **Coverage:** 558 stations, 196,521,834 rows, 2009-01 → 2026-03, 15 parameters.
- **What we redistribute:** at most small derived samples (a single station, a bounded date
  range) under `data/app/`, carrying the attribution below. Raw downloads stay in the
  git-ignored `data/raw/` layer.

### Licence (verbatim)

> The compilation is released under Creative Commons Attribution 4.0: use it for anything,
> including commercial work, and credit India Air Quality Database, XKDR Forum together with
> the sources, the Central Pollution Control Board's Continuous Ambient Air Quality
> Monitoring network and the US Department of State via AirNow.

### Citation (verbatim)

> XKDR Forum (2026). India Air Quality Database. https://airquality.xkdr.org

### Disclaimer (verbatim)

> No warranty. The data is provided as is, without warranty of any kind. It is published as
> received from the monitoring networks, which themselves label readings preliminary and not
> fully validated, and it has not been validated by XKDR for regulatory, legal or health
> decisions.

This notice must appear in the README, the model card and the Streamlit app's data-and-limits
page. It is not boilerplate: every forecast in this project inherits it.

### Timezone (verbatim)

> collected_at is a naive timestamp in Indian Standard Time (UTC+05:30).

Consequence in code: `airquality.io.to_utc` is the only place that converts it, with an
explicit `Asia/Kolkata`, and a test asserts that `2024-01-01 00:00` IST becomes
`2023-12-31 18:30` UTC.

### Upstream terms — **UNVERIFIED**

CPCB's own terms of use for the CAAQMS data have **not** been verified. The compilation's
licence is clear; the upstream authority's terms are not. We do not script against
`airquality.cpcb.gov.in`, and nothing here should be read as a statement about CPCB's terms.

---

## 2. Open-Meteo — weather (CC BY 4.0)

- **URLs:** <https://archive-api.open-meteo.com> (reanalysis), <https://historical-forecast-api.open-meteo.com>
  (archived forecast), <https://air-quality-api.open-meteo.com> (model output).
- **Licence:** CC BY 4.0, free for non-commercial use. Attribution: "Weather data by
  Open-Meteo.com (CC BY 4.0)".
- **Limits:** 10,000 requests/day, 5,000/hour, 600/minute; no key.
- **What we redistribute:** nothing raw. Figures and aggregate statistics only.

### W2 caveat (verified 2026-11-21)

The Historical Forecast API's default `best_match` model returns values **byte-identical to
the reanalysis** for historical dates, and `previous-runs-api` behaves the same while ignoring
`lead_time`. Using either as "forecast weather" would be look-ahead leakage dressed up as a
feature. W2 therefore always names a model explicitly, and reports the effective lead of the
stitched series as a measured or explicitly-labelled inferred quantity rather than an assumed
one.

Two explicit-model series are collected (added 2026-11-23):

| Series | Window | Resolution | Effective lead |
|---|---|---|---|
| `jma_seamless` | 2016-01 → 2025-08 | 1.0° (coarse, ~110 km) | **0–11 h, PARTIALLY VERIFIED** — an inference from a 12-hourly cycle and the measured GFS precedent; no per-run archive exists |
| `gfs_seamless` | 2023-01 → 2025-08 | 0.25° (sharp) | **0–5 h, VERIFIED** by matching 25 per-run archives |

**Never pass `models=` to `archive-api`.** Adding it makes the archive endpoint return
forecast-model output instead of reanalysis; a comparison then silently becomes
forecast-vs-forecast with a mean error of exactly 0.00, which looks like a perfect model and
is a broken request. `models=` belongs only on `historical-forecast-api` and
`single-runs-api`, and a test asserts the archive collector never sends it.

The Air Quality API is **model output**. It is never a supervised target; it may appear only
as a labelled comparison baseline.

---

## 3. Vonter `india-cpcb-aqi` — internal cross-check only (ODbL-1.0)

- **URL:** <https://github.com/Vonter/india-cpcb-aqi>
- **Licence:** **ODbL-1.0, share-alike.** The repository also notes that some individual
  contents are copyright CPCB.
- **Consequence:** anything derived from it — joined tables, features, metrics computed from
  its values — could be considered a derivative database and would have to be ODbL. **Nothing
  derived from Vonter is committed.** It is used locally to cross-check XKDR values and to
  explore station-level meteorology; results are reported only as aggregate statistics.
- Its value is real: it is the only source with station-level meteorology (AT, RH, WS, WD, RF,
  SR, BP) and true 15-minute resolution, and it is an independent re-derivation of the same
  CPCB feed.

---

## 4. OpenAQ v3 — cross-validation (optional, key required)

- **URL:** <https://api.openaq.org/v3>
- **Licence:** **per location.** Each location carries its own licence; `/v3/locations` and
  `/v3/licenses` expose `commercialUseAllowed`, `attributionRequired` and
  `shareAlikeRequired`. There is no single project-wide licence, so no OpenAQ-derived value is
  committed; the check is reported as a statistic ("median absolute difference between
  sources over N paired hours").
- **Limits:** 60 requests/minute, 2,000/hour; a key is required (401 without one).
- **Role:** confirm that XKDR's values agree with an independent copy of the same CPCB feed.
  Never a training input.

---

## 5. CPCB CCR / CAAQMS — the authority, manual download only

- **URL:** <https://airquality.cpcb.gov.in/ccr/>
- **Terms:** © CPCB; **UNVERIFIED**. No documented API; the site is a JavaScript single-page
  app exposing a station list and per-station archives.
- **Policy:** we do **not** script against it. If fresher data is ever needed, the route is a
  documented manual download followed by an ingest of the user-supplied file, and the terms
  are checked first. The project must not bypass authentication, CAPTCHAs, rate limits or
  terms of use.

---

## 6. Princeton CPCB 2015–2019 — frozen reference (CC BY 4.0)

- **URL:** <https://doi.org/10.34770/60j3-yp02>
- **Licence:** CC BY 4.0.
- **Status:** not downloaded. It overlaps XKDR and stops in 2019. Kept as a frozen reference in
  case the primary source ever changes shape.

---

## 7. NASA FIRMS — optional, not used

Fire radiative power is a **proxy for fires, not for emissions**. If it is ever added, it is a
lagged feature only, with the same leakage discipline as everything else, and a decision-log
entry. Not part of the current scope.

---

## Attribution block to copy into user-facing output

```
Air quality: India Air Quality Database, XKDR Forum (CC BY 4.0) — https://airquality.xkdr.org
  Sources: Central Pollution Control Board CAAQMS network; US Department of State via AirNow.
  Readings are published as received and are preliminary; XKDR provides no warranty and has
  not validated them for regulatory, legal or health decisions.
Weather: Open-Meteo (CC BY 4.0) — https://open-meteo.com
```
