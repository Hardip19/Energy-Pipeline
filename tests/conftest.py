"""Shared fixtures: config, in-memory database and an HTTP client that never sleeps."""

from __future__ import annotations

from pathlib import Path

import duckdb
import pytest

from pipeline.config import Config, load_config
from pipeline.db import connect, init_schema
from pipeline.http import HttpClient

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).resolve().parent / "fixtures"


@pytest.fixture
def cfg() -> Config:
    return load_config(ROOT / "config" / "settings.yaml")


@pytest.fixture
def con() -> duckdb.DuckDBPyConnection:
    c = connect(":memory:")
    init_schema(c)
    return c


class FakeClock:
    """Clock that only advances when ``sleep`` is called; records every sleep."""

    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def client(cfg: Config, clock: FakeClock) -> HttpClient:
    return HttpClient(cfg.http, sleep=clock.sleep, clock=clock)
