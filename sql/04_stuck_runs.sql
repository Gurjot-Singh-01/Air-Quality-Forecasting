-- 04_stuck_runs.sql
-- Question: which runs of identical consecutive hourly values exceed the stuck
--           threshold, where do they start, and how long are they?
--
-- Run, from the project root:
--     python -m airquality audit-sql
--   or directly:
--     duckdb -c ".read 'sql/04_stuck_runs.sql'"
--
-- Method: gaps and islands again, this time partitioned by the value. Inside a run
-- of consecutive hours carrying the same value, `collected_at - row_number()`
-- is constant; two separate runs of the same value elsewhere produce different
-- constants and therefore different islands. A missing hour breaks a run because
-- a value is never equal to a NULL row that does not exist.
--
-- The threshold (6 hours) is `qc.stuck_run_min_hours` in configs/config.yaml. A
-- stuck run is flagged, never dropped: the value may be what the sensor really
-- reported, and the reader is entitled to see it and decide.

WITH observations AS (
    SELECT station_id, collected_at, value
    FROM read_parquet('data/raw/xkdr/*/PM2.5/*/*.parquet')
    WHERE value IS NOT NULL
),
islands AS (
    SELECT station_id,
           value,
           collected_at,
           collected_at
           - row_number() OVER (PARTITION BY station_id, value ORDER BY collected_at)
             * INTERVAL 1 HOUR AS island
    FROM observations
),
runs AS (
    SELECT station_id,
           value,
           min(collected_at) AS run_start,
           max(collected_at) AS run_end,
           count(*) AS run_hours
    FROM islands
    GROUP BY station_id, value, island
    HAVING count(*) >= 6
),
ranked AS (
    SELECT station_id,
           date_part('year', run_start)::INTEGER AS year,
           value,
           run_start,
           run_end,
           run_hours,
           row_number() OVER (PARTITION BY station_id, date_part('year', run_start)
                              ORDER BY run_hours DESC, run_start) AS rank_in_year
    FROM runs
)
SELECT station_id, year, run_hours, value AS repeated_value, run_start, run_end
FROM ranked
WHERE rank_in_year = 1
ORDER BY station_id, year;

-- Companion census, one row per station: how many qualifying runs, and the longest.
-- (Uncomment to run: the report runner executes only the first statement.)
-- SELECT station_id, count(*) AS qualifying_runs, max(run_hours) AS longest_run_hours
-- FROM runs GROUP BY 1 ORDER BY 1;
