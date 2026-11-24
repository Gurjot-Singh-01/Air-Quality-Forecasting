-- 01_coverage_by_year.sql
-- Question: for every station-year in the raw PM2.5 layer, how many hours are
--           actually present, and what fraction of that year is covered?
--
-- Run, from the project root:
--     python -m airquality audit-sql
--   or directly:
--     duckdb -c ".read 'sql/01_coverage_by_year.sql'"
--
-- Notes:
--   * `collected_at` is a naive IST wall clock, exactly as XKDR publishes it.
--     Coverage is a count of hours present, so no conversion is needed, and the
--     year is the local (IST) year the station reported.
--   * `hours_in_year` is computed from the calendar, so a leap year is 8,784 and
--     the other years 8,760. Matching that against `count(DISTINCT collected_at)`
--     is what makes "coverage" a property of the data rather than of a row count.

WITH observations AS (
    SELECT station_id,
           date_part('year', collected_at)::INTEGER AS year,
           count(DISTINCT collected_at) AS observed_hours
    FROM read_parquet('data/raw/xkdr/*/PM2.5/*/*.parquet')
    GROUP BY 1, 2
),
calendar AS (
    SELECT DISTINCT year,
           date_diff('hour', make_date(year, 1, 1), make_date(year + 1, 1, 1)) AS hours_in_year
    FROM observations
)
SELECT o.station_id,
       o.year,
       o.observed_hours,
       c.hours_in_year,
       round(100.0 * o.observed_hours / c.hours_in_year, 2) AS coverage_pct
FROM observations AS o
JOIN calendar AS c USING (year)
ORDER BY o.station_id, o.year;
