"""Loaders that download each source and write it unchanged to the raw schema."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Iterator

import duckdb


def date_chunks(start: date, end: date, days: int) -> Iterator[tuple[date, date]]:
    """Split the inclusive range ``start..end`` into inclusive chunks of ``days`` days."""
    if days < 1:
        raise ValueError("chunk size must be at least one day")
    current = start
    while current <= end:
        chunk_end = min(current + timedelta(days=days - 1), end)
        yield current, chunk_end
        current = chunk_end + timedelta(days=1)


def latest_date(con: duckdb.DuckDBPyConnection, sql: str, params: list | None = None) -> date | None:
    """Run ``sql`` (which must return one timestamp) and return its date, or None."""
    value = con.execute(sql, params or []).fetchone()[0]
    return value.date() if value is not None else None


def plan_window(
    latest: date | None,
    start_date: date,
    end: date,
    overlap_days: int,
    full: bool = False,
    start_override: date | None = None,
) -> tuple[date, date]:
    """Choose the date range for an incremental or full load.

    - ``start_override`` wins if given.
    - ``full`` or an empty table starts at ``start_date``.
    - Otherwise start ``overlap_days`` before the newest stored date, so a
      partial last day is completed and revisions are picked up.
    """
    if start_override is not None:
        start = start_override
    elif full or latest is None:
        start = start_date
    else:
        start = max(latest - timedelta(days=overlap_days), start_date)
    return start, end
