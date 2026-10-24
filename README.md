# energy-pipeline

Automated data pipeline for the German electricity market (capstone project).

## Setup

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
```

## Run

```bash
python -m pipeline.run   # creates data/energy.duckdb and logs a run
pytest                   # runs the tests
```
