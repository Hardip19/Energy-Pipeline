"""Check every data source once and write a pass/fail report to docs/source_check.md.

Run: ``python src/check_sources.py``
"""

from __future__ import annotations

import sys
from datetime import timedelta
from pathlib import Path
from typing import Callable

import holidays

from pipeline.config import Config, load_config
from pipeline.http import HttpClient
from pipeline.ingest.dwd import list_zip_files, parse_station_list
from pipeline.run import market_today

REPORT = Path("docs/source_check.md")


def _prices(cfg: Config, client: HttpClient) -> str:
    day = market_today(cfg) - timedelta(days=1)
    d = client.get(f"{cfg.energy_charts.base_url}/price",
                   params={"bzn": cfg.market.bidding_zone, "start": day, "end": day}).json()
    return f"{len(d['unix_seconds'])} values for {day}, unit {d['unit']!r}"


def _power(cfg: Config, client: HttpClient) -> str:
    day = market_today(cfg) - timedelta(days=1)
    d = client.get(f"{cfg.energy_charts.base_url}/public_power",
                   params={"country": cfg.market.country, "start": day, "end": day}).json()
    return f"{len(d['unix_seconds'])} timestamps, {len(d['production_types'])} series for {day}"


def _dwd(cfg: Config, client: HttpClient) -> str:
    text = client.get(f"{cfg.dwd.base_url}/recent/{cfg.dwd.station_list_file}").content.decode(
        cfg.dwd.station_list_encoding)
    stations = parse_station_list(text).set_index("station_id")
    files = list_zip_files(client.get(f"{cfg.dwd.base_url}/recent/").text)
    last = ", ".join(f"{s.city} {stations.loc[s.id, 'bis_datum']}" for s in cfg.dwd.stations if s.id in stations.index)
    return f"{len(files)} station ZIPs in recent/; last update: {last}"


def _holidays(cfg: Config, client: HttpClient) -> str:
    year = market_today(cfg).year
    counts = {s.state: len(holidays.Germany(subdiv=s.state, years=year)) for s in cfg.dwd.stations}
    return f"holidays in {year} per state: {counts}"


CHECKS: dict[str, Callable[[Config, HttpClient], str]] = {
    "Energy-Charts prices": _prices,
    "Energy-Charts public power": _power,
    "DWD hourly air temperature": _dwd,
    "holidays package": _holidays,
}


def main() -> int:
    cfg = load_config()
    client = HttpClient(cfg.http)
    lines = ["# Source check", "", f"Run on {market_today(cfg)}.", "", "| Source | Result | Detail |", "|---|---|---|"]
    ok = True
    for name, check in CHECKS.items():
        try:
            lines.append(f"| {name} | PASS | {check(cfg, client)} |")
        except Exception as exc:  # noqa: BLE001 - report every failure, keep checking
            ok = False
            lines.append(f"| {name} | FAIL | {type(exc).__name__}: {exc} |")
    REPORT.parent.mkdir(exist_ok=True)
    REPORT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
