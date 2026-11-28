"""Run repeatable end-to-end measurements against one or more sample PDFs.

Each repetition gets a fresh temporary SQLite database and asset directory, so
the benchmark cannot alter the configured database or overwrite sample assets.
"""

import argparse
import json
import os
from pathlib import Path
import threading
import time
import tempfile
import sys
import subprocess


def memory_sampler(stop, peak):
    if os.name != "nt":
        try:
            import resource
        except ImportError:
            return
        while not stop.wait(0.05):
            peak[0] = max(peak[0], resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024)
        return

    import ctypes
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t),
            ("PrivateUsage", ctypes.c_size_t),
        ]

    psapi = ctypes.WinDLL("Psapi.dll")
    kernel = ctypes.WinDLL("Kernel32.dll")
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    psapi.GetProcessMemoryInfo.argtypes = [
        wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD
    ]
    psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
    counters = Counters()
    counters.cb = ctypes.sizeof(counters)
    handle = kernel.GetCurrentProcess()
    while True:
        if psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
            peak[0] = max(peak[0], counters.PeakWorkingSetSize / 1024 / 1024)
        if stop.wait(0.05):
            break


def one_run(pdf_path, cache_dir):
    backend_root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(backend_root))
    os.chdir(backend_root)
    with tempfile.TemporaryDirectory(prefix="newspaper-bench-", ignore_cleanup_errors=True) as temp:
        root = Path(temp)
        os.environ["DATABASE_URL"] = "sqlite:///" + (root / "bench.sqlite").as_posix()
        os.environ["LOCAL_ASSET_ROOT"] = str(root / "assets")
        os.environ["SIGNING_SECRET"] = "benchmark-only-secret-" * 3
        os.environ["AI_BASE_URL"] = ""
        os.environ["AI_API_KEY"] = ""
        os.environ["LOCAL_WORKER_ENABLED"] = "0"
        os.environ["PADDLE_PDX_CACHE_HOME"] = str(cache_dir)

        from alembic import command
        from alembic.config import Config
        from app.bootstrap import create
        from app.db import engine, one, jobs, rows, pages, ads, articles
        from sqlalchemy import event
        try:
            from app.db import performance_metrics
        except ImportError:
            performance_metrics = None
        from app.ingest import intake
        from app.worker import process
        from app.report import workbook

        command.upgrade(Config(str(backend_root / "alembic.ini")), "head")
        org_id = create("Isolated benchmark", "benchmark@example.invalid", "benchmark-password-123")
        data = pdf_path.read_bytes()
        started = time.perf_counter()
        with engine.begin() as connection:
            accepted = intake(connection, org_id, pdf_path.stem, None, None, data=data)
        stop = threading.Event()
        peak = [0.0]
        sampler = threading.Thread(target=memory_sampler, args=(stop, peak), daemon=True)
        sampler.start()
        process(accepted["job_id"])
        report_started = time.perf_counter()
        report_queries = [0]
        def count_report_query(*_args, **_kwargs):
            report_queries[0] += 1
        event.listen(engine, "before_cursor_execute", count_report_query)
        with engine.begin() as connection:
            workbook(connection, {
                "org_id": org_id,
                "filters": {"newspaper_ids": [accepted["newspaper_id"]]},
            })
        event.remove(engine, "before_cursor_execute", count_report_query)
        report_seconds = time.perf_counter() - report_started
        wall_seconds = time.perf_counter() - started
        stop.set()
        sampler.join(timeout=1)
        with engine.connect() as connection:
            job = one(connection, jobs, jobs.c.id == accepted["job_id"])
            metrics = rows(connection, performance_metrics,
                performance_metrics.c.job_id == accepted["job_id"]) if performance_metrics is not None else []
            processed_pages = rows(connection, pages, pages.c.paper_id == accepted["newspaper_id"])
            ad_rows = rows(connection, ads, ads.c.paper_id == accepted["newspaper_id"])
            article_rows = rows(connection, articles, articles.c.paper_id == accepted["newspaper_id"])
        page_rows = [r["data"] for r in metrics if r["kind"] == "page"]
        job_rows = [r["data"] for r in metrics if r["kind"] == "job"]
        latest_pages = {}
        for row in page_rows:
            key = row.get("page_number")
            if key not in latest_pages or row.get("recorded_at", 0) >= latest_pages[key].get("recorded_at", 0):
                latest_pages[key] = row
        pages = list(latest_pages.values())
        stages = {}
        for page in pages:
            for key, value in page.items():
                if key.endswith("_seconds") and key != "elapsed_seconds" and isinstance(value, (int, float)):
                    stages[key] = stages.get(key, 0.0) + value
        result = {
            "status": job["status"],
            "wall_seconds": wall_seconds,
            "peak_rss_mb": round(peak[0], 2),
            "excel_generation_seconds": round(report_seconds, 4),
            "excel_sql_queries": report_queries[0],
            "total_pages": job["total"],
            "processed_pages": sum(not p.get("failed") for p in pages) if pages else len(processed_pages),
            "failed_pages": sum(bool(p.get("failed")) for p in pages),
            "methods": {method: (sum(p.get("method") == method for p in pages) if pages else sum(p.get("method") == method for p in processed_pages)) for method in ("native", "ocr")},
            "advertisements": sum(p.get("advertisement_count", 0) for p in pages) if pages else len(ad_rows),
            "news_records": sum(p.get("news_count", 0) for p in pages) if pages else len(article_rows),
            "ai_requests": sum(p.get("ai_classification_requests", 0) for p in pages),
            "stage_seconds": stages,
            "job_metrics": job_rows[-1] if job_rows else {},
        }
        engine.dispose()
        return result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("pdf", type=Path)
    cli.add_argument("--repeat", type=int, default=1)
    cli.add_argument("--cache", type=Path, default=Path("data/paddlex"))
    args = cli.parse_args()
    if not args.pdf.is_file() or args.pdf.suffix.lower() != ".pdf":
        cli.error("Provide an existing PDF file")
    if not 1 <= args.repeat <= 10:
        cli.error("--repeat must be between 1 and 10")
    backend_root = Path(__file__).resolve().parents[1]
    if args.repeat > 1:
        runs = []
        for _ in range(args.repeat):
            completed = subprocess.run(
                [sys.executable, str(Path(__file__).resolve()), str(args.pdf.resolve()), "--repeat", "1", "--cache", str(args.cache.resolve())],
                cwd=backend_root,
                check=True,
                capture_output=True,
                text=True,
            )
            runs.extend(json.loads(completed.stdout)["runs"])
        print(json.dumps({"sample": args.pdf.name, "runs": runs}, indent=2))
        return
    cache = args.cache.resolve()
    reports = [one_run(args.pdf.resolve(), cache)]
    print(json.dumps({"sample": args.pdf.name, "runs": reports}, indent=2))


if __name__ == "__main__":
    main()
