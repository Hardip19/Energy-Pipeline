"""Analysis of the clean tables: one module per research question.

Each module has ``run(con, cfg, now) -> str``: it reads ``clean.*`` (and
``ops.*`` for Q5), writes CSV files, PNG charts and a ``conclusion.md`` to
``outputs/qN_*/``, stores its result tables in the ``analysis`` schema for the
dashboard, and returns a one-line summary for the run log. Each module can
also be run on its own, e.g. ``python -m pipeline.analysis.q1_price_patterns``.
"""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path
from typing import Callable

import duckdb
import pandas as pd

from pipeline.config import Config, load_config
from pipeline.db import connect, init_schema, replace_table
from pipeline.runlog import utc_now

WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
SEASON_ORDER = ["winter", "spring", "summer", "autumn"]


def output_dir(cfg: Config, name: str) -> Path:
    """Folder ``outputs/<name>/``, created if needed."""
    path = Path(cfg.analysis.output_dir) / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def load_hourly(con: duckdb.DuckDBPyConnection, where: str = "TRUE", params: list | None = None) -> pd.DataFrame:
    """Read ``clean.hourly`` ordered by time."""
    return con.execute(f"SELECT * FROM clean.hourly WHERE {where} ORDER BY ts_utc", params or []).df()


def recent(df: pd.DataFrame, days: int, column: str = "price_eur_mwh") -> pd.DataFrame:
    """Rows of the last ``days`` days, counted back from the newest row with ``column``."""
    end = df.loc[df[column].notna(), "ts_utc"].max()
    return df[df["ts_utc"] > end - pd.Timedelta(days=days)]


def save(con: duckdb.DuckDBPyConnection, df: pd.DataFrame, out: Path, name: str) -> None:
    """Write ``df`` to ``out/<name>.csv`` and to the table ``analysis.<name>``."""
    df.to_csv(out / f"{name}.csv", index=False, float_format="%.4f")
    replace_table(con, f"analysis.{name}", df)


def write_conclusion(out: Path, title: str, body: str) -> None:
    (out / "conclusion.md").write_text(f"# {title}\n\n{body.strip()}\n", encoding="utf-8")


def quiet_libraries() -> None:
    """Hide chatty INFO messages from plotting libraries in the pipeline log."""
    for name in ("matplotlib", "PIL"):
        logging.getLogger(name).setLevel(logging.WARNING)


def cli_main(run: Callable[[duckdb.DuckDBPyConnection, Config, datetime], str]) -> None:
    """Run one analysis module against the configured database."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    quiet_libraries()
    cfg = load_config()
    con = connect(cfg.db_path)
    init_schema(con)
    try:
        print(run(con, cfg, utc_now()))
    finally:
        con.close()
