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


TRUE_EFFECT_PER_10PP = -15.0   # price change per 10 points of renewable share in synthetic_market


def synthetic_market(con, start: str, end: str, stations: list[str], seed: int = 1) -> None:
    """Realistic-looking hourly market with a known price effect of the renewable share.

    Solar peaks at midday, wind follows a slow random walk, load is higher on
    weekdays and in the daytime; price = 160 - 1.5 * share + 1.5 * (load - 55 GW) + noise.
    Power is written at 15-minute steps (the hourly value repeated), prices hourly.
    """
    rng = np.random.default_rng(seed)
    hours = utc_range(start, end, "h")
    local = hours.tz_localize("UTC").tz_convert("Europe/Berlin")
    h, wd = local.hour.to_numpy(), local.weekday.to_numpy()
    solar = np.clip(np.sin((h - 6) / 12 * np.pi), 0, None) * 30000 * rng.uniform(0.3, 1.0, len(hours))
    wind = np.clip(15000 + np.cumsum(rng.normal(0, 800, len(hours))) % 30000, 1000, None)
    load = 50000 + 10000 * ((h >= 7) & (h <= 20)) - 6000 * (wd >= 5) + rng.normal(0, 1500, len(hours))
    share = 100 * (solar + wind + 8000) / load
    price = 160 + TRUE_EFFECT_PER_10PP / 10 * share + 1.5 * (load - 55000) / 1000 + rng.normal(0, 8, len(hours))
    insert_prices(con, hours, price)
    quarter = utc_range(start, end, "15min")
    rep = lambda x: np.repeat(x, 4)  # noqa: E731 - hourly value for each quarter-hour
    insert_power(con, quarter, {
        "Solar": rep(solar), "Wind onshore": rep(wind * 0.8), "Wind offshore": rep(wind * 0.2),
        "Load": rep(load), "Residual load": rep(load - solar - wind),
        "Renewable share of load": rep(share), "Renewable share of generation": rep(np.clip(share * 0.9, 0, 100)),
    })
    temp = 10 + 8 * np.sin((local.dayofyear.to_numpy() - 110) / 365 * 2 * np.pi) + rng.normal(0, 2, len(hours))
    for sid in stations:
        insert_weather(con, sid, "dwd_recent", hours, temp)


def fill_all(con, start: str, end: str, stations: list[str]) -> None:
    """Hourly prices, 15-min power and hourly weather for every station, all plausible."""
    hours = utc_range(start, end, "h")
    insert_prices(con, hours, 50 + 10 * np.sin(np.arange(len(hours)) / 3))
    quarter = utc_range(start, end, "15min")
    insert_power(con, quarter, {"Load": 55000.0, "Solar": 5000.0, "Renewable share of load": 50.0,
                                "Renewable share of generation": 45.0})
    for sid in stations:
        insert_weather(con, sid, "dwd_recent", hours, 12.0)
