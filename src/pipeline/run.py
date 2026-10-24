"""Pipeline entry point: ``python -m pipeline.run``.

One run = ingest -> clean -> data-quality checks -> analysis (Q1-Q5). Every
stage is logged to ``ops.run_log``. A failing ingestion stage does not stop
the others; cleaning and analysis then work on the data that is there. If a
data-quality check fails (and ``quality.block_analysis_on_fail`` is set), the
analysis stages are skipped so no result is built on broken data.
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import duckdb

from pipeline.analysis import quiet_libraries
from pipeline.analysis import q1_price_patterns, q2_regression, q3_best_hours, q4_forecast, q5_pipeline_health
from pipeline.clean import run_clean
from pipeline.config import DEFAULT_CONFIG_PATH, Config, load_config
from pipeline.db import connect, init_schema
from pipeline.http import HttpClient
from pipeline.ingest import latest_date, plan_window
from pipeline.ingest.dwd import load_weather
from pipeline.ingest.energy_charts import load_power, load_prices
from pipeline.ingest.smard import load_manual_files
from pipeline.quality import FAIL as DQ_FAIL, run_quality
from pipeline.runlog import FAILED, RunLogger, utc_now

SOURCES = ("prices", "power", "weather", "smard")
ANALYSES = {
    "q1_price_patterns": q1_price_patterns.run,
    "q2_regression": q2_regression.run,
    "q3_best_hours": q3_best_hours.run,
    "q4_forecast": q4_forecast.run,
    # Q5 runs last so it sees the log rows of all earlier stages of this run.
    "q5_pipeline_health": q5_pipeline_health.run,
}
log = logging.getLogger("pipeline")


def market_today(cfg: Config) -> date:
    """Today's date in the market time zone (Europe/Berlin), not the machine's."""
    return datetime.now(ZoneInfo(cfg.market.timezone)).date()


def ingest(run_log: RunLogger, cfg: Config, con: duckdb.DuckDBPyConnection, client: HttpClient,
           sources: tuple[str, ...], full: bool, start: date | None, end: date | None, today: date) -> None:
    """Run the selected ingestion stages."""
    ing, m = cfg.ingestion, cfg.market
    if "prices" in sources:
        with run_log.stage("ingest_prices") as st:
            latest = latest_date(con, "SELECT max(ts_utc) FROM raw.prices WHERE bidding_zone = ?", [m.bidding_zone])
            window = plan_window(latest, m.start_date, end or today + timedelta(days=ing.price_days_ahead),
                                 ing.reload_overlap_days, full, start)
            log.info("prices %s..%s", *window)
            load_prices(con, client, cfg, *window, st)
    if "power" in sources:
        with run_log.stage("ingest_power") as st:
            latest = latest_date(con, "SELECT max(ts_utc) FROM raw.power WHERE country = ?", [m.country])
            window = plan_window(latest, m.start_date, end or today, ing.reload_overlap_days, full, start)
            log.info("power %s..%s", *window)
            load_power(con, client, cfg, *window, st)
    if "weather" in sources:
        with run_log.stage("ingest_weather") as st:
            log.info("weather: folders %s", ", ".join(cfg.dwd.folders))
            load_weather(con, client, cfg, today, st, full=full)
    if "smard" in sources:
        with run_log.stage("ingest_smard") as st:
            load_manual_files(con, cfg, st)


def run(
    cfg: Config,
    con: duckdb.DuckDBPyConnection,
    client: HttpClient,
    sources: tuple[str, ...] = SOURCES,
    full: bool = False,
    start: date | None = None,
    end: date | None = None,
    today: date | None = None,
    skip_ingest: bool = False,
    skip_analysis: bool = False,
    now: datetime | None = None,
) -> str:
    """Run the pipeline and return the overall status (success, warning or failed)."""
    today = today or market_today(cfg)
    run_log = RunLogger(con)
    log.info("run %s started", run_log.run_id)

    if not skip_ingest:
        ingest(run_log, cfg, con, client, sources, full, start, end, today)

    with run_log.stage("clean") as st:
        run_clean(con, cfg, st)
    cleaned = run_log.stages[-1].status != FAILED

    dq_failed = True
    if cleaned:
        with run_log.stage("quality") as st:
            results = run_quality(con, cfg, run_log.run_id, now or utc_now(), st)
            dq_failed = any(r.status == DQ_FAIL for r in results)
            if dq_failed:
                raise RuntimeError("data-quality checks failed; see outputs/dq_report.md")

    if not skip_analysis:
        blocked = not cleaned or (dq_failed and cfg.quality.block_analysis_on_fail)
        reason = "cleaning failed" if not cleaned else "data-quality checks failed"
        for name, analysis in ANALYSES.items():
            if blocked and name != "q5_pipeline_health":   # health is still worth reporting
                run_log.skip(name, reason)
                continue
            with run_log.stage(name) as st:
                summary = analysis(con, cfg, now or utc_now())
                log.info("[%s] %s", name, summary)

    status = run_log.finish()
    for s in run_log.stages:
        log.info("%-20s %-8s rows=%d %s", s.name, s.status, s.rows_loaded, "; ".join(s.warnings)[:200])
    log.info("run %s finished: %s", run_log.run_id, status)
    return status


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Load, clean, check and analyse German electricity market data.")
    p.add_argument("--config", default=str(DEFAULT_CONFIG_PATH), help="path to settings.yaml")
    p.add_argument("--sources", nargs="+", choices=SOURCES, default=list(SOURCES))
    p.add_argument("--full", action="store_true", help="reload everything from market.start_date")
    p.add_argument("--start", type=date.fromisoformat, help="first day to load (YYYY-MM-DD)")
    p.add_argument("--end", type=date.fromisoformat, help="last day to load (YYYY-MM-DD)")
    p.add_argument("--skip-ingest", action="store_true", help="only clean, check and analyse the stored data")
    p.add_argument("--skip-analysis", action="store_true", help="stop after the data-quality checks")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """CLI entry point. Exit code 1 if any stage failed."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    quiet_libraries()
    args = parse_args(argv)
    cfg = load_config(args.config)
    con = connect(cfg.db_path)
    init_schema(con)
    try:
        status = run(cfg, con, HttpClient(cfg.http), tuple(args.sources), args.full, args.start, args.end,
                     skip_ingest=args.skip_ingest, skip_analysis=args.skip_analysis)
    finally:
        con.close()
    return 1 if status == FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
