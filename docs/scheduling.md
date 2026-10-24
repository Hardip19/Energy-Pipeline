# Scheduling the daily run

The pipeline is one command (`python -m pipeline.run`) and is safe to run any
number of times: loads are idempotent, so a repeated or overlapping run never
creates duplicates. What has to be decided is *where* it runs and how the
database file `data/energy.duckdb` (about 450 MB) survives between runs.

## When

**14:30 Berlin time, daily.** The day-ahead auction result for the next day is
published around 13:00; DWD publishes the previous day's observations in the
morning; Energy-Charts power data is near real time. An incremental run takes
about a minute.

## Options

| | Local: Task Scheduler (Windows) / cron (macOS, Linux) | GitHub Actions (scheduled workflow) |
|---|---|---|
| Where it runs | Your own computer | A fresh GitHub-hosted virtual machine each time |
| Database between runs | **Simply stays on disk** in `data/` | **Lost after every run** unless it is stored somewhere: cache, artifact, release asset or external storage |
| Needs | The PC switched on around the run time (a missed run is caught up when it is on again) | A GitHub repository; free minutes are ample for 1-2 min a day |
| Dashboard | Reads the same file directly | Needs the database downloaded first, or a hosted database |
| Failure visibility | `logs/` folder and `ops.run_log` | GitHub's run history and e-mail on failure |
| Effort | One command to register | Workflow file plus a persistence strategy |

### How the database would persist on GitHub Actions

- **actions/cache:** save `data/energy.duckdb` under a key such as
  `db-${{ github.run_id }}` and restore with the prefix `db-`. Simple, but a
  cache is *not* a backup: GitHub evicts caches unused for 7 days and when a
  repository exceeds 10 GB. A lost cache means a 25-minute backfill.
- **Artifact or release asset:** upload the file after each run and download
  it at the start of the next. More durable, but 450 MB moves twice a day, and
  artifacts expire (90 days by default).
- **Committing the file to git:** not an option. Git is not made for a
  450 MB binary that changes daily, and GitHub rejects files over 100 MB.
- **External database (e.g. a hosted Postgres or MotherDuck):** the clean
  solution for a production system, but it adds an account, credentials as
  GitHub secrets, and a second database dialect. That is beyond this project.

## Decision: local Task Scheduler

The database is a single local file and the dashboard reads it locally, so a
local scheduler keeps everything in one place with no copying. The one real
downside, that the PC must be on, is softened by `-StartWhenAvailable`: a
missed run starts as soon as the PC is back on. Q5 (pipeline health) will show
any day without a successful run. GitHub Actions is still used, but for what
it does best: running the tests on every push (`.github/workflows/tests.yml`).

## Set it up (Windows)

```powershell
# once, from the repository root
powershell -ExecutionPolicy Bypass -File scripts\register_task.ps1

# check it
Get-ScheduledTask -TaskName energy-pipeline-daily | Get-ScheduledTaskInfo

# run it now, without waiting for 14:30
Start-ScheduledTask -TaskName energy-pipeline-daily

# remove it
Unregister-ScheduledTask -TaskName energy-pipeline-daily -Confirm:$false
```

Each run writes `logs/run_<date>_<time>.log`; logs older than 30 days are
deleted. `ops.run_log` keeps the full history inside the database.

## Set it up (macOS / Linux)

```bash
chmod +x scripts/run_daily.sh
crontab -e     # add:  30 14 * * * /full/path/to/energy-pipeline/scripts/run_daily.sh
```

## Running the dashboard while the schedule runs

DuckDB allows one writing process at a time. The dashboard opens the file
read-only for each query and closes it straight away, so normally both work
side by side. If the dashboard happens to query during the minute the pipeline
writes, it shows a "cannot read" message; reload after the run.
