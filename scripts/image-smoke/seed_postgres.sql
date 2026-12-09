-- The `abk init` seed dataset (seed/seed_dataset.clickhouse.sql), in PostgreSQL.
-- Same units, arms, days and values, so the scaffolded example_signup_test
-- computes the same series on either backend. Used by scripts/image-smoke/run.sh.
CREATE SCHEMA IF NOT EXISTS analytics;

DROP TABLE IF EXISTS analytics.example_ab_assignments;
CREATE TABLE analytics.example_ab_assignments (
    user_id     TEXT,
    variant     TEXT,
    exposure_ts TIMESTAMP
);
INSERT INTO analytics.example_ab_assignments
SELECT 'user_' || n,
       CASE WHEN n % 2 = 0 THEN 'control' ELSE 'treatment' END,
       TIMESTAMP '2024-07-01 08:00:00'
FROM generate_series(0, 599) AS n;

DROP TABLE IF EXISTS analytics.example_signup_events;
CREATE TABLE analytics.example_signup_events (
    user_id    TEXT,
    event_date DATE,
    event_time TIMESTAMP,
    signed_up  SMALLINT,
    gross_usd  DOUBLE PRECISION
);
INSERT INTO analytics.example_signup_events
SELECT 'user_' || (n % 600),
       DATE '2024-07-01' + (n / 600),
       (DATE '2024-07-01' + (n / 600)) + INTERVAL '12 hours',
       CASE
           WHEN (n % 600) % 2 = 0 AND ((n % 600) / 2) % 5 = 0
                AND n / 600 = ((n % 600) / 2) % 14 THEN 1
           WHEN (n % 600) % 2 = 1 AND ((n % 600) / 2) % 4 = 0
                AND n / 600 = ((n % 600) / 2) % 14 THEN 1
           ELSE 0
       END,
       ((n % 600) % 7) * 1.5::float8 * CASE WHEN (n % 600) % 2 = 0 THEN 1.0::float8 ELSE 1.15::float8 END
FROM generate_series(0, 600 * 14 - 1) AS n;
-- the CUPED pre-period: 14 days before the start, no signups
INSERT INTO analytics.example_signup_events
SELECT 'user_' || (n % 600),
       DATE '2024-06-17' + (n / 600),
       (DATE '2024-06-17' + (n / 600)) + INTERVAL '12 hours',
       0,
       ((n % 600) % 7) * 1.4::float8
FROM generate_series(0, 600 * 14 - 1) AS n;
