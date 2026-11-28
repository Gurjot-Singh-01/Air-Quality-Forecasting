"""P8: the Streamlit app, and the logic behind it.

The split is deliberate. ``app/streamlit_app.py`` is the file Streamlit runs and it
does almost nothing: it registers seven pages and runs them. **Everything the app
knows lives here**, as functions that take a configuration and a frame and return a
frame or a string, so the arithmetic can be tested offline without a browser, a
network or the ``data/`` layers.

Modules
-------
``content``
    The words: licences, the no-warranty sentence, the limitations, the page titles.
    Text that a reviewer checks verbatim belongs in one file, not scattered through
    widget code.
``data``
    Reading the committed artefacts under ``data/app/`` and the published evaluation
    JSON, with both checksums re-verified on load.
``forecast``
    The inference contract: build the design row with the project's own feature
    builder, predict with the frozen artefact's own numbers, and decline -- visibly --
    when the previous week is not complete.
``tables``
    The evaluation tables, read from the committed JSON. The app never recomputes a
    metric from the frozen window; it formats published numbers.
``architecture``
    The pipeline diagram, as data plus two renderings of it.
``artefacts``
    The build step that produced ``data/app/``: a bounded demo input, a bounded
    evaluation slice and a provenance sidecar.
``pages``
    The seven pages, as Streamlit render functions that call the modules above.

The one rule that shaped all of it: **the app serves exactly the model that was
evaluated**. It loads ``data/app/final_model.json``, refuses a copy whose SHA-256 does
not match, and computes ``((x - mean) / scale) @ coef + intercept``. No scikit-learn at
inference time, no re-fit, no hand-rolled feature row.
"""

from __future__ import annotations

from airquality import final
from airquality.config import load_config

#: The one phase number this package reports.
PHASE = "P8"

#: The artifact reader is the project's, not a copy of it: a second implementation of
#: a checksum check is a second thing that can drift.
ARTIFACT_LOADER = final.load_artifact
ARTIFACT_PREDICT = final.artifact_predict

__all__ = [
    "ARTIFACT_LOADER",
    "ARTIFACT_PREDICT",
    "PHASE",
    "load_config",
]
