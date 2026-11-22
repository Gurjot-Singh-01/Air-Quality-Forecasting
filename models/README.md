# `models/` — trained artefacts (git-ignored)

`*.joblib` and `*.pkl` are ignored: models are regenerable from the pipeline plus the pinned
environment. What *is* committed, from P7 onwards, is the record of what was trained — the
final test metrics, the split checksum and a scan of the hyper-parameters — so a reader can
check the claim without downloading a binary.
