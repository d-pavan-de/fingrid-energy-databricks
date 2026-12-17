"""Fingrid open data -> newline-delimited JSON files for the Databricks landing Volume.

One file per dataset per month: data/landing/dataset_id=<id>/fingrid_<id>_<YYYY-MM>.json
Each line is one API row: {"datasetId", "startTime", "endTime", "value"} (times in UTC).
The API key is read from the FINGRID_API_KEY environment variable, never from the repo.
"""

import argparse
import json
import os
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import requests

API_URL = "https://data.fingrid.fi/api/datasets/{dataset_id}/data"
DATASETS = [124, 74, 165]  # consumption, production, consumption forecast
PAGE_SIZE = 10000          # one month of 15-min rows is about 3,000
SLEEP_SECONDS = 3          # API limit: 1 request per 2 s per key
MAX_RETRIES = 5

def month_windows(start: datetime, end: datetime):
    """Yield (window_start, window_end) month by month; the last window ends at `end`."""
    current = start
    while current < end:
        if current.month == 12:
            next_month = current.replace(year=current.year + 1, month=1, day=1)
        else:
            next_month = current.replace(month=current.month + 1, day=1)
        yield current, min(next_month, end)
        current = next_month


def get_page(session, dataset_id, window_start, window_end, page):
    """One API call with retry on 429 (rate limit) and 5xx (server errors)."""
    params = {
        "startTime": window_start.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "endTime": window_end.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "format": "json",
        "pageSize": PAGE_SIZE,
        "page": page,
        "sortOrder": "asc",
    }
    for attempt in range(1, MAX_RETRIES + 1):
        time.sleep(SLEEP_SECONDS)
        response = session.get(API_URL.format(dataset_id=dataset_id), params=params, timeout=60)
        if response.status_code == 200:
            return response.json()
        if response.status_code == 429 or response.status_code >= 500:
            wait = int(response.headers.get("Retry-After", 0)) or 10 * attempt
            print(f"  HTTP {response.status_code}, retry {attempt}/{MAX_RETRIES} in {wait} s")
            time.sleep(wait)
            continue
        response.raise_for_status()  # other 4xx (e.g. 401 wrong key): stop at once
    raise RuntimeError(f"Dataset {dataset_id}: still failing after {MAX_RETRIES} retries")

def fetch_window(session, dataset_id, window_start, window_end):
    """All rows for one dataset and one month, following the pagination block."""
    rows, page = [], 1
    while True:
        body = get_page(session, dataset_id, window_start, window_end, page)
        rows.extend(body.get("data", []))
        pagination = body.get("pagination") or {}
        if not pagination.get("nextPage"):
            return rows
        page = pagination["nextPage"]


def main():
    parser = argparse.ArgumentParser(description="Download Fingrid datasets into monthly NDJSON files.")
    parser.add_argument("--start", default="2024-05-01", help="UTC start date, YYYY-MM-DD")
    parser.add_argument("--end", default=None, help="UTC end date, YYYY-MM-DD (default: now)")
    parser.add_argument("--datasets", type=int, nargs="+", default=DATASETS)
    parser.add_argument("--out", default="data/landing", help="local landing folder")
    args = parser.parse_args()

    api_key = os.environ.get("FINGRID_API_KEY")
    if not api_key:
        sys.exit("Set the FINGRID_API_KEY environment variable first.")

    start = datetime.strptime(args.start, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    end = (datetime.strptime(args.end, "%Y-%m-%d").replace(tzinfo=timezone.utc)
           if args.end else datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0))
    this_month = datetime.now(timezone.utc).strftime("%Y-%m")

    run_id = uuid.uuid4().hex[:8]
    out_root = Path(args.out)
    session = requests.Session()
    session.headers["x-api-key"] = api_key

    log = {"run_id": run_id, "started_utc": datetime.now(timezone.utc).isoformat(),
           "start": start.isoformat(), "end": end.isoformat(), "files": []}
    print(f"Run {run_id}: datasets {args.datasets}, {start:%Y-%m-%d} -> {end:%Y-%m-%d %H:%M} UTC")

    for dataset_id in args.datasets:
        folder = out_root / f"dataset_id={dataset_id}"
        folder.mkdir(parents=True, exist_ok=True)
        for window_start, window_end in month_windows(start, end):
            month = window_start.strftime("%Y-%m")
            path = folder / f"fingrid_{dataset_id}_{month}.json"
            # Finished months never change: skip them on a re-run. The current month is refetched.
            if path.exists() and month != this_month:
                print(f"  {dataset_id} {month}: already downloaded, skipped")
                continue
            rows = fetch_window(session, dataset_id, window_start, window_end)
            with path.open("w", encoding="utf-8") as f:
                for row in rows:
                    f.write(json.dumps(row) + "\n")
            print(f"  {dataset_id} {month}: {len(rows)} rows -> {path}")
            log["files"].append({"dataset_id": dataset_id, "month": month,
                                 "rows": len(rows), "file": str(path)})

    log["finished_utc"] = datetime.now(timezone.utc).isoformat()
    log["status"] = "success"
    log_dir = Path("data/run_logs")
    log_dir.mkdir(parents=True, exist_ok=True)
    (log_dir / f"run_{run_id}.json").write_text(json.dumps(log, indent=2), encoding="utf-8")
    total = sum(f["rows"] for f in log["files"])
    print(f"Run {run_id} done: {len(log['files'])} files, {total} rows. "
          f"Log: data/run_logs/run_{run_id}.json")


if __name__ == "__main__":
    main()