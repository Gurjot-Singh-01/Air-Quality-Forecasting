-- 05_weather_join_coverage.sql
-- Question: for the training period, what share of air hours have a matching
--           weather hour -- computed on the UTC index, which is the whole point?
--
-- Run, from the project root:
--     python -m airquality audit-sql
--   or directly:
--     duckdb -c ".read 'sql/05_weather_join_coverage.sql'"
--
-- Why this is not a one-liner
-- ---------------------------
-- `collected_at` is a naive IST wall clock and the weather `time` is UTC, so there
-- are three different joins, and only the third is correct:
--
--   naive_clock_matches  the raw IST label matched against the UTC clock label.
--                        It finds a partner for almost every hour and every one of
--                        those partners is the wrong hour (5.5 h out). This is the
--                        tempting join, and the reason the project converts first.
--
--   exact_utc_matches    correct conversion (IST + 5:30), then matched on the exact
--                        instant. Zero: an IST hour lands on :30 UTC and the
--                        weather grid is on :00 UTC, so the instants never meet.
--
--   mapped_matches       the documented mapping: shift to UTC, then take the whole
--                        UTC hour containing the air hour's midpoint (:30 -> the
--                        next :00). 17:00 IST -> 11:30 UTC -> weather hour 12:00.
--                        This is `clean.map_air_to_weather_hour`, and P4 must use it.
--
-- The training period is everything strictly before the first test hour, which is
-- 2023-08-31 18:30 UTC = 2023-09-01 00:00 IST. No test-window value is read here.

WITH air AS (
    SELECT DISTINCT collected_at
    FROM read_parquet('data/raw/xkdr/site_113/PM2.5/*/*.parquet')
    WHERE collected_at < TIMESTAMP '2023-09-01 00:00:00'   -- local IST boundary
),
weather AS (
    -- The weather column is TIMESTAMP WITH TIME ZONE. Convert it to a naive UTC
    -- stamp explicitly, otherwise DuckDB compares a naive timestamp against a
    -- TIMESTAMPTZ in the session timezone and the join becomes an accident of
    -- where the query happens to run.
    SELECT DISTINCT (time AT TIME ZONE 'UTC') AS utc_hour
    FROM read_parquet('data/raw/openmeteo/reanalysis/*.parquet')
    WHERE (time AT TIME ZONE 'UTC') < TIMESTAMP '2023-08-31 18:30:00'  -- boundary in UTC
),
evaluated AS (
    -- IST is UTC + 5:30, so the UTC instant is the local label MINUS 5:30.
    -- Subtracting the offset is the whole conversion; getting the sign wrong
    -- shifts every hour by eleven hours and is invisible in a join that "works".
    SELECT a.collected_at,
           a.collected_at - INTERVAL 5 HOUR - INTERVAL 30 MINUTE AS utc_instant,
           date_trunc('hour',
                      a.collected_at - INTERVAL 5 HOUR - INTERVAL 30 MINUTE + INTERVAL 30 MINUTE)
               AS mapped_weather_hour
    FROM air AS a
)
SELECT count(*) AS air_hours,
       count(*) FILTER (WHERE e.collected_at IN (SELECT utc_hour FROM weather))
           AS naive_clock_matches,
       count(*) FILTER (WHERE e.utc_instant IN (SELECT utc_hour FROM weather))
           AS exact_utc_matches,
       count(*) FILTER (WHERE e.mapped_weather_hour IN (SELECT utc_hour FROM weather))
           AS mapped_matches,
       round(100.0 * count(*) FILTER (WHERE e.mapped_weather_hour IN (SELECT utc_hour FROM weather))
             / count(*), 2) AS mapped_pct
FROM evaluated AS e;
