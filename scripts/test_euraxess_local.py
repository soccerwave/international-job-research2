"""Local-only smoke test. Run from repository root with python -m scripts.test_euraxess_local."""
import argparse
import json
from pathlib import Path
from playwright.sync_api import sync_playwright
from src.sources.shared.euraxess_local import collect_filtered
from src.runtime.local_outbox import atomic_write, canonical_bytes

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--country", default="ES")
    parser.add_argument("--pages", type=int, default=5)
    parser.add_argument("--details", action="store_true")
    parser.add_argument("--output", default="local-euraxess-test.json")
    args = parser.parse_args()
    if args.pages < 0:
        parser.error("--pages must be nonnegative; 0 means all")
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=False)
        try:
            page = browser.new_page()
            response = page.goto("https://euraxess.ec.europa.eu/jobs/search",
                                 wait_until="domcontentloaded", timeout=60000)
            if response is None or response.status != 200:
                raise RuntimeError("Initial page unavailable; stopping")
            print("In the browser select the requested country and Job Offer, then Apply filters.")
            print("If access is denied, close the browser and stop.")
            input("Press Enter only after the filtered results are visible: ")
            records, diagnostics = collect_filtered(
                page, country_code=args.country.upper(),
                max_pages=args.pages or None, enrich_detail=args.details)
            atomic_write(Path(args.output), canonical_bytes(
                {"records": records, "diagnostics": diagnostics}))
            print(json.dumps(diagnostics, indent=2))
            print("Output:", Path(args.output).resolve())
        finally:
            browser.close()
    return 0 if records else 1

if __name__ == "__main__":
    raise SystemExit(main())
