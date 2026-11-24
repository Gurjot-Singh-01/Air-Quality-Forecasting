-- 02_gap_catalogue.sql
-- Question: where are the gaps in each station's hourly record, and how long is
--           the longest one in each station-year?
--
-- Run, from the project root:
--     python -m airquality audit-sql
--   or directly:
--     duckdb -c ".read 'sql/02_gap_catalogue.sql'"
--
-- Method: build the complete hourly grid between each station's first and last
-- observation with `generate_series`, anti-join the observations to find the hours
-- that were never reported, then use the gaps-and-islands trick to turn those
-- hours into runs. `hour - row_number() * INTERVAL 1 HOUR` is constant inside an
-- unbroken run of missing hours, which is what makes one group per gap.
--
-- A station-year here means the year in which the gap *starts* (a gap that crosses
-- New Year is counted once, under the earlier year), and the grid stops at the
-- station's own last reading, so the empty tail after a station goes dark is not
-- reported as a gap.

WITH observations AS (
    SELECT DISTINCT station_id, collected_at
    FROM read_parquet('data/raw/xkdr/*/PM2.5/*/*.parquet')
),
bounds AS (
    SELECT station_id, min(collected_at) AS first_seen, max(collected_at) AS last_seen
    FROM observations
    GROUP BY 1
),
grid AS (
    SELECT station_id,
           unnest(generate_series(first_seen, last_seen, INTERVAL 1 HOUR)) AS hour
    FROM bounds
),
missing AS (
    SELECT g.station_id, g.hour
    FROM grid AS g
    LEFT JOIN observations AS o
           ON o.station_id = g.station_id AND o.collected_at = g.hour
    WHERE o.collected_at IS NULL
),
runs AS (
    SELECT station_id,
           hour,
           hour - row_number() OVER (PARTITION BY station_id ORDER BY hour) * INTERVAL 1 HOUR
               AS island
    FROM missing
),
catalogue AS (
    SELECT station_id,
           date_part('year', min(hour))::INTEGER AS year,
           min(hour) AS gap_start,
           max(hour) AS gap_end,
           count(*) AS gap_hours
    FROM runs
    GROUP BY station_id, island
)
SELECT station_id, year, gap_start, gap_end, gap_hours
FROM (
    SELECT *,
           row_number() OVER (PARTITION BY station_id, year ORDER BY gap_hours DESC, gap_start)
               AS rank_in_year
    FROM catalogue
)
WHERE rank_in_year = 1
ORDER BY station_id, year;
