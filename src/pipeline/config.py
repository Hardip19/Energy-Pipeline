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
class SmardConfig:
    manual_folder: str
    encoding: str
    price_file_category: str
    price_series: str
    price_unit: str


@dataclass(frozen=True)
class CleanConfig:
    price_quarter_hour_from: date
    dwd_missing_value: float
    dwd_source_priority: tuple[str, ...]
    min_stations_for_mean: int
    holiday_states: tuple[str, ...]
    power_columns: dict[str, str]


@dataclass(frozen=True)
class QualityConfig:
    ranges: dict[str, tuple[float, float]]
    max_gap_hours_fail: int
    out_of_range_fail_fraction: float
    max_age_hours: dict[str, float]
    coverage_window_days: int
    block_analysis_on_fail: bool


@dataclass(frozen=True)
class AnalysisConfig:
    output_dir: str
    recent_days: int
    regression_recent_start: date
    hac_maxlags: int
    flex_load_mw: float
    flex_duration_hours: int
    flex_baseline_start_hour: int
    flex_max_shift_hours: int
    forecast_train_start: date
    forecast_test_weeks: int
    forecast_max_iter: int
    forecast_learning_rate: float
    random_seed: int
    health_window_days: int


@dataclass(frozen=True)
class Config:
    db_path: str
    market: MarketConfig
    energy_charts: EnergyChartsConfig
    dwd: DwdConfig
    ingestion: IngestionConfig
    http: HttpConfig
    smard: SmardConfig
    clean: CleanConfig
    quality: QualityConfig
    analysis: AnalysisConfig


def _parse(raw: dict[str, Any]) -> Config:
    m, ec, dwd = raw["market"], raw["energy_charts"], raw["dwd"]
    cl, q, a = raw["clean"], raw["quality"], raw["analysis"]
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
        smard=SmardConfig(**raw["smard"]),
        clean=CleanConfig(
            price_quarter_hour_from=_date(cl["price_quarter_hour_from"]),
            dwd_missing_value=float(cl["dwd_missing_value"]),
            dwd_source_priority=tuple(cl["dwd_source_priority"]),
            min_stations_for_mean=int(cl["min_stations_for_mean"]),
            holiday_states=tuple(cl["holiday_states"]),
            power_columns=dict(cl["power_columns"]),
        ),
        quality=QualityConfig(
            ranges={col: (float(lo), float(hi)) for col, (lo, hi) in q["ranges"].items()},
            max_gap_hours_fail=int(q["max_gap_hours_fail"]),
            out_of_range_fail_fraction=float(q["out_of_range_fail_fraction"]),
            max_age_hours={k: float(v) for k, v in q["max_age_hours"].items()},
            coverage_window_days=int(q["coverage_window_days"]),
            block_analysis_on_fail=bool(q["block_analysis_on_fail"]),
        ),
        analysis=AnalysisConfig(
            **{
                **a,
                "regression_recent_start": _date(a["regression_recent_start"]),
                "forecast_train_start": _date(a["forecast_train_start"]),
            }
        ),
    )


def _date(value: Any) -> date:
    return date.fromisoformat(str(value))


def load_config(path: str | Path = DEFAULT_CONFIG_PATH) -> Config:
    """Read and validate the YAML config file at ``path``."""
    with open(path, encoding="utf-8") as f:
        return _parse(yaml.safe_load(f))
