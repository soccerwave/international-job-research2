"""Stage 8: explicit, one-run production opt-in; disabled by default."""
import argparse
import os
from pathlib import Path


def select_canary(*, ref, requested=False, recover=False, bootstrap=False,
                  strict=False, max_jobs="all"):
    if ref != "refs/heads/main":
        raise ValueError("Authoritative production runs are main-only")
    if requested and (recover or bootstrap or strict or max_jobs != "all"):
        raise ValueError("Inbox canary requires a normal uncapped production run")
    return bool(requested)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--github-output", type=Path, required=True)
    args = parser.parse_args()
    enabled = select_canary(
        ref=os.environ["GITHUB_REF"], requested=os.getenv("CANARY") == "true",
        recover=os.getenv("RECOVER") == "true", bootstrap=os.getenv("BOOTSTRAP") == "true",
        strict=os.getenv("RELEASE_ACCEPTANCE") == "true", max_jobs=os.getenv("MAX_JOBS", "all"))
    with args.github_output.open("a", encoding="utf-8") as handle:
        handle.write(f"enabled={str(enabled).lower()}\n")
    print("Local EURAXESS inbox canary:", "ENABLED" if enabled else "DISABLED")


if __name__ == "__main__":
    main()
