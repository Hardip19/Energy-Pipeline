"""Load ``config/settings.yaml`` into typed, read-only dataclasses."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import yaml

DEFAULT_CONFIG_PATH = Path("config/settings.yaml")


@dataclass(frozen=True)
class Station:
    city: str
    id: str
    state: str


@dataclass(frozen=True)
class MarketConfig:
    bidding_zone: str
    country: str
    start_date: date
    timezone: str


@dataclass(frozen=True)
class EnergyChartsConfig:
    base_url: str
    generation_unit: str
    share_series: tuple[str, ...]
    share_unit: str
    expected_price_unit: str


@dataclass(frozen=True)
class DwdConfig:
    base_url: str
    station_list_file: str
    station_list_encoding: str
    folders: tuple[str, ...]
    max_days_since_last_update: int
    stations: tuple[Station, ...]


@dataclass(frozen=True)
class IngestionConfig:
    chunk_days: int
    reload_overlap_days: int
    price_days_ahead: int


@dataclass(frozen=True)
class HttpConfig:
    connect_timeout_seconds: float
    read_timeout_seconds: float
    max_retries: int
    backoff_base_seconds: float
    backoff_max_seconds: float
    min_interval_seconds: float
    user_agent: str


@dataclass(frozen=True)
class Config:
    db_path: str
    market: MarketConfig
    energy_charts: EnergyChartsConfig
    dwd: DwdConfig
    ingestion: IngestionConfig
    http: HttpConfig


def _parse(raw: dict[str, Any]) -> Config:
    m, ec, dwd = raw["market"], raw["energy_charts"], raw["dwd"]
    allowed_folders = {"historical", "recent"}
    if not set(dwd["folders"]) <= allowed_folders:
        raise ValueError(f"dwd.folders must be a subset of {sorted(allowed_folders)}")
    return Config(
        db_path=raw["database"]["path"],
        market=MarketConfig(
            bidding_zone=m["bidding_zone"],
            country=m["country"],
            start_date=date.fromisoformat(str(m["start_date"])),
            timezone=m["timezone"],
        ),
        energy_charts=EnergyChartsConfig(
            base_url=ec["base_url"].rstrip("/"),
            generation_unit=ec["generation_unit"],
            share_series=tuple(ec["share_series"]),
            share_unit=ec["share_unit"],
            expected_price_unit=ec["expected_price_unit"],
        ),
        dwd=DwdConfig(
            base_url=dwd["base_url"].rstrip("/"),
            station_list_file=dwd["station_list_file"],
            station_list_encoding=dwd["station_list_encoding"],
            folders=tuple(dwd["folders"]),
            max_days_since_last_update=int(dwd["max_days_since_last_update"]),
            stations=tuple(
                Station(city=city, id=str(s["id"]).zfill(5), state=s["state"])
                for city, s in dwd["stations"].items()
            ),
        ),
        ingestion=IngestionConfig(**raw["ingestion"]),
        http=HttpConfig(**raw["http"]),
    )


def load_config(path: str | Path = DEFAULT_CONFIG_PATH) -> Config:
    """Read and validate the YAML config file at ``path``."""
    with open(path, encoding="utf-8") as f:
        return _parse(yaml.safe_load(f))
