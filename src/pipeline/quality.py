"""Data-quality checks on the clean tables.

Every check returns a ``CheckResult`` with status ``pass``, ``warn`` or
``fail``. Results are stored in ``ops.dq_results`` (one row per check and run)
and written to ``outputs/dq_report.md``. Thresholds come from the
``quality`` section of the config.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

import duckdb
import pandas as pd

from pipeline.config import Config
from pipeline.runlog import Stage

PASS, WARN, FAIL = "pass", "warn", "fail"
# How many gap ranges to name in a check's detail text.
GAPS_SHOWN = 3


@dataclass(frozen=True)
class CheckResult:
    check_name: str
    table_name: str
    status: str
    n_bad: int
    detail: str


def check_unique(con: duckdb.DuckDBPyConnection, table: str, key: str) -> CheckResult:
    """No key (for example an hour) may occur twice."""
    n = con.execute(f"SELECT count(*) - count(DISTINCT ({key})) FROM {table}").fetchone()[0]
    return CheckResult("no_duplicate_keys", table, FAIL if n else PASS, n,
                       f"{n} duplicate values of ({key})" if n else f"({key}) is unique")


def check_gaps(con: duckdb.DuckDBPyConnection, table: str, max_gap_hours_fail: int) -> CheckResult:
    """Every hour between the first and last ``ts_utc`` must be present."""
    gaps = con.execute(
        f"""
        WITH t AS (SELECT DISTINCT ts_utc FROM {table}),
             d AS (SELECT ts_utc, ts_utc - lag(ts_utc) OVER (ORDER BY ts_utc) AS diff FROM t)
        SELECT ts_utc - diff + INTERVAL 1 HOUR AS gap_start, ts_utc - INTERVAL 1 HOUR AS gap_end,
               CAST(epoch(diff) / 3600 - 1 AS BIGINT) AS missing_hours
        FROM d WHERE diff > INTERVAL 1 HOUR ORDER BY missing_hours DESC
        """
    ).df()
    if gaps.empty:
        return CheckResult("no_missing_hours", table, PASS, 0, "no missing hours")
    missing, longest = int(gaps["missing_hours"].sum()), int(gaps["missing_hours"].max())
    shown = "; ".join(f"{r.gap_start:%Y-%m-%d %H:%M}..{r.gap_end:%H:%M} UTC" for r in gaps.head(GAPS_SHOWN).itertuples())
    status = FAIL if longest > max_gap_hours_fail else WARN
    return CheckResult("no_missing_hours", table, status, missing,
                       f"{missing} missing hours in {len(gaps)} gaps, longest {longest} h ({shown})")


def check_range(con: duckdb.DuckDBPyConnection, table: str, column: str, lo: float, hi: float,
                fail_fraction: float) -> CheckResult:
    """Non-null values must lie within [lo, hi]."""
    n_bad, n = con.execute(
        f"SELECT count(*) FILTER (WHERE {column} < ? OR {column} > ?), count({column}) FROM {table}", [lo, hi]
    ).fetchone()
    if n_bad == 0:
        status, detail = PASS, f"all {n} values in [{lo:g}, {hi:g}]"
    else:
        status = FAIL if n and n_bad / n > fail_fraction else WARN
        lo_seen, hi_seen = con.execute(f"SELECT min({column}), max({column}) FROM {table}").fetchone()
        detail = f"{n_bad} of {n} values outside [{lo:g}, {hi:g}] (seen {lo_seen:.1f}..{hi_seen:.1f})"
    return CheckResult(f"range_{column}", table, status, n_bad, detail)


def check_partial_hours(con: duckdb.DuckDBPyConnection) -> CheckResult:
    """Each price hour must have all its values (1 before the 15-min switch, 4 after)."""
    n = con.execute("SELECT count(*) FROM clean.prices_hourly WHERE n_values < expected_values").fetchone()[0]
    return CheckResult("complete_price_hours", "clean.prices_hourly", WARN if n else PASS, n,
                       f"{n} hours with fewer price values than expected" if n else "every hour has all its values")


def check_power_partial_hours(con: duckdb.DuckDBPyConnection) -> CheckResult:
    """Each power hour must have four 15-min timestamps (the newest, still running hour is exempt)."""
    n = con.execute(
        "SELECT count(*) FROM clean.power_hourly WHERE n_timestamps < 4 "
        "AND ts_utc < (SELECT max(ts_utc) FROM clean.power_hourly)"
    ).fetchone()[0]
    return CheckResult("complete_power_hours", "clean.power_hourly", WARN if n else PASS, n,
                       f"{n} hours with fewer than 4 quarter-hours" if n else "every hour has 4 quarter-hours")


def check_freshness(con: duckdb.DuckDBPyConnection, table: str, name: str, max_age_hours: float,
                    now: datetime) -> CheckResult:
    """The newest timestamp must be at most ``max_age_hours`` old."""
    newest = con.execute(f"SELECT max(ts_utc) FROM {table}").fetchone()[0]
    if newest is None:
        return CheckResult(f"fresh_{name}", table, FAIL, 1, "table is empty")
    age = (now - newest).total_seconds() / 3600
    status = WARN if age > max_age_hours else PASS
    return CheckResult(f"fresh_{name}", table, status, int(status == WARN),
                       f"newest hour {newest:%Y-%m-%d %H:%M} UTC is {age:.1f} h old (limit {max_age_hours:g} h)")


def check_price_covers_now(con: duckdb.DuckDBPyConnection, now: datetime) -> CheckResult:
    """Day-ahead prices are published a day early, so the current hour must have a price."""
    newest = con.execute("SELECT max(ts_utc) FROM clean.prices_hourly").fetchone()[0]
    ok = newest is not None and newest >= now.replace(minute=0, second=0, microsecond=0)
    return CheckResult("fresh_prices", "clean.prices_hourly", PASS if ok else WARN, int(not ok),
                       f"prices available until {newest:%Y-%m-%d %H:%M} UTC" if newest else "no prices")


def check_unmapped_series(con: duckdb.DuckDBPyConnection, cfg: Config) -> CheckResult:
    """A power series that the config does not map would silently be dropped."""
    names = [r[0] for r in con.execute("SELECT DISTINCT series FROM raw.power").fetchall()]
    unknown = sorted(set(names) - set(cfg.clean.power_columns))
    return CheckResult("known_power_series", "raw.power", WARN if unknown else PASS, len(unknown),
                       f"not in config.clean.power_columns: {unknown}" if unknown else "all series are mapped")


def check_station_coverage(con: duckdb.DuckDBPyConnection, cfg: Config, now: datetime) -> CheckResult:
    """Recent hours should have enough stations for a national temperature."""
    since = now - timedelta(days=cfg.quality.coverage_window_days)
    n = con.execute("SELECT count(*) FROM clean.temperature_hourly WHERE ts_utc >= ? AND n_stations < ?",
                    [since, cfg.clean.min_stations_for_mean]).fetchone()[0]
    return CheckResult("station_coverage", "clean.temperature_hourly", WARN if n else PASS, n,
                       f"{n} hours in the last {cfg.quality.coverage_window_days} days with fewer than "
                       f"{cfg.clean.min_stations_for_mean} stations")


def run_checks(con: duckdb.DuckDBPyConnection, cfg: Config, now: datetime) -> list[CheckResult]:
    """Run every check and return the results."""
    q = cfg.quality
    results = [
        check_unique(con, "clean.prices_hourly", "ts_utc"),
        check_unique(con, "clean.power_hourly", "ts_utc"),
        check_unique(con, "clean.weather_hourly", "station_id, ts_utc"),
        check_unique(con, "clean.hourly", "ts_utc"),
        check_gaps(con, "clean.prices_hourly", q.max_gap_hours_fail),
        check_gaps(con, "clean.power_hourly", q.max_gap_hours_fail),
        check_gaps(con, "clean.temperature_hourly", q.max_gap_hours_fail),
        check_partial_hours(con),
        check_power_partial_hours(con),
        check_price_covers_now(con, now),
        check_freshness(con, "clean.power_hourly", "power", q.max_age_hours["power"], now),
        check_freshness(con, "clean.temperature_hourly", "weather", q.max_age_hours["weather"], now),
        check_unmapped_series(con, cfg),
        check_station_coverage(con, cfg, now),
    ]
    results += [check_range(con, "clean.hourly", col, lo, hi, q.out_of_range_fail_fraction)
                for col, (lo, hi) in q.ranges.items()]
    return results


def write_report(results: list[CheckResult], path: Path, run_id: str, now: datetime) -> None:
    """Write the results as a Markdown table, failures first."""
    order = {FAIL: 0, WARN: 1, PASS: 2}
    lines = [
        "# Data-quality report", "",
        f"Run `{run_id}` at {now:%Y-%m-%d %H:%M} UTC. "
        f"Summary: {sum(r.status == FAIL for r in results)} fail, "
        f"{sum(r.status == WARN for r in results)} warn, {sum(r.status == PASS for r in results)} pass.", "",
        "| Status | Check | Table | Detail |", "|---|---|---|---|",
    ]
    for r in sorted(results, key=lambda r: order[r.status]):
        lines.append(f"| {r.status.upper()} | {r.check_name} | {r.table_name} | {r.detail} |")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def run_quality(con: duckdb.DuckDBPyConnection, cfg: Config, run_id: str, now: datetime,
                stage: Stage) -> list[CheckResult]:
    """Run, store and report all checks. Warnings and failures are added to the stage."""
    results = run_checks(con, cfg, now)
    df = pd.DataFrame([r.__dict__ for r in results])
    df.insert(0, "run_id", run_id)
    df["checked_at"] = now
    con.register("_dq", df)
    try:
        con.execute("INSERT INTO ops.dq_results BY NAME SELECT * FROM _dq")
    finally:
        con.unregister("_dq")
    write_report(results, Path(cfg.analysis.output_dir) / "dq_report.md", run_id, now)
    for r in results:
        if r.status != PASS:
            stage.warn(f"{r.status.upper()} {r.check_name} ({r.table_name}): {r.detail}")
    stage.rows_loaded = len(results)
    return results
