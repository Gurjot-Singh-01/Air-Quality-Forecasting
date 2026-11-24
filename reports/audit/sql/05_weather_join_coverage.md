# 05 weather join coverage

**Question.** For the training period, what share of air hours have a matching weather hour -- computed on the UTC index, which is the whole point?

* Query: `sql/05_weather_join_coverage.sql` (committed; the output below is its last run).
* Reproduce: `duckdb -c ".read 'sql/05_weather_join_coverage.sql'"` from the project root, or `python -m airquality audit-sql`.
* Rows returned: 1

| air_hours | naive_clock_matches | exact_utc_matches | mapped_matches | mapped_pct |
|---|---|---|---|---|
| 67158 | 67153 | 0 | 67158 | 100.00 |
