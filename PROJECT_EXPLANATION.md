# Energy Pipeline Project Explanation

This document explains the whole project, how it works, how to run it, and how to use it on your local machine.

## 1. What this project is

This project is an automated energy market data pipeline for Germany. It downloads energy market data, cleans it, validates it, stores it in a database, analyzes it, and produces results and charts.

The project focuses on:

- day-ahead electricity prices
- renewable generation data
- weather data
- market and quality checks
- analysis questions (Q1 to Q5)
- a dashboard to explore results

## 2. Project folder structure

Main structure:

```text
Pipeline/
├── README.md
├── pyproject.toml
├── requirements.txt
├── config/
│   └── settings.yaml
├── dashboard/
│   └── app.py
├── data/
│   ├── energy.duckdb
│   └── manual/
├── docs/
│   ├── findings.md
│   ├── scheduling.md
│   └── ...
├── logs/
├── outputs/
│   └── q1_price_patterns/
│   └── q2_regression/
│   └── q3_best_hours/
│   └── q4_forecast/
│   └── q5_pipeline_health/
├── scripts/
│   ├── run_daily.ps1
│   ├── run_daily.sh
│   ├── register_task.ps1
│   └── download_smard.py
├── src/
│   ├── check_sources.py
│   └── pipeline/
│       ├── __init__.py
│       ├── clean.py
│       ├── config.py
│       ├── db.py
│       ├── http.py
│       ├── quality.py
│       ├── run.py
│       ├── runlog.py
│       ├── ingest/
│       └── analysis/
├── tests/
│   ├── conftest.py
│   ├── helpers.py
│   └── ...
├── PROJECT_EXPLANATION.md
```

## 3. Key components

### a) Data ingestion

The pipeline fetches data from several sources:

- Energy-Charts API for electricity price data
- DWD weather data
- SMARD data backup/manual data
- internal configuration for holidays and market settings

This is handled in the `src/pipeline/ingest` folder.

### b) Data cleaning

The raw data is cleaned and normalized into consistent tables. This step ensures:

- timestamps are aligned
- hourly values are prepared
- missing values are handled properly
- data is ready for analysis and quality checks

Main file: `src/pipeline/clean.py`

### c) Quality checks

The project validates the loaded and cleaned data through a quality framework. It checks:

- missing data
- duplicates
- invalid value ranges
- freshness checks
- completeness
- other pipeline consistency conditions

Main file: `src/pipeline/quality.py`

### d) Database layer

The data is stored in DuckDB, which is a lightweight analytical database. This is efficient and easy for local data pipeline work.

Main file: `src/pipeline/db.py`

### e) Analysis

The project runs five analytical questions:

1. Q1: Price patterns by hour, weekday, and season
2. Q2: Price regression with renewable share
3. Q3: Best hours to shift flexible demand
4. Q4: Forecast comparison
5. Q5: Pipeline health and data quality summary

Files are under `src/pipeline/analysis/`.

### f) Dashboard

The dashboard is built with Streamlit and reads the generated data and outputs. It gives a user-friendly view of the results.

Main file: `dashboard/app.py`

## 4. How the pipeline runs

The main entry point is:

```bash
python -m pipeline.run
```

This command runs the full workflow:

1. ingest data
2. clean it
3. run data quality checks
4. run analyses
5. save outputs
6. finish with a run log result

## 5. How to run the project

### Step 1: Open terminal in the Pipeline folder

```bash
cd "c:\Users\hardi\Downloads\Energy Pipeline\Pipeline"
```

### Step 2: Use the project virtual environment

The project uses a virtual environment in `.venv` inside the Pipeline folder.

Activate it using:

```bash
.\.venv\Scripts\Activate.ps1
```

### Step 3: Run the pipeline

```bash
python -m pipeline.run
```

This may take some time the first run because it loads a larger historical dataset.

## 6. How to run the dashboard

From the same folder:

```bash
.\.venv\Scripts\python.exe -m streamlit run dashboard/app.py
```

Then open the reported local URL, usually:

```text
http://localhost:8501
```

If you want it accessible on the local network, run:

```bash
.\.venv\Scripts\python.exe -m streamlit run dashboard/app.py --server.address 0.0.0.0 --server.port 8501
```

Then you can access it via the machine's local IP, for example:

```text
http://192.168.0.106:8501
```

## 7. Why Python version matters

This project is tested with Python 3.10. Using newer versions like Python 3.14 may fail due to dependency compatibility problems.

The environment used for a working run is:

```bash
Python 3.10
```

This is important because some packages used by the project are not fully compatible with Python 3.14 when installed in this environment.

## 8. Dependency installation

The dependencies are listed in:

```text
requirements.txt
```

To install them:

```bash
pip install -r requirements.txt
```

The project also includes an editable install so the module `pipeline` can be imported across the project.

## 9. What the outputs are

After running the pipeline, the project writes results into:

```text
outputs/
```

This includes files like:

- `q1_price_patterns/`
- `q2_regression/`
- `q3_best_hours/`
- `q4_forecast/`
- `q5_pipeline_health/`

These contain:

- conclusion reports
- CSV tables
- summary files
- charts and metrics

## 10. Data quality and health checks

The project has a strong emphasis on pipeline reliability. It writes a run log and checks if stages succeed, fail, or warn.

This helps answer:

- Did the pipeline fetch all needed data?
- Were there missing or invalid records?
- Did the analysis run on good-quality data?
- Was the project healthy in the last run?

## 11. Why DuckDB is used

DuckDB is used because it is excellent for local analytical workloads and works well for a project like this where data is large enough for analytics but not large enough for a full enterprise warehouse.

It stores the pipeline data in a single local database file:

```text
data/energy.duckdb
```

## 12. The project purpose in plain English

The project turns raw public energy and weather data into actionable insights about the electricity market. It answers questions such as:

- when are prices lowest?
- how does renewable generation affect price levels?
- when is the cheapest time to shift flexible loads?
- how accurate is a price forecasting model?
- is the pipeline healthy and working properly?

## 13. Recommended workflow

For day-to-day use, the usual path is:

1. go to the Pipeline folder
2. activate the virtual environment
3. run the pipeline
4. inspect generated outputs
5. open the dashboard to visualize the results

## 14. Important commands summary

Run pipeline:

```bash
cd "c:\Users\hardi\Downloads\Energy Pipeline\Pipeline"
.\.venv\Scripts\Activate.ps1
python -m pipeline.run
```

Run dashboard:

```bash
cd "c:\Users\hardi\Downloads\Energy Pipeline\Pipeline"
.\.venv\Scripts\python.exe -m streamlit run dashboard/app.py
```

Run dashboard on LAN:

```bash
cd "c:\Users\hardi\Downloads\Energy Pipeline\Pipeline"
.\.venv\Scripts\python.exe -m streamlit run dashboard/app.py --server.address 0.0.0.0 --server.port 8501
```

Install dependencies:

```bash
cd "c:\Users\hardi\Downloads\Energy Pipeline\Pipeline"
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## 15. Final note

This project is a complete end-to-end data engineering and analytics workflow. It includes the data sources, the ingestion pipeline, database storage, cleaning, quality validation, analysis, reporting, and a dashboard for visualizing results.

It is designed to work as a local pipeline project, and it can be run repeatedly as new data becomes available.
