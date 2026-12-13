"""Local-only smoke test. Run from repository root with python -m scripts.test_euraxess_local."""
import argparse
import json
import time
from pathlib import Path
from playwright.sync_api import sync_playwright
from src.sources.shared.euraxess_local import collect_filtered, DetailCache
from src.sources.shared import euraxess as eu
from urllib.parse import urlparse, parse_qsl
from src.runtime.local_outbox import atomic_write, canonical_bytes
from src.sources.shared.euraxess_local_transport import AccessGuard, LocalBrowserSession

def apply_filters(page, country_code, guard=None):
    if guard: guard.check()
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
    if guard: guard.observe(response)
    if response is None or response.status != 200:
        raise RuntimeError("Filter submission failed; stopping")
    eu._assert_filtered_url(page.url, country, offer)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--country", default="ES")
    parser.add_argument("--countries", help="Comma-separated country codes; requires --auto-filters")
    parser.add_argument("--pages", type=int, default=5)
    parser.add_argument("--details", action="store_true")
    parser.add_argument("--cache", help="Persistent detail cache JSON file")
    parser.add_argument("--cache-max-age-days", type=int, default=7)
    parser.add_argument("--auto-filters", action="store_true")
    parser.add_argument("--output", default="local-euraxess-test.json")
    parser.add_argument("--checkpoint", type=Path)
    parser.add_argument("--guard", type=Path, help="Persistent source access pause file")
    parser.add_argument("--outbox", type=Path, help="Optional local pending batch directory")
    args = parser.parse_args()
    if args.checkpoint and (args.countries or args.details or not args.auto_filters):
        parser.error('Checkpoint requires single-country automatic listing mode')
    if args.pages < 0:
        parser.error("--pages must be nonnegative; 0 means all")
    countries = list(dict.fromkeys(x.strip().upper() for x in
                    (args.countries or args.country).split(",") if x.strip()))
    if not countries or any(x not in eu.CODE_TO_COUNTRY_NAME for x in countries):
        parser.error("Unknown or empty country code")
    if len(countries) > 1 and not args.auto_filters:
        parser.error("Multiple countries require --auto-filters")
    if args.cache_max_age_days < 1:
        parser.error('Cache max age must be positive')
    cache = DetailCache(args.cache, args.cache_max_age_days) if args.cache else None
    guard = AccessGuard(args.guard) if args.guard else None
    if guard: guard.check()
    by_id, reports = {}, {}
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=False)
        try:
            page = browser.new_page()
            for country in countries:
                try:
                    if reports:
                        time.sleep(3)
                    if guard: guard.check()
                    response = page.goto(eu.SEARCH_URL, wait_until="domcontentloaded", timeout=60000)
                    if guard: guard.observe(response)
                    if response is None or response.status != 200:
                        raise RuntimeError("Initial page unavailable; stopping")
                    if args.auto_filters:
                        apply_filters(page, country, guard)
                    else:
                        print("Select", country, "and Job Offer, then Apply filters.")
                        input("Press Enter only after filtered results are visible: ")
                    resumed = False
                    if args.checkpoint and args.checkpoint.exists():
                        saved = json.loads(args.checkpoint.read_text(encoding='utf-8'))
                        if saved['country'] != country:
                            raise ValueError('Checkpoint country mismatch')
                        target = saved.get('next_url')
                        if target:
                            html = page.content()
                            facet = eu._facet_for_code(eu.discover_country_facets(html), country)
                            offer = eu.discover_offer_type_facet(html)
                            eu._assert_filtered_url(target, facet, offer)
                            time.sleep(15)
                            LocalBrowserSession(page, guard=guard).get(target).raise_for_status()
                            resumed = True
                    records, diagnostics = collect_filtered(
                        page, country_code=country, max_pages=args.pages or None,
                        enrich_detail=args.details, cache=cache, guard=guard, checkpoint=args.checkpoint, resume=resumed)
                    for record in records:
                        by_id.setdefault(record["source_record_id"], record)
                    reports[country] = diagnostics
                    if diagnostics.get("session_stopped") or diagnostics["stop_reason"] not in ("no_next_link", "configured_page_limit"):
                        break
                except Exception as exc:
                    reports[country] = {"coverage":"PARTIAL", "listing_complete":False,
                                        "stop_reason":f"{type(exc).__name__}: {exc}"}
                    break
                finally:
                    atomic_write(Path(args.output), canonical_bytes(
                        {"records":list(by_id.values()), "diagnostics":reports}))
        finally:
            browser.close()
    if args.outbox and by_id:
        from scripts.local_inbox_cli import stage_report
        pending = stage_report({"records":list(by_id.values()), "diagnostics":reports},
                               args.outbox, "euraxess", set(countries))
        print("Pending batch:", pending)
    print(json.dumps(reports, indent=2))
    print("Unique records:", len(by_id))
    print("Output:", Path(args.output).resolve())
    return 0 if len(reports) == len(countries) and all(
        r.get("stop_reason") in ("no_next_link", "configured_page_limit")
        and not r.get("session_stopped") for r in reports.values()) else 1

if __name__ == "__main__":
    raise SystemExit(main())
