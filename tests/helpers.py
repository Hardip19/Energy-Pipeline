"""Builders for small synthetic raw tables used by the cleaning and analysis tests."""

from __future__ import annotations

import numpy as np
import pandas as pd

from pipeline.db import upsert
from pipeline.runlog import utc_now


def utc_range(start: str, end: str, freq: str) -> pd.DatetimeIndex:
    """Naive UTC timestamps from start (inclusive) to end (exclusive)."""
    return pd.date_range(start, end, freq=freq, inclusive="left")


def insert_prices(con, ts: pd.DatetimeIndex, prices) -> None:
    upsert(con, "raw.prices", pd.DataFrame({
        "source": "energy_charts", "bidding_zone": "DE-LU",
        "unix_seconds": (ts.astype("int64") // 10**9).astype("int64"), "ts_utc": ts,
        "price": np.asarray(prices, dtype="float64"), "unit": "EUR / MWh", "loaded_at": utc_now(),
    }))


def insert_power(con, ts: pd.DatetimeIndex, series: dict[str, object]) -> None:
    frames = [pd.DataFrame({
        "source": "energy_charts", "country": "de", "series": name,
        "unix_seconds": (ts.astype("int64") // 10**9).astype("int64"), "ts_utc": ts,
        "value": np.broadcast_to(np.asarray(values, dtype="float64"), len(ts)),
        "unit": "MW", "loaded_at": utc_now(),
    }) for name, values in series.items()]
    upsert(con, "raw.power", pd.concat(frames, ignore_index=True))


def insert_weather(con, station_id: str, source: str, ts: pd.DatetimeIndex, temps) -> None:
    upsert(con, "raw.weather", pd.DataFrame({
        "source": source, "station_id": station_id, "mess_datum": ts.strftime("%Y%m%d%H"), "ts_utc": ts,
        "qn_9": 3, "tt_tu": np.broadcast_to(np.asarray(temps, dtype="float64"), len(ts)),
        "rf_tu": 80.0, "file_name": "test.txt", "loaded_at": utc_now(),
    }))


def fill_all(con, start: str, end: str, stations: list[str]) -> None:
    """Hourly prices, 15-min power and hourly weather for every station, all plausible."""
    hours = utc_range(start, end, "h")
    insert_prices(con, hours, 50 + 10 * np.sin(np.arange(len(hours)) / 3))
    quarter = utc_range(start, end, "15min")
    insert_power(con, quarter, {"Load": 55000.0, "Solar": 5000.0, "Renewable share of load": 50.0,
                                "Renewable share of generation": 45.0})
    for sid in stations:
        insert_weather(con, sid, "dwd_recent", hours, 12.0)
