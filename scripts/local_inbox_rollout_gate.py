"""Stage 9: expiring daily canary; explicit opt-in otherwise."""
import argparse
import os
from datetime import datetime, timezone
from pathlib import Path


def select_canary(*, ref, requested=False, recover=False, bootstrap=False,
                  strict=False, max_jobs="all", now=None, event="", attempt=""):
    # 06:00–07:00 Madrid on January 3 (recovery canary) (05:00–06:00 UTC).
    # Fail closed outside the window, including retries and other event types.
    auto = (
        now is not None
        and datetime(2027, 1, 3, 5, tzinfo=timezone.utc) <= now
        < datetime(2027, 1, 3, 6, tzinfo=timezone.utc)
        and event == "workflow_dispatch" and attempt == "1"
    )
    if ref != "refs/heads/main":
        raise ValueError("Authoritative production runs are main-only")
    if requested and (recover or bootstrap or strict or max_jobs != "all"):
        raise ValueError("Inbox canary requires a normal uncapped production run")
    return bool(requested or (auto and not (recover or bootstrap or strict or max_jobs != "all")))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--github-output", type=Path, required=True)
    args = parser.parse_args()
    enabled = select_canary(
        ref=os.environ["GITHUB_REF"], requested=os.getenv("CANARY") == "true",
        recover=os.getenv("RECOVER") == "true", bootstrap=os.getenv("BOOTSTRAP") == "true",
        strict=os.getenv("RELEASE_ACCEPTANCE") == "true", max_jobs=os.getenv("MAX_JOBS", "all"),
        now=datetime.now(timezone.utc), event=os.getenv("GITHUB_EVENT_NAME", ""),
        attempt=os.getenv("GITHUB_RUN_ATTEMPT", ""))
    with args.github_output.open("a", encoding="utf-8") as handle:
        handle.write(f"enabled={str(enabled).lower()}\n")
    print("Local EURAXESS inbox canary:", "ENABLED" if enabled else "DISABLED")


if __name__ == "__main__":
    main()
