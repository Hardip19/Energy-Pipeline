"""Q5: Does my pipeline run reliably?

Three measures, from ``ops.run_log``, ``ops.dq_results`` and the clean tables:

- freshness: hours since the last successful load of each source, and how
  far the newest data lags behind now;
- completeness: share of expected hours that have a value, per month and in
  the last ``health_window_days`` days;
- failures: runs and stages by status, with the error messages of failures.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import duckdb
import numpy as np
import pandas as pd

from pipeline.analysis import cli_main, output_dir, save, write_conclusion
from pipeline.analysis import style
from pipeline.config import Config

SOURCES = {  # ingestion stage -> (clean table, label)
    "ingest_prices": ("clean.prices_hourly", "Prices"),
    "ingest_power": ("clean.power_hourly", "Power"),
    "ingest_weather": ("clean.temperature_hourly", "Weather"),
}
DATASETS = {"price_eur_mwh": "Price", "load_mw": "Power (load)", "temp_mean_c": "Temperature"}
# Publication delay allowance per dataset, from config.quality.max_age_hours.
DELAY_KEY = {"price_eur_mwh": None, "load_mw": "power", "temp_mean_c": "weather"}


def freshness(con: duckdb.DuckDBPyConnection, now: datetime) -> pd.DataFrame:
    rows = []
    for stage, (table, label) in SOURCES.items():
        last_ok = con.execute(
            "SELECT max(finished_at) FROM ops.run_log WHERE stage = ? AND status IN ('success', 'warning')", [stage]
        ).fetchone()[0]
        newest = con.execute(f"SELECT max(ts_utc) FROM {table}").fetchone()[0]
        rows.append({
            "source": label, "last_successful_load_utc": last_ok,
            "hours_since_last_load": (now - last_ok).total_seconds() / 3600 if last_ok else np.nan,
            "newest_data_utc": newest,
            "data_lag_hours": (now - newest).total_seconds() / 3600 if newest else np.nan,
        })
    return pd.DataFrame(rows)


def completeness(con: duckdb.DuckDBPyConnection, cfg: Config, now: datetime, start: datetime | None = None,
                 by_month: bool = False) -> pd.DataFrame:
    """Share of hours in clean.hourly with a value, per dataset (optionally per month).

    Each dataset is only judged up to ``now`` minus its publication delay
    allowance: DWD publishes about a day late and power a few hours late, so
    their newest hours are not missing yet. Prices are judged up to now.
    """
    cutoffs, exprs = [], []
    for col, key in DELAY_KEY.items():
        cutoffs.append(now - timedelta(hours=cfg.quality.max_age_hours[key]) if key else now)
        # avg() ignores the NULLs produced for hours after the cutoff
        exprs.append(f"avg(CASE WHEN ts_utc <= ? THEN ({col} IS NOT NULL)::INT END) AS {col}")
    group = "date_trunc('month', date_local)" if by_month else "'window'"
    where, params = "ts_utc <= ?", [now]
    if start is not None:
        where += " AND ts_utc >= ?"
        params.append(start)
    df = con.execute(
        f"SELECT {group} AS period, count(*) AS hours, {', '.join(exprs)} FROM clean.hourly "
        f"WHERE {where} GROUP BY 1 ORDER BY 1", cutoffs + params).df()
    return df.rename(columns={c: f"complete_{c}" for c in DATASETS})


def runs(con: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    return con.execute(
        """SELECT run_id, status, rows_loaded, started_at, finished_at,
                  epoch(finished_at - started_at) AS duration_s, error_message
           FROM ops.run_log WHERE stage = 'run' ORDER BY started_at"""
    ).df()


def verdict(fresh: pd.DataFrame, recent_c: pd.Series | None, dq_counts: dict, recent_failures: pd.DataFrame,
            cfg: Config, window: int) -> str:
    """Judge the current state (freshness, completeness, checks) and mention recent failures separately."""
    limits = {"Prices": None, "Power": cfg.quality.max_age_hours["power"], "Weather": cfg.quality.max_age_hours["weather"]}
    stale = [r.source for r in fresh.itertuples()
             if limits.get(r.source) is not None and not (r.data_lag_hours <= limits[r.source])]
    complete = recent_c is not None and all(recent_c[f"complete_{c}"] >= 0.99 for c in DATASETS)
    healthy_now = not stale and complete and dq_counts.get("fail", 0) == 0
    if not healthy_now:
        problems = ([f"stale data: {', '.join(stale)}"] if stale else []) + \
                   ([] if complete else ["less than 99 % of recent hours complete"]) + \
                   ([f"{dq_counts['fail']} failed quality checks"] if dq_counts.get("fail") else [])
        return f"Needs attention: {'; '.join(problems)}."
    if recent_failures.empty:
        return f"Healthy: data is fresh and complete, all quality checks pass, and no stage failed in the last {window} days."
    return (f"Healthy now: data is fresh and complete and all quality checks pass. In the last {window} days "
            f"{len(recent_failures)} stage(s) failed or were abandoned (see `q5_failures.csv`); later runs recovered.")


def chart_completeness(monthly: pd.DataFrame, path) -> None:
    fig, ax = style.new_figure()
    for i, (col, label) in enumerate(DATASETS.items()):
        ax.plot(monthly["period"], 100 * monthly[f"complete_{col}"], color=style.SERIES[i], label=label)
    ax.set_ylabel("Hours with a value (%)")
    lo = 100 * monthly[[f"complete_{c}" for c in DATASETS]].min().min()
    ax.set_ylim(min(95, np.floor(lo) - 1), 100.5)
    style.legend_above(ax, ncol=3)
    style.finish(fig, path, "Every dataset is close to 100 % complete" if lo >= 99 else "Some months have missing data",
                 "Share of hours with a value in clean.hourly, per month, allowing for publication delay")


def chart_runs(run_df: pd.DataFrame, path) -> None:
    done = run_df[run_df["status"] != "running"].reset_index(drop=True)
    fig, ax = style.new_figure(8, 4)
    if done.empty:
        ax.text(0.5, 0.5, "No finished runs yet", ha="center", va="center", transform=ax.transAxes)
    else:
        for status, color in style.STATUS.items():
            sel = done[done["status"] == status]
            if not sel.empty:
                ax.bar(sel.index, sel["duration_s"] / 60, color=color, width=0.7, label=status)
        ax.set_xticks(done.index, done["started_at"].dt.strftime("%m-%d %H:%M"), rotation=45, ha="right")
        ax.set_ylabel("Duration (minutes)")
        style.legend_above(ax, ncol=4)
    ax.grid(axis="x", visible=False)
    style.finish(fig, path, "Run history", "Duration of every pipeline run; colour and legend show the final status (UTC)")


def run(con: duckdb.DuckDBPyConnection, cfg: Config, now: datetime) -> str:
    out = output_dir(cfg, "q5_pipeline_health")
    window = cfg.analysis.health_window_days
    since = now - timedelta(days=window)
    fresh = freshness(con, now)
    monthly = completeness(con, cfg, now, by_month=True)
    recent_c = completeness(con, cfg, now, start=since)
    run_df = runs(con)
    stages = con.execute(
        "SELECT stage, status, count(*) AS n FROM ops.run_log WHERE stage <> 'run' AND started_at >= ? "
        "GROUP BY 1, 2 ORDER BY 1, 2", [since]).df()
    failures = con.execute(
        "SELECT started_at, run_id, stage, error_message FROM ops.run_log "
        "WHERE status IN ('failed', 'abandoned') AND stage <> 'run' ORDER BY started_at DESC").df()
    dq = con.execute(
        """SELECT check_name, table_name, status, n_bad, detail FROM ops.dq_results
           WHERE run_id = (SELECT run_id FROM ops.dq_results ORDER BY checked_at DESC LIMIT 1)""").df()
    for name, table in [("q5_freshness", fresh), ("q5_completeness_monthly", monthly),
                        ("q5_completeness_recent", recent_c), ("q5_runs", run_df), ("q5_stage_status", stages),
                        ("q5_failures", failures), ("q5_latest_dq", dq)]:
        save(con, table, out, name)
    chart_completeness(monthly, out / "q5_completeness_by_month.png")
    chart_runs(run_df, out / "q5_run_history.png")

    finished = run_df[run_df["status"] != "running"]
    in_window = finished[finished["started_at"] >= since]
    rc = recent_c.iloc[0] if not recent_c.empty else None
    fresh_lines = "\n".join(
        f"| {r.source} | {r.last_successful_load_utc:%Y-%m-%d %H:%M} | {r.hours_since_last_load:.1f} | "
        f"{r.newest_data_utc:%Y-%m-%d %H:%M} | {r.data_lag_hours:+.1f} |"
        for r in fresh.itertuples() if pd.notna(r.last_successful_load_utc))
    dq_counts = dq["status"].value_counts().to_dict() if not dq.empty else {}
    status_counts = in_window["status"].value_counts().to_dict()
    write_conclusion(out, "Q5 - Does my pipeline run reliably?", f"""
Snapshot at {now:%Y-%m-%d %H:%M} UTC. Window for run statistics and recent completeness: last {window} days.

**Freshness.** Hours since the last successful load, and how far the newest data lags behind now
(negative = data reaches into the future, as day-ahead prices do):

| Source | Last successful load (UTC) | Hours ago | Newest data (UTC) | Lag (h) |
|---|---|---|---|---|
{fresh_lines}

**Completeness.** In the last {window} days, the share of hours with a value is
{100 * rc['complete_price_eur_mwh']:.2f} % for prices, {100 * rc['complete_load_mw']:.2f} % for power and
{100 * rc['complete_temp_mean_c']:.2f} % for temperature (power and weather are judged up to now minus
their usual publication delay: {cfg.quality.max_age_hours['power']:g} h and {cfg.quality.max_age_hours['weather']:g} h).
The lowest monthly value over the whole history is
{100 * monthly[[f'complete_{c}' for c in DATASETS]].min().min():.2f} % (`q5_completeness_by_month.png`).

**Runs.** {len(finished)} finished runs in total; in the last {window} days: {len(in_window)}
({', '.join(f'{v} {k}' for k, v in status_counts.items()) or 'none'}). Failed or abandoned stages ever recorded:
{len(failures)}{' - see `q5_failures.csv`' if len(failures) else ''}. Latest data-quality checks:
{', '.join(f'{v} {k}' for k, v in dq_counts.items()) or 'not run yet'} (`outputs/dq_report.md`).

**Verdict.** {verdict(fresh, rc, dq_counts, failures[failures['started_at'] >= since] if len(failures) else failures,
                      cfg, window)}
This answer grows more meaningful the longer the daily schedule runs: each run adds a row to `ops.run_log`.
""")
    return f"{len(finished)} runs, {len(failures)} failed stages, DQ {dq_counts}"


if __name__ == "__main__":
    cli_main(run)
