"""The words the app says, in one place.

A reviewer checks some of these strings *verbatim* (P8 §1.2, §7.3), and a string that
matters is a string that should not be retyped in three pages. Everything here is
either a quotation from the data source, a number copied from a committed report with
its source named, or a statement of a decision the project made.
"""

from __future__ import annotations

#: The seven pages, in order. Page names may be reworded (P8 §3); the count may not.
PAGES = (
    "Overview",
    "Forecast",
    "Evaluation",
    "Weather value",
    "Architecture",
    "Data and limits",
    "Reproduce",
)

#: P8 §1.2 limitation 1. The demonstration origin -- the newest hour whose previous week
#: the archive completes -- in both clocks the reader might use.
LAST_OBSERVATION_UTC = "2026-11-08 13:30 UTC"
LAST_OBSERVATION_IST = "2026-11-08 19:00 IST"

STALE_BANNER = (
    f"**Demonstration on archived data.** The archive's edge is "
    f"{LAST_OBSERVATION_UTC} ({LAST_OBSERVATION_IST}): the newest hour at this station "
    "whose previous 168 hours are complete, which is as far forward as a forecast can "
    "start. Nothing here is a live forecast, and the app has made no request to any API."
)

STALE_CAPTION = (
    f"Archived demonstration. Demonstration origin {LAST_OBSERVATION_UTC} "
    f"({LAST_OBSERVATION_IST}), the archive's edge; no live data, no API call."
)

#: One plain sentence per CPCB 24-hour PM2.5 band. These describe where the reading sits
#: on the scale; they are not the CPCB's health descriptors and are not advice.
BAND_DESCRIPTIONS = {
    "Good": "Under 30 µg/m³ for the day: the CPCB's lowest band.",
    "Satisfactory": "Between 30 and 60 µg/m³ for the day: the second of the six bands.",
    "Moderate": "Between 60 and 90 µg/m³ for the day: the middle band.",
    "Poor": "Between 90 and 120 µg/m³ for the day: the fourth band.",
    "Very Poor": "Between 120 and 250 µg/m³ for the day: the fifth band.",
    "Severe": "Above 250 µg/m³ for the day: the CPCB's highest band.",
}


def reliability_sentence(
    mae: float, persistence_mae: float, bias_at_24: float, window: str = ""
) -> str:
    """The Forecast page's one-line reliability statement, from the committed numbers.

    Called with the h = 12 MAE, the h = 12 persistence MAE and the h = 24 bias, all read
    from ``reports/final/final_evaluation.json``. Bias is the mean of observed minus
    predicted, so a positive value means the forecast is low on average over all hours.
    It is not a peak measure; the sentence says so explicitly.

    ``window`` names the window those numbers belong to. The Forecast page shows a
    forecast from a different period, so the sentence says which period it is talking
    about rather than letting "41.27 µg/m³ off" be read as a claim about the forecast
    above it.
    """
    lead = f"On the frozen window {window}, " if window else ""
    return (
        f"{lead}at h = 12 the model was {mae:.2f} µg/m³ off on average, against persistence's "
        f"{persistence_mae:.2f}. At h = 24 its mean bias is {bias_at_24:+.2f} µg/m³, defined "
        "as observed minus predicted, so a positive value means the forecast is low on "
        "average over all hours. That is not a peak measure: peak episodes are not "
        "separately evaluated and the model can miss them by a wide margin (see the "
        "scored-hour note under the forecast chart)."
    )

#: P8 §1.2 limitation 3, verbatim. This is the sentence the gate quotes.
NO_WARRANTY = (
    "The data is provided as is, published as received from the monitoring networks, "
    "which themselves label readings preliminary and not fully validated, and it has "
    "not been validated by XKDR for regulatory, legal or health decisions."
)

ATTRIBUTION_XKDR = (
    "India Air Quality Database, XKDR Forum, together with the sources, the Central "
    "Pollution Control Board's Continuous Ambient Air Quality Monitoring network and "
    "the US Department of State via AirNow. Licensed CC BY 4.0."
)
ATTRIBUTION_OPEN_METEO = (
    "Open-Meteo.com (ERA5 reanalysis and archived forecasts). Licensed CC BY 4.0."
)
XKDR_URL = "https://airquality.xkdr.org"
OPEN_METEO_URL = "https://open-meteo.com/"

WHAT_IT_IS = (
    "One station, one city, one pollutant, one question: how much of tomorrow's PM2.5 at "
    "Shadipur, Delhi can be forecast from pollution history alone, and what does a weather "
    "forecast add on top of it? The answer is a fitted model, a single evaluation on a "
    "frozen twelve-month window it never saw, and this app."
)

WHAT_IT_IS_NOT = (
    "It is not a live service, not an air-quality index, not a regulatory tool and not "
    "advice. It is one station's history replayed through a model that was fitted in 2023 "
    "and evaluated once on 2023-09-01 to 2024-08-31."
)

#: P8 §1.2 limitation 2, in plain words.
TWO_PERIODS = (
    "The app's forecast starts at the archive's edge (2026-11-08). The evaluation window "
    "ends 2024-08-31. **A forecast shown in this app is not a test-set forecast, and its "
    "accuracy is not a test-set metric.** The app's period is outside the window the model "
    "was evaluated on, so nothing on the Forecast page has a measured error."
)

EVALUATION_PERIOD = (
    "2023-09-01 to 2024-08-31 (local dates), the frozen window: 8,784 hours, of which "
    "8,480 were observed (96.539 %) and 350 days are usable at 18 hours or more."
)

#: P8 §1.2 limitation 4, with the numbers the report published.
DECLINE_RULE = (
    "The model is listwise-deletion: if any feature column is missing there is no "
    "prediction. In practice that means the previous 168 hours must be observed. In the "
    "frozen window at h = 24, 1,346 of 8,167 rows with an observed target (16.48 %) were "
    "declined for exactly this reason; none was imputed and none was scored. The app "
    "declines the same way and says which column is missing."
)

NO_HEALTH_ADVICE = (
    "Nothing in this app is health, regulatory or safety advice. It must not be used to "
    "decide whether to go outside, whether to close a school, whether to issue an advisory, "
    "or whether an air-quality limit has been met. It answers a modelling question on "
    "archived data and nothing else."
)

#: P8 §1.1's headline, in the numbers the committed report carries. The Overview page
#: quotes these; `tests/test_app.py` recomputes each from the JSON.
HEADLINE_TEXT = (
    "The model beats persistence on MAE at **24 of 24** horizons. At h = 12 it is "
    "**41.27 µg/m³ against 57.13** (skill 0.503 against the lag-1 reference, bias +5.14, "
    "R² 0.543, 6,617 rows); at h = 24, **42.71 against 47.97** (skill 0.305, bias +6.49, "
    "R² 0.545, 6,586 rows). The 24-hour-mean exceedance at h = 24 reaches **F1 0.954** on "
    "3,949 rows, with 183 exceedance days predicted against 181 observed over 231 days."
)

WEATHER_ANSWER = (
    "**Pollution history is the binding constraint, and on the frozen window the weather "
    "block cannot be shown to add anything beyond it.** Every block-bootstrap interval on "
    "the W0-vs-W1 MAE difference contains zero: h = 12 +0.233 [−0.113, +0.590], h = 24 "
    "+0.172 [−0.334, +0.745], pooled over 1-24 h +0.239 [−0.017, +0.489], winter +0.403 "
    "[−0.003, +0.821]. On the validation folds the observed-weather block *did* add "
    "0.66 µg/m³ [0.27, 1.07] at h = 12, so the honest statement is the one above, not "
    "\"weather helps\" and not \"weather does nothing\"."
)

WEATHER_ANSWER_SHORT = (
    "On the frozen window, weather adds nothing that can be distinguished from zero. On "
    "the validation folds it added about two-thirds of a microgram. Pollution history is "
    "the binding constraint."
)

#: The validation-fold tier result, copied from reports/benchmarks/p6_ablation.json
#: (`tier_intervals`). Two rows, because these are the two the gate quotes.
P6_TIER_INTERVALS = (
    {
        "horizon": 12,
        "comparison": "W1 over W0",
        "row": "h = 12",
        "mae_gap": 0.6642340804653841,
        "low": 0.2660925566327711,
        "high": 1.0670777906700288,
        "includes_zero": False,
        "rows": 6804,
    },
    {
        "horizon": 7,
        "comparison": "W2-diagnostic over W1, inside the 11 h lead",
        "row": "h = 7",
        "mae_gap": 0.5185767360198668,
        "low": 0.11993664056498031,
        "high": 0.8980809657668998,
        "includes_zero": False,
        "rows": 6797,
    },
)
P6_SOURCE = "reports/benchmarks/p6_ablation.json"

#: The definitions the Evaluation page prints, so a number cannot be read as another kind
#: of number. Each is the report's own wording, shortened.
DEFINITIONS = (
    (
        "MAE",
        "Mean absolute error in µg/m³: the average of |observed − predicted| on the rows "
        "stated. The rows are those every arm in the table scored.",
    ),
    (
        "skill_vs_persistence",
        "1 − MSE(model) / MSE(persistence), with persistence built from lag_1 — the value "
        "one hour before the origin, the newest observation the model was allowed to see.",
    ),
    (
        "persistence row",
        "The forecast an operator gets by carrying the origin hour's own value forward. "
        "It is one hour fresher than anything the model saw, so comparing MAE against it "
        "is the conservative comparison.",
    ),
    (
        "exceedance (event)",
        "The 24-hour mean above 60 µg/m³ (India NAAQS, CPCB 2009). Precision, recall and "
        "F1 come from the confusion counts in the same table.",
    ),
    (
        "exceedance day",
        "A local day whose own daily mean exceeds the threshold, counted only from days "
        "with at least 18 of 24 hours present.",
    ),
    (
        "conformal coverage",
        "The share of observed targets inside the interval. Block conformal calibrates on "
        "24-hour block maxima of the absolute residual; i.i.d. split conformal calibrates "
        "on individual hours and is the contrast case, not a fallback.",
    ),
)

#: Decisions this phase made, stated where a reader will look for them.
DECISIONS = (
    (
        "The demonstration origin is the archive's edge, not the evaluation's end.",
        "The archive runs to 2026-11-08; the newest hour whose previous 168 hours are "
        "complete is 2026-11-08 13:30 UTC, and that is the origin. Forecasting from it is "
        "the only honest demonstration of a *model* rather than of a replay, and the app "
        "says on every page that the period is outside the evaluated window. The record "
        "runs on for a few hours past it, but not contiguously enough to serve.",
    ),
    (
        "The reanalysis was extended to the archive's edge, so no weather hour is filled.",
        "The local ERA5 layer originally ended 2025-08-31 23:00 UTC, one day short of the "
        "old demonstration origin, and the demo inputs filled that day from the Open-Meteo "
        "archive. The reanalysis now runs to 2026-11-08 23:00 UTC, past the origin, so "
        "every weather hour the demonstration needs is read from the local layer. The "
        "sidecar still records how many hours came from each source, and today that fill "
        "is zero.",
    ),
    (
        "A linear model has no non-negativity constraint.",
        "The served model is a ridge with no non-negativity constraint, so a forecast can "
        "be negative in principle. At the current demo origin no prediction is negative. "
        "If a horizon ever is, the chart is clipped at zero only for display, its caption "
        "and the lowest-hours card name the horizon and say the value is impossible, and the "
        "raw output stays in `prediction_ug_m3`. It is a property of the linear family, not "
        "of the evaluation, which is scored in µg/m³ with no constraint either.",
    ),
    (
        "The evaluation slice reproduces the report's shared-row table, not the model's "
        "scored set.",
        "P7 scores every arm on the rows all of them could score, so the h = 12 table is "
        "6,617 rows rather than the 6,840 the model alone could serve. The slice uses the "
        "table's rows, so the chart beside the table agrees with it.",
    ),
    (
        "The slice is a display sample, and the app says so.",
        "It carries h = 12 and h = 24 only. The full 24-horizon evaluation lives in "
        "reports/final/final_evaluation.json, which the app reads directly.",
    ),
)
