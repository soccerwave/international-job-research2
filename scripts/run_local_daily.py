"""Run from an interactive Windows user session. Credentials inherited from environment."""
import argparse
import json
import os
import subprocess
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path
from src.runtime.local_outbox import atomic_write, canonical_bytes

DEFAULT_COUNTRIES = "NL,DE,IE,GB,BE,FR,AT,IT,PT,CZ,PL,LU,ES"

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path("local-daily"))
    parser.add_argument("--countries", default=DEFAULT_COUNTRIES)
    parser.add_argument("--pages", type=int, default=0)
    parser.add_argument("--interval-hours", type=float, default=24)
    args = parser.parse_args()
    if args.interval_hours <= 0 or args.pages < 0:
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
        def flush():
            return run("scripts.local_inbox_cli", "--root", outbox, "flush")
        initial = flush()
        status_path = root / "last_success.json"
        now = datetime.now(timezone.utc)
        if status_path.exists():
            status = json.loads(status_path.read_text(encoding="utf-8"))
            if status["countries"] == args.countries and status["pages"] == args.pages:
                age = now - datetime.fromisoformat(status["completed_at"])
                if timedelta(0) <= age < timedelta(hours=args.interval_hours):
                    return initial
        result = run("scripts.test_euraxess_local", "--countries", args.countries,
                     "--pages", args.pages, "--details", "--auto-filters",
                     "--cache", root / "detail-cache.json", "--output", root / "latest-report.json",
                     "--outbox", outbox)
        if result == 0:
            atomic_write(status_path, canonical_bytes({"countries":args.countries,
                "pages":args.pages,"completed_at":datetime.now(timezone.utc).isoformat()}))
        uploaded = flush()
        return 0 if result == 0 and uploaded == 0 else 1

if __name__ == "__main__":
    raise SystemExit(main())
