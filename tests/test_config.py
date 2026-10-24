"""Tests for loading the YAML config."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
import yaml

from pipeline.config import load_config

REPO_CONFIG = Path(__file__).resolve().parents[1] / "config" / "settings.yaml"


def test_repo_config_loads() -> None:
    cfg = load_config(REPO_CONFIG)
    assert cfg.market.bidding_zone == "DE-LU"
    assert cfg.market.start_date == date(2018, 10, 1)
    assert cfg.energy_charts.generation_unit == "MW"
    assert all(len(s.id) == 5 for s in cfg.dwd.stations)


def test_unknown_dwd_folder_is_rejected(tmp_path) -> None:
    raw = yaml.safe_load(REPO_CONFIG.read_text(encoding="utf-8"))
    raw["dwd"]["folders"] = ["recent", "now"]
    bad = tmp_path / "bad.yaml"
    bad.write_text(yaml.safe_dump(raw), encoding="utf-8")
    with pytest.raises(ValueError, match="dwd.folders"):
        load_config(bad)
