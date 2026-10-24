"""Ingest day-ahead prices and public power from the Energy-Charts API.

Both endpoints return parallel arrays: ``unix_seconds`` and the values. The
raw tables keep ``unix_seconds`` exactly as received and add ``ts_utc``
(the same instant as a naive UTC timestamp) for convenience.
"""

from __future__ import annotations

from datetime import date
from typing import Any

import duckdb
import pandas as pd
import requests

from pipeline.config import Config
from pipeline.db import upsert
from pipeline.http import HttpClient
from pipeline.ingest import date_chunks
from pipeline.runlog import Stage, utc_now

SOURCE = "energy_charts"


def _to_utc(unix_seconds: list[int]) -> pd.Series:
    return pd.to_datetime(pd.Series(unix_seconds, dtype="int64"), unit="s")


def parse_prices(payload: dict[str, Any], bidding_zone: str, loaded_at) -> pd.DataFrame:
    """Turn a ``/price`` response into rows for ``raw.prices``."""
    ts, price = payload.get("unix_seconds") or [], payload.get("price") or []
    if len(ts) != len(price):
        raise ValueError(f"/price: {len(ts)} timestamps but {len(price)} prices")
    return pd.DataFrame(
        {
            "source": SOURCE,
            "bidding_zone": bidding_zone,
            "unix_seconds": pd.Series(ts, dtype="int64"),
            "ts_utc": _to_utc(ts),
            "price": pd.Series(price, dtype="float64"),
            "unit": payload.get("unit"),
            "loaded_at": loaded_at,
        }
    )


def parse_power(payload: dict[str, Any], cfg: Config, loaded_at) -> pd.DataFrame:
    """Turn a ``/public_power`` response into long-format rows for ``raw.power``.

    The response has no unit field; the unit comes from the config (MW from
    the API docs, % for the share series).
    """
    ts = payload.get("unix_seconds") or []
    ec = cfg.energy_charts
    frames = []
    for series in payload.get("production_types") or []:
        name, data = series["name"], series["data"]
        if len(data) != len(ts):
            raise ValueError(f"/public_power: series {name!r} has {len(data)} values for {len(ts)} timestamps")
        frames.append(
            pd.DataFrame(
                {
                    "source": SOURCE,
                    "country": cfg.market.country,
                    "series": name,
                    "unix_seconds": pd.Series(ts, dtype="int64"),
                    "ts_utc": _to_utc(ts),
                    "value": pd.Series(data, dtype="float64"),
                    "unit": ec.share_unit if name in ec.share_series else ec.generation_unit,
                    "loaded_at": loaded_at,
                }
            )
        )
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def _fetch(client: HttpClient, url: str, params: dict[str, str], stage: Stage) -> dict[str, Any] | None:
    """GET one chunk. A 404 means "no data for this range" and becomes a warning."""
    try:
        payload = client.get(url, params=params).json()
    except requests.HTTPError as exc:
        if exc.response is not None and exc.response.status_code == 404:
            stage.warn(f"no data for {params['start']}..{params['end']} (HTTP 404)")
            return None
        raise
    if payload.get("deprecated"):
        stage.warn(f"{url} reports deprecated=true; check the API docs")
    return payload


def load_prices(
    con: duckdb.DuckDBPyConnection, client: HttpClient, cfg: Config, start: date, end: date, stage: Stage
) -> int:
    """Load prices for ``start..end`` (inclusive) chunk by chunk; returns rows written."""
    url = f"{cfg.energy_charts.base_url}/price"
    total = 0
    for chunk_start, chunk_end in date_chunks(start, end, cfg.ingestion.chunk_days):
        params = {"bzn": cfg.market.bidding_zone, "start": chunk_start.isoformat(), "end": chunk_end.isoformat()}
        payload = _fetch(client, url, params, stage)
        if payload is None:
            continue
        unit = payload.get("unit")
        if unit != cfg.energy_charts.expected_price_unit:
            stage.warn(f"price unit is {unit!r}, expected {cfg.energy_charts.expected_price_unit!r}")
        total += upsert(con, "raw.prices", parse_prices(payload, cfg.market.bidding_zone, utc_now()))
        stage.rows_loaded = total
    return total


def load_power(
    con: duckdb.DuckDBPyConnection, client: HttpClient, cfg: Config, start: date, end: date, stage: Stage
) -> int:
    """Load public power for ``start..end`` (inclusive) chunk by chunk; returns rows written."""
    url = f"{cfg.energy_charts.base_url}/public_power"
    total = 0
    for chunk_start, chunk_end in date_chunks(start, end, cfg.ingestion.chunk_days):
        params = {"country": cfg.market.country, "start": chunk_start.isoformat(), "end": chunk_end.isoformat()}
        payload = _fetch(client, url, params, stage)
        if payload is None:
            continue
        total += upsert(con, "raw.power", parse_power(payload, cfg, utc_now()))
        stage.rows_loaded = total
    return total
