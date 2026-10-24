"""Build hourly clean tables from the raw schema.

Time handling: every table is keyed on ``ts_utc``, the start of the hour in
UTC. Germany's UTC offset is always a whole number of hours, so each UTC
hour is exactly one local hour, and the daylight-saving days simply have 23
or 25 rows for their local date. Local-time columns (``ts_local``,
``date_local``, ``hour_local`` ...) are derived from ``ts_utc`` with the
Europe/Berlin zone and are used only for analysis, never as keys.

All clean tables are rebuilt from raw on every run (a few seconds), so they
can never drift out of sync with the raw data.

Tables:
- clean.prices_hourly       hourly mean price; SMARD fills hours Energy-Charts lacks
- clean.power_hourly        hourly mean of every power series, one column per series
- clean.weather_hourly      per station, -999 -> NULL, quality-checked file preferred
- clean.temperature_hourly  national mean over stations
- clean.holidays            one row per date and state
- clean.hourly              the analysis table: all of the above joined, plus calendar
"""

from __future__ import annotations

from datetime import datetime, time
from zoneinfo import ZoneInfo

import duckdb
import holidays
import numpy as np
import pandas as pd

from pipeline.config import Config
from pipeline.db import replace_table
from pipeline.runlog import Stage

SEASONS = {12: "winter", 1: "winter", 2: "winter", 3: "spring", 4: "spring", 5: "spring",
           6: "summer", 7: "summer", 8: "summer", 9: "autumn", 10: "autumn", 11: "autumn"}
QUARTER_HOURS_PER_HOUR = 4


def local_midnight_utc(day, timezone: str) -> pd.Timestamp:
    """Naive UTC timestamp of local midnight at the start of ``day``."""
    aware = datetime.combine(day, time(0), tzinfo=ZoneInfo(timezone))
    return pd.Timestamp(aware).tz_convert("UTC").tz_localize(None)


def build_prices_hourly(con: duckdb.DuckDBPyConnection, cfg: Config) -> pd.DataFrame:
    """Hourly mean price. Hours missing in Energy-Charts are taken from SMARD if loaded."""
    query = """
        SELECT date_trunc('hour', ts_utc) AS ts_utc, avg({v}) AS price_eur_mwh, count({v}) AS n_values
        FROM {t} WHERE {w} GROUP BY 1 HAVING count({v}) > 0
    """
    ec = con.execute(query.format(v="price", t="raw.prices", w="bidding_zone = ?"),
                     [cfg.market.bidding_zone]).df()
    ec["price_source"] = "energy_charts"
    sm = con.execute(query.format(v="value", t="raw.smard", w="category = ? AND series = ? AND unit = ?"),
                     [cfg.smard.price_file_category, cfg.smard.price_series, cfg.smard.price_unit]).df()
    sm["price_source"] = "smard"
    sm = sm[~sm["ts_utc"].isin(ec["ts_utc"])]
    df = pd.concat([ec, sm], ignore_index=True).sort_values("ts_utc", ignore_index=True)
    qh_start = local_midnight_utc(cfg.clean.price_quarter_hour_from, cfg.market.timezone)
    df["expected_values"] = np.where(df["ts_utc"] >= qh_start, QUARTER_HOURS_PER_HOUR, 1)
    df["n_values"] = df["n_values"].astype("int64")
    return df


def build_power_hourly(con: duckdb.DuckDBPyConnection, cfg: Config) -> pd.DataFrame:
    """Hourly mean of each power series, pivoted to one column per series.

    A series that is absent for an hour (it disappears from the API for some
    periods) ends up as NULL, the same as an explicit null - never as zero.
    Series not listed in ``clean.power_columns`` are left out; the quality
    checks report them so a new series is noticed.
    """
    long = con.execute(
        """SELECT date_trunc('hour', ts_utc) AS ts_utc, series, avg(value) AS value
           FROM raw.power WHERE country = ? GROUP BY 1, 2""",
        [cfg.market.country],
    ).df()
    wide = long.pivot(index="ts_utc", columns="series", values="value")
    mapping = cfg.clean.power_columns
    wide = wide.reindex(columns=list(mapping)).rename(columns=mapping)
    counts = con.execute(
        """SELECT date_trunc('hour', ts_utc) AS ts_utc, count(DISTINCT unix_seconds) AS n_timestamps
           FROM raw.power WHERE country = ? GROUP BY 1""",
        [cfg.market.country],
    ).df().set_index("ts_utc")
    return wide.join(counts).reset_index().sort_values("ts_utc", ignore_index=True)


def build_weather_hourly(con: duckdb.DuckDBPyConnection, cfg: Config) -> pd.DataFrame:
    """One row per station and hour: prefer a row with a value, then the priority source."""
    priority = " ".join(f"WHEN '{s}' THEN {i}" for i, s in enumerate(cfg.clean.dwd_source_priority))
    missing = cfg.clean.dwd_missing_value
    df = con.execute(
        f"""
        WITH ranked AS (
            SELECT station_id, ts_utc, source, qn_9,
                   NULLIF(tt_tu, ?) AS temp_c, NULLIF(rf_tu, ?) AS rel_humidity_pct,
                   row_number() OVER (
                       PARTITION BY station_id, ts_utc
                       ORDER BY NULLIF(tt_tu, ?) IS NULL, CASE source {priority} ELSE 99 END
                   ) AS rn
            FROM raw.weather
        )
        SELECT station_id, ts_utc, temp_c, rel_humidity_pct, qn_9, source
        FROM ranked WHERE rn = 1 ORDER BY station_id, ts_utc
        """,
        [missing, missing, missing],
    ).df()
    cities = {s.id: s.city for s in cfg.dwd.stations}
    df = df[df["station_id"].isin(cities)].copy()
    df.insert(1, "city", df["station_id"].map(cities))
    return df.reset_index(drop=True)


def build_temperature_hourly(weather: pd.DataFrame, cfg: Config) -> pd.DataFrame:
    """National temperature: mean over stations with a value (NULL if too few)."""
    g = weather.groupby("ts_utc")["temp_c"]
    df = pd.DataFrame({"temp_mean_c": g.mean(), "n_stations": g.count()}).reset_index()
    df.loc[df["n_stations"] < cfg.clean.min_stations_for_mean, "temp_mean_c"] = np.nan
    return df


def build_holidays(first: pd.Timestamp, last: pd.Timestamp, cfg: Config) -> pd.DataFrame:
    """Public holidays per state between two dates (inclusive)."""
    years = range(first.year, last.year + 1)
    rows = [
        {"date_local": pd.Timestamp(day), "state": state, "holiday_name": name}
        for state in cfg.clean.holiday_states
        for day, name in holidays.Germany(subdiv=state, years=years).items()
        if first <= pd.Timestamp(day) <= last
    ]
    return pd.DataFrame(rows, columns=["date_local", "state", "holiday_name"]).sort_values(
        ["date_local", "state"], ignore_index=True)


def add_calendar(df: pd.DataFrame, timezone: str) -> pd.DataFrame:
    """Add local-time calendar columns derived from ``ts_utc``."""
    local = df["ts_utc"].dt.tz_localize("UTC").dt.tz_convert(timezone)
    out = df.copy()
    out.insert(1, "ts_local", local.dt.tz_localize(None))
    out.insert(2, "utc_offset_hours", (local.dt.tz_localize(None) - df["ts_utc"]).dt.total_seconds() / 3600)
    out["date_local"] = local.dt.tz_localize(None).dt.normalize()
    out["hour_local"] = local.dt.hour
    out["weekday"] = local.dt.weekday          # 0 = Monday
    out["is_weekend"] = out["weekday"] >= 5
    out["month"] = local.dt.month
    out["year"] = local.dt.year
    out["season"] = out["month"].map(SEASONS)
    return out


def build_hourly(prices: pd.DataFrame, power: pd.DataFrame, temperature: pd.DataFrame,
                 hol: pd.DataFrame, cfg: Config) -> pd.DataFrame:
    """The analysis table: one row per UTC hour from the first to the last price.

    Hours without a price stay in the table with NULL, so gaps are visible.
    """
    hours = pd.DataFrame({"ts_utc": pd.date_range(prices["ts_utc"].min(), prices["ts_utc"].max(), freq="h")})
    df = (hours
          .merge(prices[["ts_utc", "price_eur_mwh", "price_source"]], on="ts_utc", how="left")
          .merge(power.drop(columns="n_timestamps"), on="ts_utc", how="left")
          .merge(temperature, on="ts_utc", how="left"))
    df = add_calendar(df, cfg.market.timezone)
    n_states = len(cfg.clean.holiday_states)
    per_day = hol.groupby("date_local").agg(
        n_states_holiday=("state", "nunique"),
        holiday_name=("holiday_name", lambda s: s.mode().iloc[0]),
    ).reset_index()
    per_day["is_national_holiday"] = per_day["n_states_holiday"] == n_states
    df = df.merge(per_day, on="date_local", how="left")
    df["n_states_holiday"] = df["n_states_holiday"].fillna(0).astype("int64")
    df["is_national_holiday"] = df["is_national_holiday"].eq(True)   # NaN (no holiday) -> False
    df["n_stations"] = df["n_stations"].fillna(0).astype("int64")
    return df


def run_clean(con: duckdb.DuckDBPyConnection, cfg: Config, stage: Stage) -> dict[str, int]:
    """Rebuild every clean table; returns rows per table."""
    prices = build_prices_hourly(con, cfg)
    if prices.empty:
        raise RuntimeError("raw.prices is empty; run the ingestion first")
    power = build_power_hourly(con, cfg)
    weather = build_weather_hourly(con, cfg)
    temperature = build_temperature_hourly(weather, cfg)
    first, last = add_calendar(prices[["ts_utc"]].iloc[[0, -1]], cfg.market.timezone)["date_local"]
    hol = build_holidays(first, last, cfg)
    hourly = build_hourly(prices, power, temperature, hol, cfg)
    n_smard = int((prices["price_source"] == "smard").sum())
    if n_smard:
        stage.warn(f"{n_smard} price hours filled from SMARD fallback")
    counts = {
        "clean.prices_hourly": replace_table(con, "clean.prices_hourly", prices),
        "clean.power_hourly": replace_table(con, "clean.power_hourly", power),
        "clean.weather_hourly": replace_table(con, "clean.weather_hourly", weather),
        "clean.temperature_hourly": replace_table(con, "clean.temperature_hourly", temperature),
        "clean.holidays": replace_table(con, "clean.holidays", hol, date_columns=("date_local",)),
        "clean.hourly": replace_table(con, "clean.hourly", hourly, date_columns=("date_local",)),
    }
    stage.rows_loaded = sum(counts.values())
    return counts
