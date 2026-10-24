"""Load SMARD CSV exports from ``data/manual/`` (the fallback source).

Format checked on real exports (2026-10-24):

- ``;`` separator, UTF-8 with BOM, CRLF line endings.
- Header: ``Datum von;Datum bis;<series> [<unit>] <resolution note>;...``.
- Numbers in German style (``11.299,82``); ``-`` means missing.
- ``Datum von`` is Berlin local time without offset. On the day daylight
  saving ends, 02:00-02:45 appears twice; only the row order tells summer
  time (first) from winter time (second).
- Units differ between exports: market generation is MWh per interval,
  power plant data is MW. The unit is therefore read from each column.
- File names look like ``<category>_<from yyyymmddHHMM>_<to>_<resolution>.csv``.
"""

from __future__ import annotations

import re
from pathlib import Path

import duckdb
import pandas as pd

from pipeline.config import Config
from pipeline.db import upsert
from pipeline.runlog import Stage, utc_now

SOURCE = "smard"
_COLUMN = re.compile(r"^(?P<series>.+?) \[(?P<unit>[^\]]+)\]\s*(?P<resolution>.*)$")
_FILE = re.compile(r"^(?P<category>.+?)_(?P<start>\d{12})_(?P<end>\d{12})_(?P<resolution>[^_.]+)\.csv$")


def parse_file_name(name: str) -> tuple[str, str]:
    """Return (category, resolution) from a SMARD export file name."""
    m = _FILE.match(name)
    if not m:
        raise ValueError(f"not a SMARD export file name: {name!r}")
    return m["category"], m["resolution"]


def local_to_utc(local: pd.Series, timezone: str) -> pd.Series:
    """Convert naive Berlin local times to naive UTC.

    Repeated local times (end of daylight saving) are resolved by order:
    the first occurrence is summer time. Times that do not exist (start of
    daylight saving) cannot occur in SMARD files and raise an error.
    """
    first = ~local.duplicated(keep="first")
    is_dst = first & local.duplicated(keep=False)  # first of a repeated pair -> summer time
    localized = local.dt.tz_localize(timezone, ambiguous=is_dst.to_numpy(), nonexistent="raise")
    return localized.dt.tz_convert("UTC").dt.tz_localize(None)


def parse_smard_csv(path: Path, cfg: Config, loaded_at) -> pd.DataFrame:
    """Parse one SMARD export into long-format rows for ``raw.smard``."""
    category, resolution = parse_file_name(path.name)
    df = pd.read_csv(path, sep=";", encoding=cfg.smard.encoding, decimal=",", thousands=".",
                     na_values="-", dtype={"Datum von": str, "Datum bis": str})
    if "Datum von" not in df.columns:
        raise ValueError(f"{path.name}: no 'Datum von' column; not a SMARD export")
    local = pd.to_datetime(df["Datum von"], format="%d.%m.%Y %H:%M")
    ts_utc = local_to_utc(local, cfg.market.timezone)
    frames = []
    for col in df.columns[2:]:
        m = _COLUMN.match(col)
        if not m:
            raise ValueError(f"{path.name}: unexpected column header {col!r}")
        frames.append(
            pd.DataFrame(
                {
                    "source": SOURCE,
                    "category": category,
                    "series": m["series"],
                    "unit": m["unit"],
                    "resolution": resolution,
                    "ts_utc": ts_utc,
                    "value": pd.to_numeric(df[col], errors="raise").astype("float64"),
                    "file_name": path.name,
                    "loaded_at": loaded_at,
                }
            )
        )
    return pd.concat(frames, ignore_index=True)


def load_manual_files(con: duckdb.DuckDBPyConnection, cfg: Config, stage: Stage) -> int:
    """Load every SMARD CSV in the manual folder. An empty folder is not an error."""
    folder = Path(cfg.smard.manual_folder)
    files = sorted(folder.glob("*.csv")) if folder.exists() else []
    total = 0
    for path in files:
        try:
            parse_file_name(path.name)
        except ValueError:
            stage.warn(f"skipped {path.name}: file name is not in SMARD's export format")
            continue
        total += upsert(con, "raw.smard", parse_smard_csv(path, cfg, utc_now()))
        stage.rows_loaded = total
    return total
