"""Tests for the DWD weather loader, using excerpts of the real files as mocks."""

from __future__ import annotations

import io
import zipfile
from dataclasses import replace
from datetime import date

import pandas as pd
import pytest
import responses

from pipeline.config import Station
from pipeline.ingest.dwd import (
    active_stations,
    find_station_file,
    list_zip_files,
    load_weather,
    parse_station_list,
    parse_station_zip,
    to_raw_rows,
)
from pipeline.runlog import Stage, utc_now

from conftest import FIXTURES

PRODUCT = "dwd_produkt_tu_stunde_20250422_20261023_00433.txt"
TODAY = date(2026, 10, 24)


def _station_text() -> str:
    return (FIXTURES / "dwd_stations.txt").read_bytes().decode("ISO-8859-1")


def _zip_bytes() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("Metadaten_Geographie_00433.txt", "metadata")
        zf.writestr(PRODUCT.removeprefix("dwd_"), (FIXTURES / PRODUCT).read_bytes())
    return buf.getvalue()


def test_station_list_parses_names_with_umlauts_and_spaces() -> None:
    df = parse_station_list(_station_text()).set_index("station_id")
    assert df.loc["01975", "name"] == "Hamburg-Fuhlsbüttel"
    assert df.loc["00954", "name"] == "UFS Deutsche Bucht"
    assert df.loc["02667", "state"] == "Nordrhein-Westfalen"
    assert df.loc["00433", "bis_datum"] == date(2026, 10, 23)


def test_stale_and_unknown_stations_are_skipped_with_warning() -> None:
    stations = (
        Station("Berlin", "00433", "BE"),
        Station("Bucht", "00954", "HH"),     # last update 2026-05-20
        Station("Nowhere", "99999", "BE"),
    )
    st = Stage("t")
    keep = active_stations(stations, parse_station_list(_station_text()), TODAY, 7, st)
    assert [s.id for s in keep] == ["00433"]
    assert len(st.warnings) == 2


def test_folder_listing_and_file_selection() -> None:
    recent = list_zip_files((FIXTURES / "dwd_listing_recent.html").read_text(encoding="utf-8"))
    hist = list_zip_files((FIXTURES / "dwd_listing_historical.html").read_text(encoding="utf-8"))
    assert find_station_file(recent, "00433", "recent") == "stundenwerte_TU_00433_akt.zip"
    assert find_station_file(hist, "00433", "historical") == "stundenwerte_TU_00433_19510101_20251231_hist.zip"
    assert find_station_file(hist, "03379", "historical") is None


def test_zip_parsing_keeps_missing_marker_and_filters_by_start() -> None:
    product, name = parse_station_zip(_zip_bytes())
    assert name.startswith("produkt_tu_stunde_")
    rows = to_raw_rows(product, "dwd_recent", name, date(2025, 4, 22), utc_now())
    assert len(rows) == 7
    assert (rows["tt_tu"] == -999).sum() == 1          # raw keeps the marker
    assert rows["ts_utc"].iloc[0] == pd.Timestamp("2025-04-22 00:00")
    later = to_raw_rows(product, "dwd_recent", name, date(2026, 1, 1), utc_now())
    assert len(later) == 2


def test_zip_without_product_file_is_rejected() -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("readme.txt", "nothing")
    with pytest.raises(ValueError, match="produkt_"):
        parse_station_zip(buf.getvalue())


@responses.activate
def test_load_weather_is_idempotent_and_skips_known_historical(con, client, cfg) -> None:
    base = cfg.dwd.base_url
    cfg = replace(
        cfg,
        dwd=replace(cfg.dwd, stations=(Station("Berlin", "00433", "BE"),)),
        market=replace(cfg.market, start_date=date(2025, 1, 1)),
    )
    responses.get(f"{base}/recent/{cfg.dwd.station_list_file}", body=(FIXTURES / "dwd_stations.txt").read_bytes())
    responses.get(f"{base}/historical/", body=(FIXTURES / "dwd_listing_historical.html").read_text(encoding="utf-8"))
    responses.get(f"{base}/recent/", body=(FIXTURES / "dwd_listing_recent.html").read_text(encoding="utf-8"))
    responses.get(f"{base}/historical/stundenwerte_TU_00433_19510101_20251231_hist.zip", body=_zip_bytes())
    responses.get(f"{base}/recent/stundenwerte_TU_00433_akt.zip", body=_zip_bytes())

    load_weather(con, client, cfg, TODAY, Stage("t"))
    count = con.execute("SELECT count(*) FROM raw.weather").fetchone()[0]
    assert count == 14  # 7 rows from each folder, kept apart by source
    hist_calls = sum("_hist.zip" in c.request.url for c in responses.calls)

    load_weather(con, client, cfg, TODAY, Stage("t"))
    assert con.execute("SELECT count(*) FROM raw.weather").fetchone()[0] == count
    assert sum("_hist.zip" in c.request.url for c in responses.calls) == hist_calls
