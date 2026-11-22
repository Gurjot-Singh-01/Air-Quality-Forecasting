# Evaluation report (stub — written in P6 and finalised in P7)

Structure the report will follow. No numbers exist yet, and none will be written here before
they are produced by a real run.

1. **Protocol.** Chronological splits, purge gap, walk-forward folds, one frozen test window.
2. **Baselines.** Persistence, seasonal hour-of-day mean, last-24-hour linear extrapolation.
3. **Main result.** Per-horizon MAE/RMSE and skill against persistence for horizons 1, 3, 6,
   12, 24 (and the full 1–24 curve).
4. **The central question.** W0 vs W1 vs W2, on the common period, with the effective lead of
   the archived forecast stated. W3 appears once, labelled as an oracle.
5. **Event skill.** 24-hour-mean exceedance of 60 µg/m³: precision, recall, and the base rate
   it must beat.
6. **Uncertainty.** Empirical conformal coverage per horizon and per season, including where
   coverage fails.
7. **Error analysis.** Worst hours, winter vs monsoon, and what the model misses.
8. **What would change the conclusion.** Block-bootstrap differences and the honest answer
   when two models are indistinguishable.
