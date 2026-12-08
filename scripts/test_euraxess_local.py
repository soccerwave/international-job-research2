"""Local-only smoke test. Run from repository root with python -m scripts.test_euraxess_local."""
import argparse
import json
from pathlib import Path
from playwright.sync_api import sync_playwright
from src.sources.shared.euraxess_local import collect_filtered
from src.sources.shared import euraxess as eu
from urllib.parse import urlparse
from src.runtime.local_outbox import atomic_write, canonical_bytes

def apply_filters(page, country_code):
    html = page.content()
    country = eu._facet_for_code(eu.discover_country_facets(html), country_code)
    offer = eu.discover_offer_type_facet(html)
    if not country or not offer:
        raise RuntimeError("Country or job offer filter unavailable")
    form = page.locator("#oe-list-pages-facets-form")
    if form.count() != 1:
        raise RuntimeError("Expected exactly one filter form")
    for name, facet in (("job_country[]", country), ("offer_type[]", offer)):
        select = form.locator(f'select[name="{name}"]')
        values = select.locator("option").evaluate_all("(opts) => opts.map(o => o.value)")
        value = next((v for v in (facet, facet.split(":", 1)[1]) if v in values), None)
        if value is None:
            raise RuntimeError("Missing filter option")
        select.select_option(value)
    submit = form.get_by_role("button", name="Apply filters", exact=True)
    if submit.count() != 1 or not submit.is_visible():
        raise RuntimeError("Apply filters button unavailable")
    with page.expect_navigation(wait_until="domcontentloaded", timeout=60000) as navigation:
        submit.click(timeout=10000, no_wait_after=True)
    response = navigation.value
    if response is None or response.status != 200:
        raise RuntimeError("Filter submission failed; stopping")
    eu._assert_filtered_url(page.url, country, offer)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--country", default="ES")
    parser.add_argument("--pages", type=int, default=5)
    parser.add_argument("--details", action="store_true")
    parser.add_argument("--auto-filters", action="store_true")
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
            if args.auto_filters:
                apply_filters(page, args.country.upper())
            else:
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
