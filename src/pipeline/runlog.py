"""Write every run and every stage to ``ops.run_log``."""

from __future__ import annotations

import logging
import traceback
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Iterator

import duckdb

log = logging.getLogger(__name__)

SUCCESS, WARNING, FAILED, RUNNING, SKIPPED = "success", "warning", "failed", "running", "skipped"
# A run whose process died (killed, crash, power cut) and never wrote its end.
ABANDONED = "abandoned"
# Error messages are cut to this length so one huge traceback cannot bloat the log.
MAX_MESSAGE_CHARS = 2000


def utc_now() -> datetime:
    """Current time as a naive UTC datetime (the storage convention of this project)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


@dataclass
class Stage:
    """Handle that a stage uses to report rows loaded and non-fatal warnings."""

    name: str
    rows_loaded: int = 0
    warnings: list[str] = field(default_factory=list)
    status: str = RUNNING

    def warn(self, message: str) -> None:
        log.warning("[%s] %s", self.name, message)
        self.warnings.append(message)


class RunLogger:
    """Records one pipeline run.

    Usage::

        run = RunLogger(con)
        with run.stage("ingest_prices") as st:
            st.rows_loaded += load(...)
        run.finish()

    A failing stage is logged as ``failed`` with its error message and does
    not stop the following stages, so one broken source does not block the
    others. The overall run is ``failed`` if any stage failed, ``warning`` if
    any stage warned, else ``success``.
    """

    def __init__(self, con: duckdb.DuckDBPyConnection) -> None:
        self.con = con
        self.run_id = uuid.uuid4().hex
        self.stages: list[Stage] = []
        self.started_at = utc_now()
        self._close_abandoned()
        self._insert("run", RUNNING, self.started_at)

    def _close_abandoned(self) -> None:
        """Mark rows left 'running' by a dead process as 'abandoned'.

        DuckDB allows only one writing process, so while this run holds the
        database no other run can be alive: every 'running' row is stale.
        """
        n = self.con.execute("SELECT count(*) FROM ops.run_log WHERE status = ?", [RUNNING]).fetchone()[0]
        if n:
            self.con.execute(
                "UPDATE ops.run_log SET status = ?, error_message = ?, finished_at = ? WHERE status = ?",
                [ABANDONED, "process ended without finishing this stage (killed or crashed)", utc_now(), RUNNING],
            )
            log.warning("marked %d stale 'running' log rows as abandoned", n)

    def _insert(self, stage: str, status: str, started_at: datetime) -> None:
        self.con.execute(
            "INSERT INTO ops.run_log (run_id, stage, status, started_at) VALUES (?, ?, ?, ?)",
            [self.run_id, stage, status, started_at],
        )

    def _update(self, stage: str, status: str, rows: int, message: str | None) -> None:
        if message is not None:
            message = message[:MAX_MESSAGE_CHARS]
        self.con.execute(
            "UPDATE ops.run_log SET status = ?, rows_loaded = ?, error_message = ?, finished_at = ? "
            "WHERE run_id = ? AND stage = ?",
            [status, rows, message, utc_now(), self.run_id, stage],
        )

    @contextmanager
    def stage(self, name: str) -> Iterator[Stage]:
        """Context manager for one stage; exceptions are logged, not re-raised."""
        st = Stage(name)
        self.stages.append(st)
        self._insert(name, RUNNING, utc_now())
        try:
            yield st
        except Exception as exc:  # noqa: BLE001 - every failure must reach the log
            st.status = FAILED
            log.error("[%s] failed: %s", name, exc)
            message = f"{type(exc).__name__}: {exc}\n{traceback.format_exc(limit=3)}"
            self._update(name, FAILED, st.rows_loaded, message)
        else:
            st.status = WARNING if st.warnings else SUCCESS
            self._update(name, st.status, st.rows_loaded, "; ".join(st.warnings) or None)

    def skip(self, name: str, reason: str) -> None:
        """Record a stage that was deliberately not run."""
        st = Stage(name, status=SKIPPED)
        self.stages.append(st)
        self._insert(name, RUNNING, utc_now())
        self._update(name, SKIPPED, 0, reason)
        log.warning("[%s] skipped: %s", name, reason)

    def finish(self) -> str:
        """Write the overall run row and return its status."""
        statuses = {s.status for s in self.stages}
        status = FAILED if FAILED in statuses else WARNING if WARNING in statuses else SUCCESS
        failed = [s.name for s in self.stages if s.status == FAILED]
        message = f"failed stages: {', '.join(failed)}" if failed else None
        self._update("run", status, sum(s.rows_loaded for s in self.stages), message)
        return status
