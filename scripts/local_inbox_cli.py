"""Local operator CLI. Never reads or writes production state."""
import argparse
import json
from pathlib import Path
from jsonschema import Draft202012Validator, FormatChecker
from src.runtime.local_outbox import enqueue, flush_one
from src.runtime.local_inbox_store import InboxStore

def stage_report(report, root, source, expected_countries):
    records = report["records"]
    diagnostics = report["diagnostics"]
    schema = json.loads((Path(__file__).resolve().parents[1] / "schemas/vacancy.schema.json").read_text(encoding="utf-8"))
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    for record in records:
        validator.validate(record)
        if record["record_stage"] != "SHARD_ENRICHED":
            raise ValueError("Expected collector records")
        if record["location"]["country_code"] not in expected_countries:
            raise ValueError("Unexpected country")
    # Always partial until the complete configured production scope is verified.
    # A test sample must never imply complete source coverage.
    if not isinstance(diagnostics, dict) or not diagnostics:
        raise ValueError("Missing diagnostics")
    return enqueue(root, source, records, "PARTIAL")

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True, type=Path)
    sub = parser.add_subparsers(dest="action", required=True)
    stage = sub.add_parser("stage")
    stage.add_argument("--report", required=True, type=Path)
    stage.add_argument("--countries", required=True)
    sub.add_parser("flush")
    args = parser.parse_args()
    if args.action == "stage":
        report = json.loads(args.report.read_text(encoding="utf-8"))
        countries = {c.strip().upper() for c in args.countries.split(",") if c.strip()}
        path = stage_report(report, args.root, "euraxess", countries)
        print("Pending:", path)
        return 0
    paths = sorted((args.root / "pending").glob("*.json"))
    if not paths:
        return 0
    store = InboxStore.from_env()
    failed = 0
    for path in paths:
        try:
            print("Verified:", flush_one(path, store))
        except Exception as exc:
            failed += 1
            print("Preserved pending:", path.name, type(exc).__name__)
            print("Upload stopped; remaining batches preserved for next run.")
            break
    return 1 if failed else 0

if __name__ == "__main__":
    raise SystemExit(main())
