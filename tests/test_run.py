"""End-to-end tests of a pipeline run, with all HTTP calls mocked."""

from __future__ import annotations

import json
import re
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path

import pytest
import responses

from pipeline.run import run

from conftest import FIXTURES
from helpers import insert_prices, synthetic_market, utc_range

TODAY = date(2026, 10, 24)
QUESTIONS = ["q1_price_patterns", "q2_regression", "q3_best_hours", "q4_forecast", "q5_pipeline_health"]


@pytest.fixture
def iso_cfg(cfg, tmp_path):
    """Config whose output and manual-file folders are inside the test's temp folder."""
    return replace(cfg,
                   smard=replace(cfg.smard, manual_folder=str(tmp_path / "manual")),
                   analysis=replace(cfg.analysis, output_dir=str(tmp_path / "outputs")))


def _ec_json(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _stage_status(con) -> dict[str, str]:
    return dict(con.execute("SELECT stage, status FROM ops.run_log").fetchall())


@responses.activate
def test_failing_source_is_logged_and_others_still_load(con, client, iso_cfg) -> None:
    cfg = replace(iso_cfg, market=replace(iso_cfg.market, start_date=date(2026, 10, 20)))
    responses.get(re.compile(r".*/price\?.*"), json=_ec_json("price_15min.json"))
    responses.get(re.compile(r".*/public_power\?.*"), json=_ec_json("public_power.json"))
    responses.get(re.compile(r"https://opendata\.dwd\.de/.*"), status=500)

    status = run(cfg, con, client, today=TODAY, skip_analysis=True)

    log = _stage_status(con)
    assert status == "failed"
    assert log["ingest_prices"] == "success"
    assert log["ingest_power"] == "success"
    assert log["ingest_weather"] == "failed"
    assert log["ingest_smard"] == "success"            # empty folder is fine
    assert log["clean"] == "success"                   # cleaning works on what was loaded
    assert con.execute("SELECT count(*) FROM raw.prices").fetchone()[0] == 8


@responses.activate
def test_incremental_run_requests_from_overlap(con, client, iso_cfg) -> None:
    cfg = replace(iso_cfg, market=replace(iso_cfg.market, start_date=date(2026, 1, 1)))
    responses.get(re.compile(r".*/price\?.*"), json=_ec_json("price_15min.json"))
    run(cfg, con, client, sources=("prices",), today=TODAY, skip_analysis=True)  # data from 2026-10-19/20
    responses.calls.reset()
    run(cfg, con, client, sources=("prices",), today=TODAY, skip_analysis=True)
    first = responses.calls[0].request.url
    # newest stored timestamp is 2026-10-19 22:xx UTC; overlap of 2 days
    assert "start=2026-10-17" in first and "end=2026-10-25" in first


def test_full_run_answers_all_questions(con, client, iso_cfg) -> None:
    stations = [s.id for s in iso_cfg.dwd.stations]
    # hourly prices, so stop before the 15-min auction starts (2025-09-30 22:00 UTC)
    synthetic_market(con, "2024-07-01 00:00", "2025-09-30 22:00", stations)
    now = datetime(2025, 9, 30, 21, 30)
    cfg = replace(iso_cfg, analysis=replace(iso_cfg.analysis, regression_recent_start=date(2025, 1, 1),
                                            forecast_train_start=date(2024, 7, 1)))

    status = run(cfg, con, client, skip_ingest=True, now=now)

    log = _stage_status(con)
    assert status == "success", log
    assert all(log[q] == "success" for q in QUESTIONS)
    out = Path(cfg.analysis.output_dir)
    for q in QUESTIONS:
        assert (out / q / "conclusion.md").exists()
        assert list((out / q).glob("*.png")), f"no chart for {q}"
        assert list((out / q).glob("*.csv")), f"no table for {q}"
    assert (out / "dq_report.md").exists()
    tables = {r[0] for r in con.execute(
        "SELECT table_name FROM information_schema.tables WHERE table_schema = 'analysis'").fetchall()}
    assert {"q1_by_hour", "q2_coefficients", "q3_shift_summary", "q4_metrics", "q5_freshness"} <= tables


def test_failed_quality_check_skips_analysis_but_not_health(con, client, iso_cfg) -> None:
    stations = [s.id for s in iso_cfg.dwd.stations]
    synthetic_market(con, "2025-01-01 00:00", "2025-01-15 00:00", stations)
    insert_prices(con, utc_range("2025-01-02 00:00", "2025-01-02 12:00", "h"), [9999.0] * 12)  # 3.6 % above cap

    status = run(iso_cfg, con, client, skip_ingest=True, now=datetime(2025, 1, 15))

    log = _stage_status(con)
    assert status == "failed"
    assert log["quality"] == "failed"
    assert all(log[q] == "skipped" for q in QUESTIONS[:4])
    assert log["q5_pipeline_health"] == "success"
