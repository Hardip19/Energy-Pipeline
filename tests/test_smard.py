"""Tests for the SMARD manual-file loader, using excerpts of real exports."""

from __future__ import annotations

import shutil
from dataclasses import replace

import pandas as pd
import pytest

from pipeline.ingest.smard import load_manual_files, local_to_utc, parse_file_name, parse_smard_csv
from pipeline.runlog import Stage, utc_now

from conftest import FIXTURES

SMARD = FIXTURES / "smard"
PRICE_FILE = SMARD / "Gro_handelspreise_202510260000_202510270000_Viertelstunde.csv"
GEN_FILE = SMARD / "Realisierte_Erzeugung_202510010000_202510020000_Viertelstunde.csv"


def test_file_name_parsing() -> None:
    assert parse_file_name(PRICE_FILE.name) == ("Gro_handelspreise", "Viertelstunde")
    with pytest.raises(ValueError):
        parse_file_name("export.txt")


def test_repeated_dst_hour_maps_to_distinct_utc_times() -> None:
    local = pd.Series(pd.to_datetime(["2025-10-26 01:45", "2025-10-26 02:00", "2025-10-26 02:00", "2025-10-26 03:00"]))
    utc = local_to_utc(local, "Europe/Berlin")
    assert list(utc.dt.strftime("%H:%M")) == ["23:45", "00:00", "01:00", "02:00"]


def test_price_export_parses_dst_day(cfg) -> None:
    df = parse_smard_csv(PRICE_FILE, cfg, utc_now())
    assert len(df) == 24
    assert df["ts_utc"].is_unique
    assert df["ts_utc"].iloc[0] == pd.Timestamp("2025-10-25 22:00")    # 00:00 CEST
    assert (df["ts_utc"].diff().dropna() == pd.Timedelta(minutes=15)).all()
    assert set(df["series"]) == {"Deutschland/Luxemburg"}
    assert set(df["unit"]) == {"€/MWh"}
    assert df["value"].iloc[0] == pytest.approx(7.17)


def test_generation_export_reads_units_and_missing(cfg) -> None:
    df = parse_smard_csv(GEN_FILE, cfg, utc_now())
    assert set(df["unit"]) == {"MWh"}
    wind = df[df["series"] == "Wind Onshore"]["value"]
    assert wind.iloc[0] == pytest.approx(2270.30)                       # "2.270,30"
    assert df[df["series"] == "Kernenergie"]["value"].isna().all()      # "-"


def test_load_is_idempotent_and_skips_foreign_files(con, cfg, tmp_path) -> None:
    for f in (PRICE_FILE, GEN_FILE):
        shutil.copy(f, tmp_path / f.name)
    (tmp_path / "export.csv").write_text("not smard", encoding="utf-8")
    cfg = replace(cfg, smard=replace(cfg.smard, manual_folder=str(tmp_path)))
    st = Stage("t")
    load_manual_files(con, cfg, st)
    n = con.execute("SELECT count(*) FROM raw.smard").fetchone()[0]
    assert n == 24 + 3 * 12
    load_manual_files(con, cfg, st)
    assert con.execute("SELECT count(*) FROM raw.smard").fetchone()[0] == n
    assert any("export.csv" in w for w in st.warnings)


def test_empty_folder_is_fine(con, cfg, tmp_path) -> None:
    cfg = replace(cfg, smard=replace(cfg.smard, manual_folder=str(tmp_path / "missing")))
    st = Stage("t")
    assert load_manual_files(con, cfg, st) == 0
    assert st.warnings == []
