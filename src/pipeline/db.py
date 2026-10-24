"""DuckDB connection and schema.

Three schemas:
- raw:   data exactly as downloaded, plus ``source`` and ``loaded_at``.
- clean: hourly, validated tables (built in stage 2).
- ops:   operational tables such as the run log.

All timestamps are stored as naive ``TIMESTAMP`` values in UTC; columns that
hold them end in ``_utc`` so the convention is visible in every query.
"""

from __future__ import annotations

from pathlib import Path

import duckdb
import pandas as pd

SCHEMA_SQL = """
CREATE SCHEMA IF NOT EXISTS raw;
CREATE SCHEMA IF NOT EXISTS clean;
CREATE SCHEMA IF NOT EXISTS ops;

-- Day-ahead prices. The step is 60 min before 2025-10-01 and 15 min after,
-- so the key is the timestamp itself, not a fixed grid.
CREATE TABLE IF NOT EXISTS raw.prices (
    source        VARCHAR   NOT NULL,
    bidding_zone  VARCHAR   NOT NULL,
    unix_seconds  BIGINT    NOT NULL,
    ts_utc        TIMESTAMP NOT NULL,
    price         DOUBLE,
    unit          VARCHAR,
    loaded_at     TIMESTAMP NOT NULL,
    PRIMARY KEY (source, bidding_zone, unix_seconds)
);

-- Public power in long format: one row per series and timestamp.
CREATE TABLE IF NOT EXISTS raw.power (
    source        VARCHAR   NOT NULL,
    country       VARCHAR   NOT NULL,
    series        VARCHAR   NOT NULL,
    unix_seconds  BIGINT    NOT NULL,
    ts_utc        TIMESTAMP NOT NULL,
    value         DOUBLE,
    unit          VARCHAR   NOT NULL,
    loaded_at     TIMESTAMP NOT NULL,
    PRIMARY KEY (source, country, series, unix_seconds)
);

-- DWD hourly air temperature. Values are kept as in the file, including the
-- -999 missing-value marker; cleaning turns that into NULL.
-- ``source`` is dwd_recent or dwd_historical; both are kept because their
-- periods overlap and the historical file is the quality-checked version.
CREATE TABLE IF NOT EXISTS raw.weather (
    source        VARCHAR   NOT NULL,
    station_id    VARCHAR   NOT NULL,
    mess_datum    VARCHAR   NOT NULL,
    ts_utc        TIMESTAMP NOT NULL,
    qn_9          INTEGER,
    tt_tu         DOUBLE,
    rf_tu         DOUBLE,
    file_name     VARCHAR   NOT NULL,
    loaded_at     TIMESTAMP NOT NULL,
    PRIMARY KEY (source, station_id, mess_datum)
);

-- One row per run (stage = 'run') and one per stage within the run.
CREATE TABLE IF NOT EXISTS ops.run_log (
    run_id         VARCHAR   NOT NULL,
    stage          VARCHAR   NOT NULL,
    status         VARCHAR   NOT NULL,
    rows_loaded    BIGINT,
    error_message  VARCHAR,
    started_at     TIMESTAMP NOT NULL,
    finished_at    TIMESTAMP,
    PRIMARY KEY (run_id, stage)
);
"""


def connect(path: str | Path) -> duckdb.DuckDBPyConnection:
    """Open (and create if needed) the DuckDB file at ``path``.

    ``:memory:`` is passed through unchanged so tests can use an in-memory
    database.
    """
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    return duckdb.connect(str(path))


def init_schema(con: duckdb.DuckDBPyConnection) -> None:
    """Create all schemas and tables if they do not exist yet."""
    con.execute(SCHEMA_SQL)


def upsert(con: duckdb.DuckDBPyConnection, table: str, df: pd.DataFrame) -> int:
    """Insert ``df`` into ``table``, replacing rows with the same primary key.

    This makes every load idempotent: loading the same window twice leaves
    one row per key, holding the most recent download. Returns ``len(df)``.
    """
    if df.empty:
        return 0
    con.register("_upsert_df", df)
    try:
        con.execute(f"INSERT OR REPLACE INTO {table} BY NAME SELECT * FROM _upsert_df")
    finally:
        con.unregister("_upsert_df")
    return len(df)
