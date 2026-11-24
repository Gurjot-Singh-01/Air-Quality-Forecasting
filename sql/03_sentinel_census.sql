-- 03_sentinel_census.sql
-- Question: which station-years contain instrument-ceiling values (>= 999.0
--           ug/m3), how many, and on which dates?
--
-- Run, from the project root:
--     python -m airquality audit-sql
--   or directly:
--     duckdb -c ".read 'sql/03_sentinel_census.sql'"
--
-- Notes:
--   * 999.99 is a CPCB saturation code, not a measurement. It is counted here and
--     flagged in the cleaned layer; it is never deleted or capped, because Delhi's
--     real p95 is ~320 ug/m3 and a blanket "above 500 is impossible" rule would
--     throw away genuine data.
--   * The threshold 999.0 matches `qc.sentinel_min` in configs/config.yaml. 997.51
--     is a real reading at site_115, which is why the cut is not "near 1000".
--   * Dates are local (IST) calendar dates from the raw naive stamp.

SELECT station_id,
       date_part('year', collected_at)::INTEGER AS year,
       count(*) AS sentinel_rows,
       min(collected_at) AS first_flagged,
       max(collected_at) AS last_flagged,
       string_agg(DISTINCT strftime(collected_at, '%Y-%m-%d'), ', ' ORDER BY strftime(collected_at, '%Y-%m-%d'))
           AS affected_dates
FROM read_parquet('data/raw/xkdr/*/PM2.5/*/*.parquet')
WHERE value >= 999.0
GROUP BY station_id, year
ORDER BY station_id, year;
