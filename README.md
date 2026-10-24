# energy-pipeline

Automated data pipeline for the German electricity market (capstone project).
Status: stage 1 (config and ingestion) done. Cleaning, analysis, dashboard and
scheduling follow.

## Setup

Requires Python 3.9 or newer.

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
```

## Run

```bash
python src/check_sources.py              # quick pass/fail check of every source
python -m pipeline.run                   # incremental load of all sources
python -m pipeline.run --full            # reload everything from market.start_date
python -m pipeline.run --sources prices  # only some sources
python -m pipeline.run --start 2026-01-01 --end 2026-01-31
pytest                                   # tests (HTTP is mocked, no internet needed)
```

The first run is a full backfill from 2018-10-01 and takes 20–30 minutes,
mostly because the price endpoint is rate limited. Later runs only fetch the
last few days.

## What gets loaded

| Table | Content | Key |
|---|---|---|
| `raw.prices` | Energy-Charts day-ahead prices, EUR/MWh (hourly before 2025-10-01, 15 min after) | source, bidding_zone, unix_seconds |
| `raw.power` | Energy-Charts public power, 21 series, long format, MW (share series in %) | source, country, series, unix_seconds |
| `raw.weather` | DWD hourly temperature/humidity for six city stations, recent and historical files | source, station_id, mess_datum |
| `ops.run_log` | One row per run and per stage: status, rows loaded, error message | run_id, stage |

Raw rows are stored exactly as downloaded plus `source` and `loaded_at`.
Re-running a load replaces rows with the same key, so there are no duplicates.

All settings (dates, stations, units, timeouts, retry limits) are in
[config/settings.yaml](config/settings.yaml). What was tested about each source is in
[docs/source_findings.md](docs/source_findings.md).

## Useful queries

```bash
python -c "import duckdb; print(duckdb.connect('data/energy.duckdb', read_only=True).sql('SELECT * FROM ops.run_log ORDER BY started_at DESC LIMIT 8'))"
```
