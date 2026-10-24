#!/usr/bin/env sh
# Daily pipeline run for cron on macOS/Linux (see docs/scheduling.md).
# Example crontab line (14:30 every day; set the machine's time zone or adjust):
#   30 14 * * * /path/to/energy-pipeline/scripts/run_daily.sh
set -eu
KEEP_DAYS=30
REPO="$(cd "$(dirname "$0")/.." && pwd)"
mkdir -p "$REPO/logs"
LOG="$REPO/logs/run_$(date +%Y-%m-%d_%H%M).log"
cd "$REPO"
status=0
"$REPO/.venv/bin/python" -m pipeline.run >>"$LOG" 2>&1 || status=$?
find "$REPO/logs" -name 'run_*.log' -mtime +"$KEEP_DAYS" -delete
exit "$status"
