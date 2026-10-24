"""Basic checks that the project skeleton works."""

from __future__ import annotations

from pipeline.db import connect, init_schema


def test_schema_creates_all_tables() -> None:
    con = connect(":memory:")
    init_schema(con)
    tables = {
        f"{s}.{t}"
        for s, t in con.execute(
            "SELECT table_schema, table_name FROM information_schema.tables"
        ).fetchall()
    }
    assert {"raw.prices", "raw.power", "raw.weather", "ops.run_log"} <= tables


def test_init_schema_is_repeatable() -> None:
    con = connect(":memory:")
    init_schema(con)
    init_schema(con)


def test_connect_creates_parent_folder(tmp_path) -> None:
    db_file = tmp_path / "sub" / "energy.duckdb"
    con = connect(db_file)
    init_schema(con)
    con.close()
    assert db_file.exists()
