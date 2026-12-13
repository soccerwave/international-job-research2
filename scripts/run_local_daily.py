"""Run from an interactive Windows user session. Credentials inherited from environment."""
import argparse
import json
import os
import subprocess
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path
from src.runtime.local_outbox import atomic_write, canonical_bytes
from src.runtime.local_collection_progress import Progress
from src.sources.shared.euraxess_local_transport import AccessGuard, LocalAccessStopped

DEFAULT_COUNTRIES = "NL,DE,IE,GB,BE,FR,AT,IT,PT,CZ,PL,LU,ES"

def segment_budget(remaining, page_limit=0):
    if remaining < 3:
        return 0, 0
    cap = min(page_limit or remaining - 2, remaining - 2, 8)
    return cap, cap + 2

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path("local-daily"))
    parser.add_argument("--countries", default=DEFAULT_COUNTRIES)
    parser.add_argument("--pages", type=int, default=0)
    parser.add_argument("--listing-budget", type=int, default=20)
    parser.add_argument("--interval-hours", type=float, default=24)
    args = parser.parse_args()
    if args.interval_hours <= 0 or args.pages < 0 or args.listing_budget < 1:
        parser.error("Invalid interval or page limit")
    if os.name != "nt":
        parser.error("Windows interactive runner only")
    import msvcrt
    root = args.root.resolve()
    root.mkdir(parents=True, exist_ok=True)
    with (root / "runner.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            print("Already running")
            return 0
        outbox = root / "outbox"
        def run(*parts):
            return subprocess.call([sys.executable, "-m", *map(str, parts)])
        upload_failed = False
        def flush():
            nonlocal upload_failed
            if upload_failed:
                return 1
            result = run("scripts.local_inbox_cli", "--root", outbox, "flush")
            upload_failed = result != 0
            return result
        initial = flush()
        status_path = root / "last_success.json"
        now = datetime.now(timezone.utc)
        if status_path.exists():
            status = json.loads(status_path.read_text(encoding="utf-8"))
            if status["countries"] == args.countries and status["pages"] == args.pages:
                age = now - datetime.fromisoformat(status["completed_at"])
                # Listing checkpoints govern refresh; enrichment remains independent.
                pass
        progress = Progress(root / "progress.json")
        guard = AccessGuard(root / "access-pause.json")
        try:
            guard.check()
        except LocalAccessStopped as exc:
            print(exc)
            return initial
        result = 0
        remaining = args.listing_budget
        for country in progress.ordered_due(args.countries.split(","), args.interval_hours):
            if remaining < 3:
                break
            if not progress.due(country, args.interval_hours):
                continue
            report = root / ("listing-" + country + ".json")
            # Preserve last report until replacement is durable.
            if report.exists():
                backup = report.with_suffix(".previous.json")
                os.replace(report, backup)
            if remaining < 3:
                break
            # Two setup navigations plus one per resumed page, conservatively reserve all.
            cap, reserved = segment_budget(remaining, args.pages)
            remaining -= reserved
            progress.attempted(country)
            result = run("scripts.test_euraxess_local", "--country", country,
                         "--pages", cap, "--auto-filters", "--guard", guard.path,
                         "--checkpoint", root / ("cursor-" + country + ".json"),
                         "--cache", root / "detail-cache.json", "--output", report, "--outbox", outbox)
            if report.exists():
                data = json.loads(report.read_text(encoding="utf-8"))
                diag = data["diagnostics"].get(country, {})
                progress.record(country, data["records"], result == 0 and diag.get("listing_complete"))
                if result == 0 and diag.get("segment_complete"):
                    (root / ("cursor-" + country + ".json")).unlink(missing_ok=True)
                    if diag.get("resumed"):
                        progress.data.setdefault("segmented_completed", {})[country] = datetime.now(timezone.utc).isoformat()
                        progress.save()
            flush()
            if result:
                break
        if result == 0:
            result = run("scripts.enrich_local_queue", "--root", root)
        if result == 0 and all(not progress.due(c, args.interval_hours) for c in args.countries.split(",")):
            atomic_write(status_path, canonical_bytes({"countries":args.countries,
                "pages":args.pages,"completed_at":datetime.now(timezone.utc).isoformat()}))
        uploaded = flush()
        return 0 if result == 0 and uploaded == 0 else 1

if __name__ == "__main__":
    raise SystemExit(main())
