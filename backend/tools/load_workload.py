"""Submit a representative directory to an isolated running deployment."""

import argparse
import json
import os
from pathlib import Path
import time
import httpx


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("folder", type=Path)
    cli.add_argument("--api", default="http://localhost:8000")
    cli.add_argument("--timeout-minutes", type=float, default=90)
    args = cli.parse_args()
    files = sorted(args.folder.glob("*.pdf"))
    if not 5 <= len(files) <= 50:
        cli.error("Use a representative dataset of 5 to 50 distinct PDFs")
    started = time.monotonic()
    states = {}
    with httpx.Client(
        base_url=args.api,
        headers={"Authorization": "Bearer " + os.environ["BENCHMARK_TOKEN"]},
        timeout=120,
    ) as client:
        for path in files:
            with path.open("rb") as source:
                response = client.post(
                    "/api/newspapers/upload",
                    files={"file": (path.name, source, "application/pdf")},
                    data={"name": path.stem},
                )
            response.raise_for_status()
            states[response.json()["job_id"]] = None
        if len(states) != len(files):
            raise ValueError("Dataset contains duplicate PDFs")
        pending = set(states)
        while pending:
            if time.monotonic() - started > args.timeout_minutes * 60:
                raise TimeoutError(f"{len(pending)} jobs still pending")
            for key in list(pending):
                response = client.get("/api/jobs/" + key)
                response.raise_for_status()
                state = response.json()
                if state["status"] in ("completed", "failed"):
                    pending.remove(key)
                    states[key] = state
            if pending:
                time.sleep(2)
    elapsed = time.monotonic() - started
    completed = sum(v["status"] == "completed" for v in states.values())
    pages = sum(v["done"] for v in states.values())
    print(
        json.dumps(
            dict(
                submitted=len(files),
                completed=completed,
                failed=len(files) - completed,
                pages=pages,
                elapsed_seconds=round(elapsed, 2),
                pages_per_minute=round(pages * 60 / elapsed, 2),
                failures={k: v["errors"] for k, v in states.items() if v["status"] == "failed"},
            ),
            indent=2,
        )
    )
    return int(completed != len(files))


if __name__ == "__main__":
    raise SystemExit(main())
