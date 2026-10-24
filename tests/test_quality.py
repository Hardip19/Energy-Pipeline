"""Tests for the data-quality checks."""

from __future__ import annotations

from datetime import datetime

import pandas as pd

from pipeline.clean import run_clean
from pipeline.quality import (
    FAIL, PASS, WARN, check_freshness, check_gaps, check_range, check_unique, run_quality,
)
from pipeline.runlog import Stage

from helpers import fill_all, insert_power, insert_prices, utc_range

NOW = datetime(2024, 1, 3, 0, 0)


def _table(con, name: str, ts) -> None:
    con.register("_t", pd.DataFrame({"ts_utc": pd.to_datetime(ts), "v": range(len(ts))}))
    con.execute(f"CREATE OR REPLACE TABLE {name} AS SELECT * FROM _t")
    con.unregister("_t")


def test_duplicates_fail(con) -> None:
    _table(con, "clean.t", ["2024-01-01 00:00", "2024-01-01 00:00", "2024-01-01 01:00"])
    r = check_unique(con, "clean.t", "ts_utc")
    assert (r.status, r.n_bad) == (FAIL, 1)


def test_short_gap_warns_and_long_gap_fails(con) -> None:
    _table(con, "clean.t", ["2024-01-01 00:00", "2024-01-01 03:00", "2024-01-01 04:00"])
    r = check_gaps(con, "clean.t", max_gap_hours_fail=24)
    assert (r.status, r.n_bad) == (WARN, 2)
    assert "2024-01-01 01:00..02:00" in r.detail
    _table(con, "clean.t", ["2024-01-01 00:00", "2024-01-03 00:00"])
    assert check_gaps(con, "clean.t", max_gap_hours_fail=24).status == FAIL


def test_range_warns_then_fails_above_fraction(con) -> None:
    _table(con, "clean.t", [f"2024-01-01 {h:02d}:00" for h in range(10)])   # v = 0..9
    assert check_range(con, "clean.t", "v", 0, 9, 0.2).status == PASS
    assert check_range(con, "clean.t", "v", 0, 8, 0.2).status == WARN         # 1 of 10
    assert check_range(con, "clean.t", "v", 0, 6, 0.2).status == FAIL         # 3 of 10


def test_freshness(con) -> None:
    _table(con, "clean.t", ["2024-01-02 20:00"])
    assert check_freshness(con, "clean.t", "x", 12, NOW).status == PASS
    assert check_freshness(con, "clean.t", "x", 2, NOW).status == WARN


def test_clean_data_passes_and_results_are_stored(con, cfg, tmp_path) -> None:
    from dataclasses import replace
    cfg = replace(cfg, analysis=replace(cfg.analysis, output_dir=str(tmp_path)))
    fill_all(con, "2024-01-01 00:00", "2024-01-03 01:00", [s.id for s in cfg.dwd.stations])
    run_clean(con, cfg, Stage("c"))
    st = Stage("q")
    results = run_quality(con, cfg, "run1", NOW, st)
    assert {r.status for r in results} == {PASS}, [r for r in results if r.status != PASS]
    assert con.execute("SELECT count(*) FROM ops.dq_results WHERE run_id = 'run1'").fetchone()[0] == len(results)
    assert "0 fail" in (tmp_path / "dq_report.md").read_text(encoding="utf-8")


def test_problems_are_reported(con, cfg, tmp_path) -> None:
    from dataclasses import replace
    cfg = replace(cfg, analysis=replace(cfg.analysis, output_dir=str(tmp_path)))
    fill_all(con, "2024-01-01 00:00", "2024-01-03 01:00", [s.id for s in cfg.dwd.stations])
    insert_prices(con, utc_range("2024-01-01 05:00", "2024-01-01 06:00", "h"), [9999.0])   # above cap
    insert_power(con, utc_range("2024-01-01 00:00", "2024-01-01 00:15", "15min"), {"Brand new source": 1.0})
    con.execute("DELETE FROM raw.prices WHERE ts_utc = '2024-01-02 10:00'")                   # gap
    run_clean(con, cfg, Stage("c"))
    st = Stage("q")
    by_name = {(r.check_name, r.table_name): r for r in run_quality(con, cfg, "run2", NOW, st)}
    assert by_name[("range_price_eur_mwh", "clean.hourly")].status == FAIL   # 1 of 48 rows > 1 %
    assert by_name[("no_missing_hours", "clean.prices_hourly")].status == WARN
    assert by_name[("known_power_series", "raw.power")].status == WARN
    assert len(st.warnings) == 3
