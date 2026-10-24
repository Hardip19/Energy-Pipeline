"""Pipeline entry point: ``python -m pipeline.run``.

Stage 1 ingests prices, power and weather into the raw schema. Each source is
its own logged stage, so one failing source does not block the others.
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import duckdb

from pipeline.config import DEFAULT_CONFIG_PATH, Config, load_config
from pipeline.db import connect, init_schema
from pipeline.http import HttpClient
from pipeline.ingest import latest_date, plan_window
from pipeline.ingest.dwd import load_weather
from pipeline.ingest.energy_charts import load_power, load_prices
from pipeline.runlog import FAILED, RunLogger

SOURCES = ("prices", "power", "weather")
log = logging.getLogger("pipeline")


def market_today(cfg: Config) -> date:
    """Today's date in the market time zone (Europe/Berlin), not the machine's."""
    return datetime.now(ZoneInfo(cfg.market.timezone)).date()


def run(
    cfg: Config,
    con: duckdb.DuckDBPyConnection,
    client: HttpClient,
    sources: tuple[str, ...] = SOURCES,
    full: bool = False,
    start: date | None = None,
    end: date | None = None,
    today: date | None = None,
) -> str:
    """Run the selected ingestion stages and return the overall run status."""
    today = today or market_today(cfg)
    ing, m = cfg.ingestion, cfg.market
    run_log = RunLogger(con)
    log.info("run %s started (sources: %s)", run_log.run_id, ", ".join(sources))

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

    status = run_log.finish()
    for s in run_log.stages:
        log.info("%-16s %-8s rows=%d %s", s.name, s.status, s.rows_loaded, "; ".join(s.warnings))
    log.info("run %s finished: %s", run_log.run_id, status)
    return status


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Load German electricity market data into DuckDB.")
    p.add_argument("--config", default=str(DEFAULT_CONFIG_PATH), help="path to settings.yaml")
    p.add_argument("--sources", nargs="+", choices=SOURCES, default=list(SOURCES))
    p.add_argument("--full", action="store_true", help="reload everything from market.start_date")
    p.add_argument("--start", type=date.fromisoformat, help="first day to load (YYYY-MM-DD)")
    p.add_argument("--end", type=date.fromisoformat, help="last day to load (YYYY-MM-DD)")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """CLI entry point. Exit code 1 if any stage failed."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    args = parse_args(argv)
    cfg = load_config(args.config)
    con = connect(cfg.db_path)
    init_schema(con)
    try:
        status = run(cfg, con, HttpClient(cfg.http), tuple(args.sources), args.full, args.start, args.end)
    finally:
        con.close()
    return 1 if status == FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
