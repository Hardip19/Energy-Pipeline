"""Download SMARD market-data CSVs into data/manual/ (the fallback source).

    python scripts/download_smard.py --start 2025-10-01 --end 2025-10-31 --what prices

This sends the same request as the "Download" button of the SMARD download
centre (smard.de/home/downloadcenter/download-marktdaten). The endpoint and
the module IDs were read from SMARD's own page script and configuration file
(/app/chart_configuration/market_data_configuration.json) on 2026-10-24.
They are not a documented API and may change without notice; if a download
fails, use the website and save the CSV into data/manual/ by hand.

SMARD sits behind a firewall that rejects bursts of requests, so keep
downloads to a few files at a time. Each request waits ``PAUSE_SECONDS``.
"""

from __future__ import annotations

import argparse
import re
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

URL = "https://www.smard.de/nip-download-manager/nip/download/market-data"
PAUSE_SECONDS = 5
TIMEOUT_SECONDS = 120
# module IDs from SMARD's market_data_configuration.json
DATASETS = {
    "prices": ([8004169], "DE-LU"),                                          # day-ahead price DE-LU
    "generation": ([1001224, 1004066, 1004067, 1004068, 1001223, 1004069,    # actual generation, 12 types
                    1004071, 1004070, 1001226, 1001228, 1001227, 1001225], "DE"),
    "consumption": ([5000410, 5004387, 5005140, 5004359], "DE"),             # load, pumped storage, residual
}


def to_ms(day: date) -> int:
    """Local midnight in Berlin as epoch milliseconds (what the SMARD form sends)."""
    return int(datetime(day.year, day.month, day.day, tzinfo=ZoneInfo("Europe/Berlin")).timestamp() * 1000)


def download(what: str, start: date, end: date, resolution: str, out: Path) -> Path:
    modules, region = DATASETS[what]
    body = {"request_form": [{
        "moduleIds": modules, "region": region, "resolution": resolution, "format": "CSV",
        "timestamp_from": to_ms(start), "timestamp_to": to_ms(end + timedelta(days=1)),  # the form adds one day
        "type": "discrete", "language": "de",
    }]}
    r = requests.post(URL, json=body, timeout=TIMEOUT_SECONDS, headers={"User-Agent": "energy-pipeline-capstone/0.1"})
    r.raise_for_status()
    if not r.content.startswith(b"\xef\xbb\xbfDatum"):
        raise RuntimeError("SMARD did not return a CSV (probably the firewall page); try the website instead")
    name = re.findall(r'filename="?([^";]+)', r.headers.get("Content-Disposition", ""))
    path = out / (name[0] if name else f"{what}_{start:%Y%m%d}_{end:%Y%m%d}.csv")
    path.write_bytes(r.content)
    return path


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--start", type=date.fromisoformat, required=True)
    p.add_argument("--end", type=date.fromisoformat, required=True)
    p.add_argument("--what", nargs="+", choices=list(DATASETS), default=["prices"])
    p.add_argument("--resolution", default="quarterhour", choices=["quarterhour", "hour", "day"])
    p.add_argument("--out", default="data/manual")
    args = p.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    for i, what in enumerate(args.what):
        if i:
            time.sleep(PAUSE_SECONDS)
        print("saved", download(what, args.start, args.end, args.resolution, out))
    print("Load them with:  python -m pipeline.run --sources smard")
    return 0


if __name__ == "__main__":
    sys.exit(main())
