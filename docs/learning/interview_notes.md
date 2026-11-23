# Interview notes (running)

Short, spoken-length answers to the questions this project is likely to attract. Updated as
the project earns the answers; nothing here should run ahead of what the code does.

## Why this data source?

Two public copies of the same CPCB feed: XKDR (CC BY 4.0, tidy long table, 2009 onwards) and
Vonter (ODbL share-alike, 15-minute, with station meteorology). I chose XKDR as primary because
CC BY lets me commit derived samples and publish results without licensing the repository
around the data. Vonter stays as an independent cross-check and as the only source of on-site
meteorology.

## Why this station?

Delhi Shadipur: longest record of the shortlist, ~97% hourly coverage in 2024, a full winter,
and a p95 of 320 µg/m³ — so exceedance metrics are informative rather than degenerate.

## Why this split?

Chronological with a purge gap of max lag plus max horizon (192 hours). Random splits leak
because adjacent hours are nearly the same observation. The test window is frozen,
2023-09-01 → 2024-08-31, and is evaluated once. It is not the most recent twelve months:
January–March 2025 are empty at every station in the public archive, so the newer window
would have had no winter — no Delhi pollution peak — and would have understated the error.
The excluded period is documented, not hidden.

## What leakage are you guarding against?

- Features built only from data at or before the origin.
- The 192-hour purge gap between training and test.
- W2 weather must be an archived forecast with an explicit model — the API default is
  byte-identical to the reanalysis.
- W3 (future observed weather) is disabled in configuration, not just discouraged.
- No re-running the test set after tuning.

## What would you do differently?

- Start with the coverage audit before anything else; it changed the test window and could
  have changed the station.
- Assume every 200 response is a lie until its row count is checked.
- Write the licence record before the first download, not after the first commit.

## Still to earn (P2 onwards)

- How much skill weather actually adds, and on which horizons.
- Whether the 24-hour exceedance event is predictable at all, given its base rate.
- Why the chosen model beats the baselines — with a bootstrap, not a story.
