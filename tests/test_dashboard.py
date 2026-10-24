"""Smoke test: the dashboard renders every tab on a database built from synthetic data."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from pipeline.db import connect, init_schema
from pipeline.run import run

from helpers import synthetic_market

APP = Path(__file__).resolve().parents[1] / "dashboard" / "app.py"


@pytest.fixture
def built_db(cfg, client, tmp_path, monkeypatch) -> Path:
    db = tmp_path / "energy.duckdb"
    out = tmp_path / "outputs"
    cfg = replace(cfg, db_path=str(db),
                  smard=replace(cfg.smard, manual_folder=str(tmp_path / "manual")),
                  analysis=replace(cfg.analysis, output_dir=str(out), regression_recent_start=date(2025, 1, 1),
                                   forecast_train_start=date(2024, 7, 1)))
    con = connect(db)
    init_schema(con)
    synthetic_market(con, "2024-07-01 00:00", "2025-09-30 22:00", [s.id for s in cfg.dwd.stations])
    assert run(cfg, con, client, skip_ingest=True, now=datetime(2025, 9, 30, 21, 30)) == "success"
    con.close()
    monkeypatch.setenv("ENERGY_PIPELINE_DB", str(db))
    monkeypatch.setenv("ENERGY_PIPELINE_OUTPUTS", str(out))
    return db


def test_dashboard_renders_all_tabs(built_db) -> None:
    at = AppTest.from_file(str(APP), default_timeout=120).run()
    assert not at.exception, [e.value for e in at.exception]
    assert [t.label for t in at.tabs] == ["Price patterns", "Renewable share vs price", "Best hours",
                                          "Forecast vs actual", "Pipeline health"]
    labels = [m.label for m in at.metric]
    assert "Saving" in labels and any(label.startswith("MAE") for label in labels)


def test_dashboard_scenario_reacts_to_input(built_db) -> None:
    at = AppTest.from_file(str(APP), default_timeout=120).run()
    saving = lambda: next(m.value for m in at.metric if m.label == "Saving")  # noqa: E731
    before = saving()
    next(s for s in at.slider if s.label == "Usual start (h)").set_value(3).run()
    assert not at.exception
    assert saving() != before
