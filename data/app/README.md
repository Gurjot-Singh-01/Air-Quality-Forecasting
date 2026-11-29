# `data/app/` — the artefacts the app reads (P8)

Everything here is small, derived, committed and **CC BY 4.0**. The app reads these files
and `reports/final/final_evaluation.json`; it reads no `data/raw`, `data/interim` or
`data/processed` file, calls no API and needs no key.

**The four data files total 453,890 bytes** of a 5,242,880-byte (5 MB) budget; the whole
directory, this README included, is 469,926 bytes (459 KB). That closes the 5 MB open
condition from the first gate. `provenance.json` records the directory total as measured when it was
written, and the app's Reproduce page measures it again at runtime.

| File | Bytes | Rows | SHA-256 |
|---|---|---|---|
| `final_model.json` | 91,292 | 24 entries | `2603b784aabd8ce54da92b87a8dbc4d9acd368ed233b82aaca4acd6d3e23d564` |
| `demo_inputs.parquet` | 15,113 | 4,050 | `e77bac809bcc1be256477363dde3c0b2ece9db557039ee79f4a40530a9d82164` |
| `evaluation_slice.parquet` | 338,443 | 13,203 | `df1801ec6ac866eebe0a737edfd519f26fe7a72e42f0f2ea0d098a5d942c28e4` |
| `delhi_stations.parquet` | 9,042 | 87 | `657cd41333c0156eca03e4f3a26de833df9981f7319400a52c59e2f8669b5138` |
| `provenance.json` | — | 4 entries | (the sidecar; it carries the hashes above) |

`provenance.json` is the licence record: one entry per committed **data** file, with its
sources, licence, retrieval date, selection rule, row count and SHA-256. §5's rule is that
no committed data file may exist without one.

Everything is rebuilt by:

```bash
python -m airquality app-data              # the model slice, the demo inputs, the sidecar
python scripts/collect_station_map.py      # the station map: one XKDR request per station
```

`app-data` needs the interim layer and makes **no** network request: the reanalysis now
covers every weather hour the demo needs (see `demo_inputs.parquet` below). The collector
needs the XKDR key in `.env` and makes one request per station in the Delhi box, 87 of them
on 2026-11-29, plus one probe to find the archive's newest month; it rewrites its own
provenance entry. Neither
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

* **337 air hours**, `2026-10-25 13:30 UTC` → `2026-11-08 13:30 UTC`: the origin (the
  newest hour whose previous week the archive completes), the **168 hours** the lags and
  windows reach back over, and six further days of padding so the seven-day origin selector
  never runs out of input inside the file. Each hour carries `pm25` and the five QC flags
  the builder reads (`is_missing`, `is_sentinel`, `is_stuck`, `is_out_of_range`,
  `is_imputed`).
* **337 weather hours**, the W1 reanalysis at or before each of those origin hours. **All
  337 come from the local interim reanalysis layer; none needed filling from the
  archive**, because the reanalysis now runs to 2026-11-08 23:00 UTC. `provenance.json`
  records the fill as zero; the note keeps the endpoint and query fields it would use if a
  future collection ever fell short again.
* **One `origin` row**: `2026-11-08T13:30:00+00:00`, so the file alone carries the origin.
  The origin hour is itself a gap in the record — the model needs the previous 168 hours,
  which are complete, so it serves with `hours_since_observation` = 1. The newest observed
  reading inside the file is `2026-11-08 12:30 UTC`, 175.58 µg/m³ (Very Poor).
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

## `delhi_stations.parquet` — the Delhi station map (M2b, refreshed in M3)

One row per station inside the Delhi box (lat 28.4-28.9, lon 76.8-77.6) of the refreshed
`data/raw/xkdr/stations.json` (647 stations, 87 in the box), with that station's newest
PM2.5 reading in **the archive's newest month with rows** and the CPCB band it falls in:
`station_id`, `station_name`, `latitude`, `longitude`, `value_ug_m3`, `observed_utc`,
`band_label`, `band_colour`. The month is **discovered, not typed**: the collector probes
back from the current month with site_113 until a month returns rows, then asks every
station in the box for that one month. On 2026-11-29 that month was 2026-11 and 87 of 87
stations returned a reading — none skipped — with readings from 2026-11-08 14:30 to
2026-11-23 01:00 UTC. The band label and colour are computed from the value by
`airquality.app.bands`, and the app recomputes them on load and refuses the file if a
stored band disagrees.

The month is the severe episode of 2026-11-08 (Delhi's post-Diwali smog): Good 1,
Satisfactory 0, Moderate 2, Poor 0, Very Poor 8, Severe 76. site_113 reads 756.75 µg/m³
(Severe) at 2026-11-08 16:30 UTC, while the app's forecast starts at 13:30 UTC from
175.58 µg/m³ at 12:30 — the map is each station's newest reading in the archive's newest
month, the forecast starts at the newest hour whose previous week is complete, and the
Forecast page states both rather than letting them argue. The map draws no basemap: a tile
service would be a runtime request to another host, and the app makes none.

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
