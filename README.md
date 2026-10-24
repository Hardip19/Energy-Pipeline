# energy-pipeline

An automated data pipeline for the German electricity market (capstone
project). Every day it loads day-ahead prices, power generation and weather
data, cleans and checks them, stores everything in one DuckDB database, and
refreshes the answers to five questions:

1. How do prices change by hour, weekday and season?
2. How strongly does the share of renewable power move the price?
3. When is the best time to run flexible electricity use?
4. Can tomorrow's hourly prices be forecast better than a simple rule?
5. Does the pipeline run reliably?

Results with charts: [docs/findings.md](docs/findings.md). A Streamlit
dashboard shows them interactively.

## Quick start (fresh clone)

Requires Python 3.9 or newer and internet access. No API keys are needed.

```bash
git clone <repository-url> energy-pipeline
cd energy-pipeline
python -m venv .venv
# Windows: .venv\Scripts\activate      macOS/Linux: source .venv/bin/activate
python -m pip install --upgrade pip # Python 3.9 ships pip 21.1, too old for the editable install
pip install -r requirements.txt

python -m pipeline.run              # load, clean, check, analyse (one command)
streamlit run dashboard/app.py      # dashboard at http://localhost:8501
pytest                              # 65 tests, no internet needed
```

The **first run is a full backfill from 2018-10-01 and takes about 25
minutes**, mostly because the price API is rate limited. Later runs only
fetch the last few days and take about a minute. The database grows to about
450 MB.

The run log ends with one line per stage, for example:

```
ingest_prices        success  rows=292
ingest_power         success  rows=5943
ingest_weather       success  rows=79200
ingest_smard         success  rows=0
clean                success  rows=708327
quality              success  rows=19
q1_price_patterns    success  rows=0
...
run 06d643c9... finished: success
```

## Architecture

```
 Energy-Charts API ──┐  prices (EUR/MWh), 21-22 power series (MW, %)
 DWD open data ──────┤  hourly temperature, 6 city stations
 SMARD CSV (manual) ─┤  fallback for prices
 holidays package ───┘  public holidays, 16 states
          │
          ▼  ingest: chunked requests, timeouts, retries + backoff, Retry-After,
          │          idempotent upserts, source + loaded_at on every row
   raw.prices  raw.power  raw.weather  raw.smard          (unchanged copies)
          │
          ▼  clean: hourly, keyed on UTC, Berlin calendar, DST-safe,
          │         holidays joined, SMARD fills missing price hours
   clean.prices_hourly  clean.power_hourly  clean.weather_hourly
   clean.temperature_hourly  clean.holidays  clean.hourly  (analysis table)
          │
          ▼  quality: 19 checks (duplicates, gaps, ranges, freshness, coverage)
          │           pass / warn / fail -> ops.dq_results, outputs/dq_report.md
          │           a failure stops the analysis stages
          ▼  analysis: Q1-Q5, each writes CSV + PNG + conclusion.md
   analysis.q1_* ... analysis.q5_*        outputs/qN_*/
          │
          ▼
   Streamlit dashboard (read-only)

 ops.run_log: one row per run and per stage (status, rows, error message)
```

Every stage is logged. If one source fails, the other sources still load and
the run is marked `failed`. A run that is killed mid-way is marked
`abandoned` by the next run.

## Project layout

```
config/settings.yaml          all settings: dates, stations, units, limits, thresholds
src/pipeline/
  run.py                      entry point: python -m pipeline.run
  config.py  db.py  http.py  runlog.py
  ingest/                     energy_charts.py  dwd.py  smard.py
  clean.py                    hourly clean tables
  quality.py                  data-quality checks
  analysis/                   q1_price_patterns.py ... q5_pipeline_health.py, style.py
src/check_sources.py          quick pass/fail check of every source
dashboard/app.py              Streamlit app
scripts/                      run_daily.ps1, register_task.ps1, run_daily.sh, download_smard.py
tests/                        pytest suite with mocked HTTP and fixtures cut from real responses
docs/                         findings, source findings, scheduling, week-1 checklist
data/                         energy.duckdb (not in git); manual/ for SMARD CSVs
outputs/                      generated charts, tables and conclusions (not in git)
```

## Commands

```bash
python -m pipeline.run                         # incremental run of everything
python -m pipeline.run --full                  # reload all history from market.start_date
python -m pipeline.run --sources prices power  # only some sources (prices power weather smard)
python -m pipeline.run --start 2026-01-01 --end 2026-01-31
python -m pipeline.run --skip-ingest           # only clean, check and analyse stored data
python -m pipeline.run --skip-analysis         # stop after the quality checks
python -m pipeline.analysis.q2_regression      # run one analysis on its own (q1 ... q5)
python src/check_sources.py                    # pass/fail check of all sources
python scripts/download_smard.py --start 2025-10-01 --end 2025-10-31 --what prices
```

Exit code is 1 if any stage failed, so a scheduler can detect failures.

## Configuration

Everything that could be a "magic number" is in
[config/settings.yaml](config/settings.yaml), with a comment saying where it
comes from: bidding zone, start date, weather stations, the generation unit
(MW, taken from the API documentation), request chunk size, timeouts and
retry limits (measured rate limit), plausible value ranges, freshness limits
and the analysis parameters (load-shifting scenario, forecast test window).
No secrets are needed; all sources are open.

## Scheduling

A daily run at 14:30 with Windows Task Scheduler (or cron on macOS/Linux):

```powershell
powershell -ExecutionPolicy Bypass -File scripts\register_task.ps1
```

[docs/scheduling.md](docs/scheduling.md) compares this with GitHub Actions and
explains how the database file would persist in each case. GitHub Actions
runs the test suite on every push (`.github/workflows/tests.yml`).

## Key design decisions

- **Raw data is never changed.** Every raw row keeps the source's own values
  (including DWD's `-999` marker) plus `source` and `loaded_at`, so every
  result can be rebuilt.
- **Idempotent loads.** Raw tables have natural primary keys and loads use
  `INSERT OR REPLACE`, so re-running a window never duplicates rows. Each
  incremental run re-reads the last 2 days to complete partial days.
- **UTC keys, local analysis.** Clean tables are keyed on the UTC hour.
  Germany's offset is always a whole number of hours, so daylight-saving days
  simply have 23 or 25 local hours, with no ambiguous keys.
- **Hourly resolution.** Prices were hourly until 2025-09-30 and are 15-minute
  since; weather is hourly. Hourly means of the 15-minute values give one
  consistent series for the whole history.
- **Clean tables are rebuilt each run** (about 3 seconds), so they cannot drift
  out of sync with raw.
- **A failed data-quality check blocks the analysis**, so no conclusion is
  built on data known to be broken. Q5 still runs and reports the problem.

## Limitations

- Q2 shows associations, not causes. Fuel and CO2 prices, cross-border flows
  and outages are not in the data; year-month effects absorb only their slow
  movements.
- Q3 savings use past prices and ignore network charges and taxes; they are
  not a promise about future savings.
- Q4 uses lagged actuals instead of the wind, solar and load forecasts that
  traders use, so it understates what a production forecast can do.
- The Energy-Charts API has no documented rate limit or uptime guarantee; the
  limits in the config were measured on 2026-10-24. The SMARD download
  endpoint is undocumented and sits behind a firewall, so the fallback works
  from manually saved files.
- The national temperature is a plain average of six city stations, not a
  population- or demand-weighted one.
- DuckDB allows one writing process; the dashboard can show a "cannot read"
  message during the minute a run is writing.

## Data sources and licences

- **Energy-Charts API**, Fraunhofer ISE: api.energy-charts.info. DE-LU prices
  are CC BY 4.0 from Bundesnetzagentur | SMARD.de (stated in each response).
- **SMARD**, Bundesnetzagentur: smard.de, CC BY 4.0.
- **Deutscher Wetterdienst** open data: opendata.dwd.de (DWD terms of use).
- **holidays** Python package: pypi.org/project/holidays.

What was tested about each source: [docs/source_findings.md](docs/source_findings.md).
