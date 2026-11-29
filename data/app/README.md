# `data/app/` — the artefacts the app reads (P8)

Everything here is small, derived, committed and **CC BY 4.0**. The app reads these files
and `reports/final/final_evaluation.json`; it reads no `data/raw`, `data/interim` or
`data/processed` file, calls no API and needs no key.

**The four data files total 452,770 bytes** of a 5,242,880-byte (5 MB) budget; the whole
directory, this README included, is 468,862 bytes (458 KB). That closes the 5 MB open
condition from the first gate. `provenance.json` records the directory total as measured when it was
written, and the app's Reproduce page measures it again at runtime.

| File | Bytes | Rows | SHA-256 |
|---|---|---|---|
| `final_model.json` | 91,292 | 24 entries | `2603b784aabd8ce54da92b87a8dbc4d9acd368ed233b82aaca4acd6d3e23d564` |
| `demo_inputs.parquet` | 15,444 | 4,050 | `9c11ce97831fc171410665a22146f2fc240d6409fb766c47cbdcb9b2c4e557c6` |
| `evaluation_slice.parquet` | 338,443 | 13,203 | `df1801ec6ac866eebe0a737edfd519f26fe7a72e42f0f2ea0d098a5d942c28e4` |
| `delhi_stations.parquet` | 7,591 | 53 | `5c65a6d5dbc4a5284d7905027104c581c5f09bc0a16c2c91d54a0202be488660` |
| `provenance.json` | — | 4 entries | (the sidecar; it carries the hashes above) |

`provenance.json` is the licence record: one entry per committed **data** file, with its
sources, licence, retrieval date, selection rule, row count and SHA-256. §5's rule is that
no committed data file may exist without one.

Everything is rebuilt by:

```bash
python -m airquality app-data              # the model slice, the demo inputs, the sidecar
python scripts/collect_station_map.py      # the station map: one XKDR request per station
```

`app-data` needs the interim layer, and it makes **one** Open-Meteo archive request (see
`demo_inputs.parquet` below). The collector needs the XKDR key in `.env` and makes 55
requests of one station and one month each; it rewrites its own provenance entry. Neither
fits anything: the evaluation slice is predicted with the
committed artefact.

---

## `final_model.json` — the frozen Gate 2 model (P7)

The nominated ridge (strategy A, tier W1, long lags kept, α = 10.0 from the P6 search),
fitted on everything before the frozen test window with the per-horizon purge rule. It is
JSON — not a pickle — so it can be read, diffed and audited: per horizon it carries the
ordered feature names, the standardiser's mean and scale, the ridge coefficients, the
intercept, the training-row count and the tuned parameters, plus the feature plan, the
training window, the purge rule and the configuration digest.

* **Load and verify**: `airquality.final.load_artifact()` reads this file and refuses to
  load it if its SHA-256 does not match the value stored inside it.
  `airquality.app.data.load_model()` adds the *file* hash as well, so an internally
  consistent copy that is not the published bytes is refused too.
* **Predict**: `airquality.final.artifact_predict(entry, design)` evaluates one horizon
  from that entry — standardise, multiply by the coefficients, add the intercept. No
  scikit-learn is needed at inference time.
* **Checksum**: two hashes, because they answer two different questions. The **content
  checksum** is the canonical JSON of the payload excluding the checksum field itself — that
  is the value stored inside the file, the value `load_artifact()` verifies, and the value
  printed in `reports/final/final_evaluation.md` §10
  (`ec6ec5ab988e4599e625bf918db889841e28bafdc8516775a55707fac2ffa91f`). The **file
  checksum** is the SHA-256 of the bytes on disk
  (`2603b784aabd8ce54da92b87a8dbc4d9acd368ed233b82aaca4acd6d3e23d564`), which necessarily
  differs because the file contains its own checksum. A refit produces a new pair, so a
  stale copy is detectable rather than silent.
* **Stale history**: the model declines a row whose 168-hour history is incomplete. A
  caller must serve a forecast only when the previous week is complete, and say so when it
  cannot — nothing here imputes a lag.

---

## `demo_inputs.parquet` — the demonstration forecast's inputs

A **tidy long table**, one observation per row, because the air block and the weather block
have different columns and a wide frame would be mostly nulls with a fragile dtype each.

| Column | Meaning |
|---|---|
| `kind` | `air`, `weather`, `origin` or `meta` |
| `timestamp_utc` | the hour (from the cleaned layer, on `:30` UTC for air; `:00` for weather) |
| `name` | `pm25`, a QC flag, a weather variable, or a metadata key |
| `value` | the number, for `air` and `weather` rows |
| `text` | the string, for `origin` and `meta` rows |

What it contains:

* **337 air hours**, `2025-08-18 17:30 UTC` → `2025-09-01 17:30 UTC`: the origin (the
  record's last observation), the **168 hours** the lags and windows reach back over, and
  six further days of padding so the seven-day origin selector never runs out of input
  inside the file. Each hour carries `pm25` and the five QC flags the builder reads
  (`is_missing`, `is_sentinel`, `is_stuck`, `is_out_of_range`, `is_imputed`).
* **337 weather hours**, the W1 reanalysis at or before each of those origin hours.
  **318 of them come from the local interim reanalysis layer; 19 (2025-09-01 00:00 → 18:00
  UTC) were filled once from the Open-Meteo archive**, because the local reanalysis
  collection ends 2025-08-31 23:00 UTC. The fill is recorded in `provenance.json`: without
  it the frozen W1 model would decline at its own demo origin for a reason that is an
  artefact of collection rather than a fact about the data. Nothing else was touched.
* **One `origin` row**: `2025-09-01T17:30:00+00:00`, so the file alone carries the origin.
* **Five `meta` rows**: station id, station name, parameter, unit and the XKDR attribution.

Rebuild it from the cleaned layer with `python -m airquality app-data`.

---

## `evaluation_slice.parquet` — a bounded slice of the frozen-window evaluation

**Selection rule: every row of the frozen window that the frozen artefact scores at
h = 12 and h = 24, with no sampling** — 6,617 and 6,586 rows, 13,203 in total. The other
22 horizons are **not** in this file; they are in `reports/final/final_evaluation.json`,
which the app also reads.

| Column | Meaning |
|---|---|
| `origin_utc`, `target_utc` | issue hour and the hour being forecast |
| `horizon` | 12 or 24 |
| `model` | the candidate's label as the published tables spell it |
| `y` | the observed PM2.5 at the target hour, µg/m³ |
| `yhat` | the artefact's prediction |
| `persistence` | the origin hour's own observed value, carried forward |
| `season` | the configured season of the origin (local month) |

Two things make it honest:

1. **Its rows are the report's rows.** P7 scores every arm in the comparison on the rows
   *all* of them scored, so the h = 12 table is 6,617 rows rather than the 6,840 the model
   alone could serve. The slice uses the table's rows, so a chart drawn from it agrees with
   the number printed beside it.
2. **It reproduces the published numbers exactly.** At build time the row counts and MAEs
   are asserted against `reports/final/final_evaluation.json` (6,617 rows at 41.267 and
   6,586 at 42.706, with persistence at 57.129 and 47.972). A mismatch fails the build
   instead of shipping a chart that disagrees with the report.

It is produced by applying the **committed artefact** to the frozen window through
`airquality.guard.final_test_frame` — the audited final-test door — with no fit and no new
metric. It is a display sample, and the app says so.

---

## `delhi_stations.parquet` — the Delhi station map (M2b)

One row per station inside the Delhi box (lat 28.4-28.9, lon 76.8-77.6) of
`data/raw/xkdr/stations.json`, with that station's newest PM2.5 reading in the 2025-09
archive and the CPCB band it falls in: `station_id`, `station_name`, `latitude`,
`longitude`, `value_ug_m3`, `observed_utc`, `band_label`, `band_colour`. The collector
asked 55 stations, 53 returned a usable reading and the other two (`site_146`,
`site_5045`) had no PM2.5 row in the month and are named as skipped in the sidecar. The
band label and colour are computed from the value by `airquality.app.bands`, and the app
recomputes them on load and refuses the file if a stored band disagrees. **The archive
has been back-filled since the frozen layers were collected**: on 2026-11-23 the
catalogue said each station's last reading was 2025-09-01 and site_113 had 24 rows that
month; the same month now returns rows through 2025-09-30, so the map's readings are
2025-09-27 to 2025-09-30 while `demo_inputs.parquet` still ends at 2025-09-01 17:30 UTC.
The Forecast page states both dates rather than letting them argue. The map draws no
basemap: a tile service would be a runtime request to another host, and the app makes
none.

## Verifying all of it by hand

```bash
python - <<'PY'
import hashlib, json
from pathlib import Path

root = Path("data/app")
provenance = json.loads((root / "provenance.json").read_text())
for record in provenance["files"]:
    actual = hashlib.sha256(Path(record["path"]).read_bytes()).hexdigest()
    print(record["path"], actual == record["sha256"])
PY
```

The Reproduce page in the app does the same check at runtime and prints the result.
