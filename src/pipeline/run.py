"""Pipeline entry point. For now it creates the database and logs one empty run."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from pipeline.db import connect, init_schema

DB_PATH = "data/energy.duckdb"


def main() -> None:
    con = connect(DB_PATH)
    init_schema(con)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    con.execute(
        "INSERT INTO ops.run_log VALUES (?, 'run', 'success', 0, NULL, ?, ?)",
        [uuid.uuid4().hex, now, now],
    )
    print("Database ready, empty run logged.")


if __name__ == "__main__":
    main()
