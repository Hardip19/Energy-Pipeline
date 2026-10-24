"""Tests for the Energy-Charts loaders, using trimmed real responses as mocks."""

from __future__ import annotations

import json
import re
from datetime import date

import pytest
import responses

from pipeline.ingest import date_chunks, plan_window
from pipeline.ingest.energy_charts import load_power, load_prices, parse_power, parse_prices
from pipeline.runlog import Stage, utc_now

from conftest import FIXTURES

PRICE_URL = re.compile(r"https://api\.energy-charts\.info/price.*")
POWER_URL = re.compile(r"https://api\.energy-charts\.info/public_power.*")


def _fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def test_date_chunks_cover_range_inclusively() -> None:
    chunks = list(date_chunks(date(2026, 1, 1), date(2026, 1, 10), 4))
    assert chunks == [
        (date(2026, 1, 1), date(2026, 1, 4)),
        (date(2026, 1, 5), date(2026, 1, 8)),
        (date(2026, 1, 9), date(2026, 1, 10)),
    ]


def test_plan_window() -> None:
    start, end = date(2018, 10, 1), date(2026, 10, 25)
    assert plan_window(None, start, end, 2) == (start, end)
    assert plan_window(date(2026, 10, 20), start, end, 2) == (date(2026, 10, 18), end)
    assert plan_window(date(2026, 10, 20), start, end, 2, full=True) == (start, end)
    assert plan_window(date(2018, 10, 1), start, end, 2) == (start, end)


def test_parse_prices_keeps_values_and_unit() -> None:
    payload = _fixture("price_15min.json")
    df = parse_prices(payload, "DE-LU", utc_now())
    assert len(df) == len(payload["unix_seconds"])
    assert df["price"].tolist() == payload["price"]
    assert set(df["unit"]) == {"EUR / MWh"}
    assert (df["ts_utc"].diff().dropna().dt.total_seconds() == 900).all()


def test_parse_prices_rejects_mismatched_arrays() -> None:
    payload = _fixture("price_15min.json")
    payload["price"] = payload["price"][:-1]
    with pytest.raises(ValueError, match="timestamps"):
        parse_prices(payload, "DE-LU", utc_now())


def test_parse_power_assigns_units_from_config(cfg) -> None:
    payload = _fixture("public_power.json")
    df = parse_power(payload, cfg, utc_now())
    n_series = len(payload["production_types"])
    assert len(df) == n_series * len(payload["unix_seconds"])
    units = df.groupby("series")["unit"].first()
    assert units["Wind onshore"] == "MW"
    assert units["Renewable share of load"] == "%"


@responses.activate
def test_price_load_is_idempotent_and_handles_both_steps(con, client, cfg) -> None:
    responses.get(PRICE_URL, json=_fixture("price_hourly.json"))
    responses.get(PRICE_URL, json=_fixture("price_15min.json"))
    st = Stage("t")
    # chunk_days=30 turns 40 days into two requests: hourly fixture, then 15-min fixture
    load_prices(con, client, cfg, date(2025, 9, 1), date(2025, 10, 10), st)
    first = con.execute("SELECT count(*) FROM raw.prices").fetchone()[0]
    assert first == 4 + 8
    load_prices(con, client, cfg, date(2025, 9, 1), date(2025, 10, 10), st)
    assert con.execute("SELECT count(*) FROM raw.prices").fetchone()[0] == first


@responses.activate
def test_null_values_are_stored_as_null(con, client, cfg) -> None:
    payload = _fixture("public_power.json")
    payload["production_types"][0]["data"][0] = None
    responses.get(POWER_URL, json=payload)
    load_power(con, client, cfg, date(2026, 10, 20), date(2026, 10, 20), Stage("t"))
    assert con.execute("SELECT count(*) FROM raw.power WHERE value IS NULL").fetchone()[0] == 1
    assert con.execute("SELECT count(*) FROM raw.power WHERE isnan(value)").fetchone()[0] == 0


@responses.activate
def test_404_chunk_becomes_warning(con, client, cfg) -> None:
    responses.get(PRICE_URL, status=404)
    st = Stage("t")
    assert load_prices(con, client, cfg, date(2015, 1, 1), date(2015, 1, 2), st) == 0
    assert st.warnings and "404" in st.warnings[0]
