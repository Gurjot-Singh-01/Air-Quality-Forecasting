# Data dictionary (stub — completed in P3)

Filled in as the cleaning step defines the real columns. The conventions are fixed now:

| Column | Type | Meaning |
|---|---|---|
| `timestamp_utc` | datetime64[ns, UTC] | Hour beginning, stored in UTC. Never naive. |
| `station_id` | string | XKDR station id (`site_113` for the primary station). |
| `parameter` | string | `PM2.5` for the target. |
| `value` | float32 | Concentration in µg/m³, as published (no silent imputation). |
| `unit` | string | `ug/m3`. |
| `is_imputed` | bool | True where a value was filled, so imputation is never invisible. |

Rules:

- Local time exists only for display; storage is UTC.
- Missing hours are explicit rows, not absent rows, after cleaning.
- No column may be derived from data after the forecast origin.
