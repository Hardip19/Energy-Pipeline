"""Tests for run and stage logging."""

from __future__ import annotations

from pipeline.runlog import RunLogger


def _rows(con, run_id):
    return {
        stage: (status, rows, msg)
        for stage, status, rows, msg in con.execute(
            "SELECT stage, status, rows_loaded, error_message FROM ops.run_log WHERE run_id = ?",
            [run_id],
        ).fetchall()
    }


def test_successful_run_is_logged(con) -> None:
    run = RunLogger(con)
    with run.stage("a") as st:
        st.rows_loaded += 10
    with run.stage("b") as st:
        st.rows_loaded += 5
    assert run.finish() == "success"
    rows = _rows(con, run.run_id)
    assert rows["a"] == ("success", 10, None)
    assert rows["run"] == ("success", 15, None)


def test_failed_stage_does_not_stop_later_stages(con) -> None:
    run = RunLogger(con)
    with run.stage("broken") as st:
        st.rows_loaded += 3
        raise RuntimeError("source down")
    with run.stage("fine") as st:
        st.rows_loaded += 7
    assert run.finish() == "failed"
    rows = _rows(con, run.run_id)
    assert rows["broken"][0] == "failed"
    assert rows["broken"][1] == 3
    assert "RuntimeError: source down" in rows["broken"][2]
    assert rows["fine"][0] == "success"
    assert "broken" in rows["run"][2]


def test_warnings_mark_stage_and_run(con) -> None:
    run = RunLogger(con)
    with run.stage("weather") as st:
        st.warn("station 00001 is stale")
    assert run.finish() == "warning"
    assert _rows(con, run.run_id)["weather"] == ("warning", 0, "station 00001 is stale")


def test_stale_running_rows_are_marked_abandoned(con) -> None:
    dead = RunLogger(con)                 # simulates a process killed mid-run: never finishes
    with dead.stage("ingest_prices"):
        pass
    con.execute("UPDATE ops.run_log SET status = 'running' WHERE run_id = ?", [dead.run_id])
    RunLogger(con)
    statuses = {s for (s,) in con.execute("SELECT status FROM ops.run_log WHERE run_id = ?", [dead.run_id]).fetchall()}
    assert statuses == {"abandoned"}
