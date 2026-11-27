# Evaluation report — hourly PM2.5 forecasting at Shadipur, Delhi (`site_113`)

**The final evaluation of the frozen candidate on the frozen test window.**
2023-09-01 → 2024-08-31 local (2023-08-31T18:30Z → 2024-08-31T18:30Z), read once through the
audited final-test mode, scored on the rows the model and every reference could score.

The machine-readable version of everything below is `reports/final/final_evaluation.json`; the
report that produced it is `reports/final/final_evaluation.md`; the list fixed before the
window was opened is `reports/final/preregistration.json`.

---

## 1. Protocol

| | |
|---|---|
| Station | CPCB Shadipur, Delhi (`site_113`), India Air Quality Database via XKDR Forum (CC BY 4.0) |
| Target | hourly PM2.5 (µg/m³), the value at origin + h |
| Horizons | 1–24 h, one model per horizon (strategy A, direct) |
| Candidate | `ridge`, tier **W1** (pollution history + reanalysis at or before the origin), long lags kept, **α = 10.0** in both horizon groups |
| Training period | every origin from 2015-01-01 whose target at that horizon lands strictly before the window — the 192 h purge rule, applied per horizon. 1,225,866 training rows over the 24 fits (50,715 at the tightest horizon, 52,056 at the loosest) |
| References | persistence, seasonal persistence (168 h back), climatology (the training period's own month × hour statistic) |
| Sensitivity arm | `hist_gradient_boosting` — reported, never a candidate |
| Diagnostics | the W0-vs-W1 tier replication and the W2 diagnostic inside its 11 h lead, both pre-registered and unconditional |
| Row set | identical rows for every arm: **159,299 (origin, horizon) pairs** over 24 horizons |

**Coverage of the window.** 8,480 of 8,784 hours observed (**96.539 %**); 350 local days with
at least 18 of 24 hours present. The 3.461 % missing is stated, not implied: the model is
scored only where the target was observed.

| season | grid hours | observed | % | days ≥ 18 h |
|---|---|---|---|---|
| winter | 2,184 | 2,140 | 98.0 | 89 |
| pre-monsoon | 2,208 | 2,153 | 97.5 | 90 |
| monsoon | 2,928 | 2,771 | 94.6 | 113 |
| post-monsoon | 1,464 | 1,416 | 96.7 | 58 |
| all | 8,784 | 8,480 | 96.5 | 350 |

**Pre-registration.** The model, tier, strategy, feature policy, parameters, references,
sensitivity arm, diagnostics, interval method and the full metric list were written down
*before* the first test-window row was read (`preregistration.json`, content sha256
`936268883265c392281b4897e25cff4c30e136b62daabb0fc4c2d286f857ce4e`). Nothing was tuned,
selected or re-fitted after a test number was seen.

**Run disclosure.** The pipeline was invoked on 2026-11-27 more than once: defects in the
artefact and report writers stopped earlier attempts *after* the evaluation but before any
table was written. No number from the frozen window was printed or inspected before the
pre-registered list was fixed, and no model, feature, parameter, arm or metric changed
between attempts. The report is the single evaluation those attempts produced.

---

## 2. The result

`ridge (A, tuned)` against persistence on identical rows, in µg/m³. Skill is defined in §2.1.

| horizon | rows | MAE | RMSE | bias | R² | skill |
|---|---|---|---|---|---|---|
| 1 | 6,846 | 20.58 | 37.10 | +1.06 | 0.847 | 0.608 |
| 3 | 6,714 | 34.47 | 58.33 | +2.59 | 0.624 | 0.478 |
| 6 | 6,677 | 39.66 | 63.52 | +2.79 | 0.545 | 0.535 |
| 12 | 6,617 | 41.27 | 64.39 | +5.14 | 0.543 | 0.503 |
| 23 | 6,590 | 42.21 | 63.58 | +6.39 | 0.552 | 0.225 |
| 24 | 6,586 | 42.71 | 64.47 | +6.49 | 0.545 | 0.305 |

* The model beats persistence on **MAE at all 24 horizons** (24/24), and it is the strongest
  arm in the table at every one.
* The thinnest margin is h = 23 (skill 0.225).
* Bias is positive at every horizon beyond h ≈ 5: the model **under-forecasts the peak**, and
  the bias grows with the horizon (+6.49 µg/m³ at h = 24). A user of this forecast should know
  that the episode tops are under-stated.
* The full 24-horizon curve, all four arms and both horizon groups are in
  `reports/final/final_evaluation.md` §3.

### 2.1 What "skill against persistence" means here, exactly

Two different persistence baselines appear in this project, and a reader who recomputes the
skill from the tables above will not land on the number in the table. That is not an
arithmetic slip; it is a definitional fact, and it is stated here rather than left to be
discovered.

* **The reported `skill_vs_persistence`** is `1 − MSE(model) / MSE(persistence)` where the
  persistence term is built from **the newest observation the model itself was allowed to
  see** — the value one hour before the origin, which is the model's freshest feature
  (`lag_1`). It asks: *given the information the model had, how much better is it than
  carrying that value forward?*
* **The persistence row in the tables** is the forecast an operator gets from the **origin
  hour's own value** — one hour fresher than anything the model saw. It is the stronger
  baseline of the two, and it is the one the MAE columns are compared against.

So the MAE comparison is the conservative one (the model is measured against a baseline with
an extra hour of information) and the skill column is the flattering one (it is measured
against a baseline built from the model's own newest feature). The two answers differ:

| horizon | model MAE | persistence MAE (the table's row) | skill as reported | skill against the table's persistence row |
|---|---|---|---|---|
| 1 | 20.58 | 21.93 | 0.608 | 0.135 |
| 3 | 34.47 | 41.55 | 0.478 | 0.336 |
| 6 | 39.66 | 55.50 | 0.535 | 0.503 |
| 12 | 41.27 | 57.13 | 0.503 | 0.494 |
| 23 | 42.21 | 49.64 | 0.225 | 0.304 |
| 24 | 42.71 | 47.97 | 0.305 | 0.238 |

Over the 24 horizons the reported skill sits on average **+0.031** above the value a reader
can compute from the table's persistence row, ranging from **+0.473** at h = 1 to **−0.119**
at h = 23. **The conclusion does not depend on which baseline is used**: the model beats the
persistence row on MAE at every horizon, and it beats it in both horizon groups.

### 2.2 The sensitivity arm

Gate 2 condition 2: every headline number is checked against `hist_gradient_boosting`. The
validation margin of +0.0075 skill **does not replicate as a clear win**:

| horizon | rows | candidate MAE | sensitivity MAE | difference | candidate skill | sensitivity skill |
|---|---|---|---|---|---|---|
| 1 | 6,950 | 20.58 | 22.44 | −1.86 | 0.607 | 0.535 |
| 3 | 6,883 | 34.51 | 35.03 | −0.52 | 0.479 | 0.449 |
| 6 | 6,865 | 39.53 | 38.73 | +0.80 | 0.533 | 0.543 |
| 12 | 6,840 | 41.12 | 40.38 | +0.74 | 0.515 | 0.505 |
| 24 | 6,821 | 42.41 | 42.27 | +0.14 | 0.318 | 0.304 |

A negative difference means the candidate is better. The two arms are inside the project's
own 1.0 µg/m³ tie band everywhere, they swap places between h = 3 and h = 6, and the
nomination stands as frozen: **ridge is nominated, and the boosting model is the arm any
conclusion should be checked against.**

---

## 3. The central question: what does weather add beyond pollution history?

The pre-registered replication of the validation-fold tier question on the frozen window,
with a block-bootstrap interval on the difference (24-hour blocks, 1,000 resamples, both
arms' errors recomputed inside every resample). `MAE(W0) − MAE(W1)`, positive means the
weather block helps.

| cut | rows | blocks | MAE gap | 95 % interval | contains zero |
|---|---|---|---|---|---|
| h = 12 | 6,840 | 360 | +0.233 | [−0.113, +0.590] | yes |
| h = 24 | 6,821 | 359 | +0.172 | [−0.334, +0.745] | yes |
| 1–24 h pooled | 164,290 | 361 | +0.239 | [−0.017, +0.489] | yes |
| winter, 1–24 h pooled | 44,491 | 91 | +0.403 | [−0.003, +0.821] | yes |
| W2 diagnostic inside its 11 h lead | 75,562 | 361 | +0.200 | [−0.081, +0.476] | yes |

**Every interval contains zero.** On the validation folds the weather block added
0.66 µg/m³ [0.27, 1.07] at h = 12 — an interval excluding zero — and 0.47 [−0.07, +1.02] at
h = 24. On the frozen window, on a complete winter, **that answer does not replicate**: even
over 44,491 winter rows the weather block's contribution is not separable from noise.

This is the project's most important negative result, and it is stated as a result rather
than as a caveat: **at day-ahead, the pollution-history block does essentially all of the
work, and the weather block cannot be shown to add anything beyond it.** The two studies
disagree about whether the weather contribution is real; the frozen window is the one that
was never used for a decision, so its answer is the one to quote. It is also a real
possibility that the validation-fold interval was simply too narrow (one winter, one fold).

The archived forecast inside its 11 h lead behaves the same way: +0.20 µg/m³
[−0.081, +0.476], containing zero.

---

## 4. Event skill: the 24-hour mean above 60 µg/m³

The label is the 24-hour mean of the actual series (India NAAQS, CPCB 18 Nov 2009); the
prediction averages the observed hours `t+h−23 … t` with the forecasts `t+1 … t+h` — the
window an operator could actually compute. All four arms are scored on the rows where all of
them can state a complete mean (3,949 rows).

| model | TP | FP | FN | TN | precision | recall | F1 | actual rate | predicted rate |
|---|---|---|---|---|---|---|---|---|---|
| ridge (A, tuned) | 2,947 | 199 | 88 | 715 | 0.937 | 0.971 | **0.954** | 0.769 | 0.797 |
| persistence | 2,750 | 138 | 285 | 776 | 0.952 | 0.906 | 0.929 | 0.769 | 0.731 |
| climatology | 2,788 | 140 | 247 | 774 | 0.952 | 0.919 | 0.935 | 0.769 | 0.741 |
| seasonal persistence | 2,849 | 275 | 186 | 639 | 0.912 | 0.939 | 0.925 | 0.769 | 0.791 |

**Exceedance days** — a local day whose own daily mean exceeds 60 µg/m³, counted from days
with at least 18 of 24 hours present: 231 evaluable days, 181 actual exceedance days; the
candidate predicts 183, precision 0.951, recall 0.961, F1 0.956.

The event metric is where the model earns its place: it is more willing than persistence to
call an exceedance (recall 0.971 against 0.906), at the cost of more false alarms (199
against 138). Both arms sit far above the 0.769 base rate.

---

## 5. Uncertainty: the conformal intervals on the test window

Calibrated on the last 90 days of each horizon's training period, with the fit seeing only
what precedes the calibration slice. The block method scores the maximum absolute residual
of each 24-hour block; the i.i.d. method scores individual hours. `gap` is empirical minus
nominal.

| level | method | group | nominal | coverage | width | gap |
|---|---|---|---|---|---|---|
| 0.80 | block | long (13–24 h) | 0.800 | 0.850 | 74.6 | +0.050 |
| 0.80 | block | short (1–12 h) | 0.800 | 0.872 | 72.8 | +0.072 |
| 0.80 | i.i.d. | long | 0.800 | 0.539 | 30.7 | −0.261 |
| 0.80 | i.i.d. | short | 0.800 | 0.592 | 30.3 | −0.208 |
| 0.90 | block | long | 0.900 | 0.907 | 95.3 | +0.007 |
| 0.90 | block | short | 0.900 | 0.929 | 96.1 | +0.029 |
| 0.90 | i.i.d. | long | 0.900 | 0.660 | 42.5 | −0.240 |
| 0.90 | i.i.d. | short | 0.900 | 0.706 | 41.6 | −0.194 |
| 0.95 | block | long | 0.950 | 0.962 | 146.0 | +0.012 |
| 0.95 | block | short | 0.950 | 0.963 | 134.4 | +0.013 |
| 0.95 | i.i.d. | long | 0.950 | 0.778 | 58.9 | −0.172 |
| 0.95 | i.i.d. | short | 0.950 | 0.803 | 55.5 | −0.147 |

* **The block method held its nominal level**: 6 of 6 level × group cells are at or above
  nominal within one point, and it is the only method that does.
* **The i.i.d. method missed badly in 6 of 6 cells** — the expected direction on a series
  with r(1) = 0.93, and the reason the block score was chosen.
* **One seasonal shortfall, stated rather than averaged away**: the block method covers 0.885
  at 90 % in winter (−1.5 points) and 0.796 at 80 % in winter (−0.4). Monsoon over-covers
  (0.954–0.985). A reader who needs the winter interval to hit its level should treat it as
  one to two points short.

---

## 6. Error analysis: where it fails

* **Season is the largest single fact about the error.** Winter MAE 48.65 µg/m³ against
  monsoon 21.84; post-monsoon 45.54, pre-monsoon 45.95. Winter sits on **43,666 rows of a
  complete winter** — the validation folds' winter estimate was 50.34 µg/m³ from a *single
  fold*, and the gap between the two is the honest measure of how much that fold was worth.
* **The peak is under-forecast.** Above 80 µg/m³ the model's bias is positive and grows
  with the horizon (+6.49 µg/m³ at h = 24 overall).
* **The stale-history limitation.** Listwise deletion through the 168-hour windows means a
  scored row has a complete previous week: at h = 24, 8,167 window rows had an observed
  target, the model scored 6,821 and **declined 1,346 (16.48 %)** because a lag or a trailing
  window was missing. Among the scored rows, `hours_since_observation` is zero for 100.00 %
  and `missing_flag` is one for 0.00 % — the missingness columns cannot vary where the model
  is allowed to score. **The shipped model declines stale rows; it does not impute.** A
  production system must make the same choice explicitly: serve a forecast only when the
  previous week is complete, and say so in the interface when it cannot.

---

## 7. The model artefact

`data/app/final_model.json` — 91,292 bytes, 24 horizons, committed under the directory the
app reads. JSON, not a pickle: per horizon it carries the ordered feature names, the
standardiser's mean and scale, the ridge coefficients and the intercept, plus the training
row count, the parameters, the tier, the feature policy, the training window, the purge rule
and the configuration digest. A reader can reproduce a forecast with a calculator.

* **Content checksum** (the canonical JSON of the payload excluding the checksum field
  itself, which is what `airquality.final.load_artifact` verifies):
  `ec6ec5ab988e4599e625bf918db889841e28bafdc8516775a55707fac2ffa91f`.
* **File checksum** (SHA-256 of the bytes on disk, which necessarily differ because the file
  contains its own checksum):
  `2603b784aabd8ce54da92b87a8dbc4d9acd368ed233b82aaca4acd6d3e23d564`.
* `airquality.final.load_artifact()` refuses to load a file whose checksum does not match;
  `airquality.final.artifact_predict(entry, design)` evaluates one horizon without
  scikit-learn.

The artefact was reproduced independently from the training period alone: a refit on
pre-window rows only returns the same coefficients, the same standardiser and the same
training-row counts, to the last bit.

---

## 8. What would change the conclusion

* **A different year.** The window is one year at one station. The validation folds and the
  test window disagree about the weather block (§3); a third year would say more than
  either.
* **The boosting arm.** The two models are inside the tie band everywhere. A different tie
  tolerance, or a different tie-break rule, changes which one is called the winner.
* **A model with interactions.** The W3 oracle — knowing the future weather — was worth at
  most 0.27 µg/m³ on the validation folds and was *worse* at h = 24. That bounds what a
  weather-only fix could buy for a linear model, not for every model.
* **The season mix.** Winter MAE is 2.2× the monsoon MAE. A service that serves only the
  clean months would look considerably better than this report does.

---

## 9. Not claimed

* That these numbers generalise beyond this station, this window or this year.
* That the model is fit for a health warning: it is a research demonstration at one
  monitoring station, and the bias under-forecasts the peaks.
* That the interval coverage transfers to a live feed whose staleness differs from this
  record's.
* That the tie between the candidate and the boosting arm has been resolved.
* The data are published as received from the monitoring networks and are not validated by
  XKDR for regulatory, legal or health decisions.

---

*Licence: code MIT; the committed data CC BY 4.0 with attribution in
`docs/data_sources.md`.*
