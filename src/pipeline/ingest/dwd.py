"""Ingest DWD hourly air temperature (TU) for the configured stations.

Facts checked on 2026-10-24:
- ``recent/`` has one ZIP per station named ``stundenwerte_TU_<id>_akt.zip``
  covering roughly the last 500 days.
- ``historical/`` has ``stundenwerte_TU_<id>_<from>_<to>_hist.zip``; the date
  range in the name changes, so the file is found from the folder listing.
- Each ZIP contains ``produkt_tu_stunde_*.txt``: ``;``-separated, columns
  STATIONS_ID;MESS_DATUM;QN_9;TT_TU;RF_TU;eor, MESS_DATUM as YYYYMMDDHH in
  UTC (since 2001 per the station metadata), -999 for missing values.
- The station list is fixed width in ISO-8859-1, but its dashed header line
  does not match the data columns, so it is parsed by whitespace instead.
"""

from __future__ import annotations

import io
import re
import zipfile
from datetime import date, timedelta

import duckdb
import pandas as pd

from pipeline.config import Config, Station
from pipeline.db import upsert
from pipeline.http import HttpClient
from pipeline.runlog import Stage, utc_now

SOURCE_PREFIX = "dwd_"
PRODUCT_COLUMNS = ["STATIONS_ID", "MESS_DATUM", "QN_9", "TT_TU", "RF_TU"]

_STATION_LINE = re.compile(
    r"^(?P<id>\d{5})\s+(?P<von>\d{8})\s+(?P<bis>\d{8})\s+(?P<hoehe>-?\d+)\s+"
    r"(?P<lat>-?[\d.]+)\s+(?P<lon>-?[\d.]+)\s+(?P<rest>.+?)\s*$"
)
_HREF = re.compile(r'href="(stundenwerte_TU_\d{5}_[^"/]+\.zip)"')


def parse_station_list(text: str) -> pd.DataFrame:
    """Parse the DWD station list into id, from/to dates, name and state."""
    rows = []
    for line in text.splitlines():
        m = _STATION_LINE.match(line)
        if not m:
            continue  # header, dashed line, blank lines
        parts = re.split(r"\s{2,}", m["rest"])
        rows.append(
            {
                "station_id": m["id"],
                "von_datum": pd.to_datetime(m["von"], format="%Y%m%d").date(),
                "bis_datum": pd.to_datetime(m["bis"], format="%Y%m%d").date(),
                "name": parts[0],
                "state": parts[1] if len(parts) > 1 else None,
            }
        )
    return pd.DataFrame(rows)


def list_zip_files(listing_html: str) -> list[str]:
    """Return the station ZIP file names linked from a DWD folder listing."""
    return sorted(set(_HREF.findall(listing_html)))


def find_station_file(files: list[str], station_id: str, folder: str) -> str | None:
    """Pick the ZIP for ``station_id`` in ``folder`` ('recent' or 'historical')."""
    suffix = "_akt.zip" if folder == "recent" else "_hist.zip"
    matches = [f for f in files if f.startswith(f"stundenwerte_TU_{station_id}_") and f.endswith(suffix)]
    return max(matches) if matches else None


def parse_station_zip(content: bytes) -> tuple[pd.DataFrame, str]:
    """Read the ``produkt_*`` file from a station ZIP. Values stay as in the file."""
    with zipfile.ZipFile(io.BytesIO(content)) as zf:
        names = [n for n in zf.namelist() if n.startswith("produkt_")]
        if len(names) != 1:
            raise ValueError(f"expected one produkt_* file in ZIP, found {names}")
        raw = zf.read(names[0]).decode("latin-1")
    df = pd.read_csv(io.StringIO(raw), sep=";", dtype=str, skipinitialspace=True)
    df.columns = [c.strip() for c in df.columns]
    missing = set(PRODUCT_COLUMNS) - set(df.columns)
    if missing:
        raise ValueError(f"DWD product file is missing columns {sorted(missing)}")
    df = df[PRODUCT_COLUMNS].apply(lambda col: col.str.strip())
    return df, names[0]


def to_raw_rows(df: pd.DataFrame, source: str, file_name: str, start_date: date, loaded_at) -> pd.DataFrame:
    """Shape product rows for ``raw.weather``, keeping rows from the day before ``start_date`` on.

    MESS_DATUM is UTC, and local midnight of ``start_date`` falls on the
    previous UTC day (22:00 or 23:00), so one extra day is kept.
    """
    df = df[df["MESS_DATUM"] >= (start_date - timedelta(days=1)).strftime("%Y%m%d00")]
    return pd.DataFrame(
        {
            "source": source,
            "station_id": df["STATIONS_ID"].str.zfill(5),
            "mess_datum": df["MESS_DATUM"],
            "ts_utc": pd.to_datetime(df["MESS_DATUM"], format="%Y%m%d%H"),
            "qn_9": pd.to_numeric(df["QN_9"]).astype("Int64"),
            "tt_tu": pd.to_numeric(df["TT_TU"]),
            "rf_tu": pd.to_numeric(df["RF_TU"]),
            "file_name": file_name,
            "loaded_at": loaded_at,
        }
    )


def active_stations(stations: tuple[Station, ...], station_list: pd.DataFrame, today: date,
                    max_age_days: int, stage: Stage) -> list[Station]:
    """Drop configured stations that are unknown or not updated within ``max_age_days``."""
    last_update = dict(zip(station_list["station_id"], station_list["bis_datum"]))
    cutoff = today - timedelta(days=max_age_days)
    keep = []
    for s in stations:
        if s.id not in last_update:
            stage.warn(f"station {s.id} ({s.city}) not in DWD station list; skipped")
        elif last_update[s.id] < cutoff:
            stage.warn(f"station {s.id} ({s.city}) last updated {last_update[s.id]}; skipped as stale")
        else:
            keep.append(s)
    return keep


def _has_rows(con: duckdb.DuckDBPyConnection, source: str, station_id: str) -> bool:
    return con.execute(
        "SELECT count(*) > 0 FROM raw.weather WHERE source = ? AND station_id = ?", [source, station_id]
    ).fetchone()[0]


def load_weather(con: duckdb.DuckDBPyConnection, client: HttpClient, cfg: Config, today: date,
                 stage: Stage, full: bool = False) -> int:
    """Load all configured, active stations from the configured DWD folders.

    The historical file changes about once a year, so it is only downloaded
    for a station that has no historical rows yet, or when ``full`` is set.
    The recent file is small and is downloaded on every run.
    """
    dwd = cfg.dwd
    station_text = client.get(f"{dwd.base_url}/recent/{dwd.station_list_file}").content.decode(
        dwd.station_list_encoding
    )
    stations = active_stations(dwd.stations, parse_station_list(station_text), today,
                               dwd.max_days_since_last_update, stage)
    total = 0
    for folder in dwd.folders:
        source = f"{SOURCE_PREFIX}{folder}"
        todo = [s for s in stations if full or folder == "recent" or not _has_rows(con, source, s.id)]
        if not todo:
            continue
        files = list_zip_files(client.get(f"{dwd.base_url}/{folder}/").text)
        for s in todo:
            file_name = find_station_file(files, s.id, folder)
            if file_name is None:
                stage.warn(f"no {folder} file for station {s.id} ({s.city})")
                continue
            content = client.get(f"{dwd.base_url}/{folder}/{file_name}").content
            product, product_name = parse_station_zip(content)
            rows = to_raw_rows(product, source, product_name, cfg.market.start_date, utc_now())
            total += upsert(con, "raw.weather", rows)
            stage.rows_loaded = total
    return total
