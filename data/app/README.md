# `data/app/` — artefacts committed for the app (P8)

Small, derived, CC BY 4.0-compatible files the Streamlit app reads so it can run without a
key or a network: a bounded slice of predictions, metrics, and figure data — a few MB at most.

Every committed file here derives from the India Air Quality Database, XKDR Forum, and carries
the attribution in `docs/data_sources.md`. No raw data, no Vonter-derived artefact, nothing
large.

## `final_model.json` — the frozen Gate 2 model (P7)

The nominated ridge (strategy A, tier W1, long lags kept, α = 10.0 from the P6 search),
fitted on everything before the frozen test window with the per-horizon purge rule. It is
JSON — not a pickle — so it can be read, diffed and audited: per horizon it carries the
ordered feature names, the standardiser's mean and scale, the ridge coefficients, the
intercept, the training-row count and the tuned parameters, plus the feature plan, the
training window, the purge rule and the configuration digest.

* **Load and verify**: `airquality.final.load_artifact()` reads this file and refuses to
  load it if its SHA-256 does not match the value stored inside it.
* **Predict**: `airquality.final.artifact_predict(entry, design)` evaluates one horizon
  from that entry — standardise, multiply by the coefficients, add the intercept. No
  scikit-learn is needed at inference time.
* **Checksum**: two hashes, because they answer two different questions. The **content
  checksum** is the canonical JSON of the payload excluding the checksum field itself — that is
  the value stored inside the file, the value `load_artifact()` verifies, and the value
  printed in `reports/final/final_evaluation.md` §10
  (`ec6ec5ab988e4599e625bf918db889841e28bafdc8516775a55707fac2ffa91f`). The **file
  checksum** is the SHA-256 of the bytes on disk
  (`2603b784aabd8ce54da92b87a8dbc4d9acd368ed233b82aaca4acd6d3e23d564`); it necessarily
  differs, because the file contains its own checksum. A refit produces a new pair, so a
  stale copy is detectable rather than silent.
* **Stale history**: the model declines a row whose 168-hour history is incomplete. A
  caller must serve a forecast only when the previous week is complete, and say so when it
  cannot — nothing here imputes a lag.
