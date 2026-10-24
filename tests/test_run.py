"""End-to-end test of the ingestion run with all HTTP calls mocked."""

from __future__ import annotations

import json
import re
from dataclasses import replace
from datetime import date

import responses

from pipeline.run import run

from conftest import FIXTURES

TODAY = date(2026, 10, 24)


def _ec_json(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


@responses.activate
def test_failing_source_is_logged_and_others_still_load(con, client, cfg) -> None:
    cfg = replace(cfg, market=replace(cfg.market, start_date=date(2026, 10, 20)))
    responses.get(re.compile(r".*/price\?.*"), json=_ec_json("price_15min.json"))
    responses.get(re.compile(r".*/public_power\?.*"), json=_ec_json("public_power.json"))
    responses.get(re.compile(r"https://opendata\.dwd\.de/.*"), status=500)

    status = run(cfg, con, client, today=TODAY)

    assert status == "failed"
    log = dict(con.execute("SELECT stage, status FROM ops.run_log").fetchall())
    assert log == {
        "run": "failed",
        "ingest_prices": "success",
        "ingest_power": "success",
        "ingest_weather": "failed",
    }
    assert con.execute("SELECT count(*) FROM raw.prices").fetchone()[0] == 8


@responses.activate
def test_incremental_run_requests_from_overlap(con, client, cfg) -> None:
    cfg = replace(cfg, market=replace(cfg.market, start_date=date(2026, 1, 1)))
    responses.get(re.compile(r".*/price\?.*"), json=_ec_json("price_15min.json"))
    run(cfg, con, client, sources=("prices",), today=TODAY)  # fixture data is from 2026-10-19/20
    responses.calls.reset()
    run(cfg, con, client, sources=("prices",), today=TODAY)
    first = responses.calls[0].request.url
    # newest stored timestamp is 2026-10-19 22:xx UTC; overlap of 2 days
    assert "start=2026-10-17" in first and "end=2026-10-25" in first
