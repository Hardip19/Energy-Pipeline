"""Tests for building the hourly clean tables."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from pipeline.clean import build_power_hourly, build_prices_hourly, build_weather_hourly, run_clean
from pipeline.db import upsert
from pipeline.runlog import Stage, utc_now

from helpers import fill_all, insert_power, insert_prices, insert_weather, utc_range


def _station_ids(cfg) -> list[str]:
    return [s.id for s in cfg.dwd.stations]


def test_dst_end_day_has_25_local_hours(con, cfg) -> None:
    # local day 2024-10-27 runs from 2024-10-26 22:00 UTC to 2024-10-27 23:00 UTC (25 h)
    fill_all(con, "2024-10-26 22:00", "2024-10-27 23:00", _station_ids(cfg))
    run_clean(con, cfg, Stage("t"))
    hours = con.execute("SELECT hour_local FROM clean.hourly WHERE date_local = '2024-10-27' ORDER BY ts_utc").df()
    assert len(hours) == 25
    assert (hours["hour_local"] == 2).sum() == 2          # 02:00 local occurs twice


def test_dst_start_day_has_23_local_hours(con, cfg) -> None:
    fill_all(con, "2025-03-29 23:00", "2025-03-30 22:00", _station_ids(cfg))
    run_clean(con, cfg, Stage("t"))
    hours = con.execute("SELECT hour_local FROM clean.hourly WHERE date_local = '2025-03-30'").df()["hour_local"]
    assert len(hours) == 23 and 2 not in set(hours)


def test_quarter_hour_prices_are_averaged_and_counted(con, cfg) -> None:
    # 2025-10-01 00:00 Berlin = 2025-09-30 22:00 UTC: first delivery day with 15-min prices
    insert_prices(con, utc_range("2025-09-30 21:00", "2025-09-30 22:00", "h"), [40.0])
    insert_prices(con, utc_range("2025-09-30 22:00", "2025-09-30 23:00", "15min"), [10, 20, 30, 40])
    insert_prices(con, utc_range("2025-09-30 23:00", "2025-09-30 23:30", "15min"), [5, 5])
    df = build_prices_hourly(con, cfg).set_index("ts_utc")
    assert df.loc["2025-09-30 21:00", ["price_eur_mwh", "n_values", "expected_values"]].tolist() == [40, 1, 1]
    assert df.loc["2025-09-30 22:00", ["price_eur_mwh", "n_values", "expected_values"]].tolist() == [25, 4, 4]
    assert df.loc["2025-09-30 23:00", "n_values"] == 2      # partial hour, flagged by quality checks


def test_smard_fills_only_missing_price_hours(con, cfg) -> None:
    insert_prices(con, utc_range("2024-01-01 00:00", "2024-01-01 02:00", "h"), [10.0, 20.0])
    ts = utc_range("2024-01-01 01:00", "2024-01-01 04:00", "h")
    upsert(con, "raw.smard", pd.DataFrame({
        "source": "smard", "category": cfg.smard.price_file_category, "series": cfg.smard.price_series,
        "unit": cfg.smard.price_unit, "resolution": "Stunde", "ts_utc": ts, "value": [99.0, 30.0, 40.0],
        "file_name": "x.csv", "loaded_at": utc_now()}))
    df = build_prices_hourly(con, cfg).set_index("ts_utc")
    assert df["price_source"].tolist() == ["energy_charts", "energy_charts", "smard", "smard"]
    assert df.loc["2024-01-01 01:00", "price_eur_mwh"] == 20.0   # Energy-Charts wins where both exist


def test_absent_power_series_is_null_not_zero(con, cfg) -> None:
    q = utc_range("2024-01-01 00:00", "2024-01-01 02:00", "15min")
    insert_power(con, q, {"Load": 50000.0})
    insert_power(con, q[:4], {"Nuclear": 4000.0})          # only in the first hour
    df = build_power_hourly(con, cfg).set_index("ts_utc")
    assert df.loc["2024-01-01 00:00", "nuclear_mw"] == 4000.0
    assert np.isnan(df.loc["2024-01-01 01:00", "nuclear_mw"])
    assert np.isnan(df.loc["2024-01-01 00:00", "solar_mw"])        # never delivered
    assert (df["n_timestamps"] == 4).all()


def test_weather_prefers_values_then_historical(con, cfg) -> None:
    ts = utc_range("2024-01-01 00:00", "2024-01-01 03:00", "h")
    insert_weather(con, "00433", "dwd_historical", ts, [1.0, -999.0, 3.0])
    insert_weather(con, "00433", "dwd_recent", ts, [9.0, 2.0, 9.0])
    df = build_weather_hourly(con, cfg)
    assert df["temp_c"].tolist() == [1.0, 2.0, 3.0]
    assert df["source"].tolist() == ["dwd_historical", "dwd_recent", "dwd_historical"]
    assert df["city"].iloc[0] == "Berlin"


def test_national_temperature_needs_enough_stations(con, cfg) -> None:
    ts = utc_range("2024-01-01 00:00", "2024-01-01 02:00", "h")
    ids = _station_ids(cfg)
    for sid in ids[:3]:
        insert_weather(con, sid, "dwd_recent", ts, [10.0, -999.0])
    insert_weather(con, ids[3], "dwd_recent", ts, [14.0, 20.0])
    insert_prices(con, ts, [1.0, 2.0])
    run_clean(con, cfg, Stage("t"))
    df = con.execute("SELECT temp_mean_c, n_stations FROM clean.hourly ORDER BY ts_utc").df()
    assert df["temp_mean_c"].iloc[0] == pytest.approx(11.0)
    assert df["n_stations"].tolist() == [4, 1]
    assert np.isnan(df["temp_mean_c"].iloc[1])


def test_holiday_flags(con, cfg) -> None:
    fill_all(con, "2024-10-02 22:00", "2024-11-01 23:00", _station_ids(cfg))
    run_clean(con, cfg, Stage("t"))
    days = con.execute(
        "SELECT strftime(date_local, '%Y-%m-%d') AS day, any_value(is_national_holiday) AS nat, "
        "any_value(n_states_holiday) AS n FROM clean.hourly GROUP BY 1").df().set_index("day")
    assert bool(days.loc["2024-10-03", "nat"])          # German Unity Day
    assert days.loc["2024-10-31", "n"] == 9             # Reformation Day, 9 states
    assert not bool(days.loc["2024-10-31", "nat"])
    assert days.loc["2024-10-04", "n"] == 0


def test_rebuild_is_repeatable(con, cfg) -> None:
    fill_all(con, "2024-01-01 00:00", "2024-01-02 00:00", _station_ids(cfg))
    first = run_clean(con, cfg, Stage("t"))
    assert run_clean(con, cfg, Stage("t")) == first


def test_missing_price_hour_stays_visible(con, cfg) -> None:
    ts = utc_range("2024-01-01 00:00", "2024-01-01 04:00", "h")
    insert_prices(con, ts.delete(2), [1.0, 2.0, 4.0])
    run_clean(con, cfg, Stage("t"))
    prices = con.execute("SELECT price_eur_mwh FROM clean.hourly ORDER BY ts_utc").df()["price_eur_mwh"]
    assert len(prices) == 4 and np.isnan(prices.iloc[2])
