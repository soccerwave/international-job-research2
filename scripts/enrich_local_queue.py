"""Enrich a bounded queue without revisiting search pages."""
import argparse
import copy
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from src.runtime.local_collection_progress import Progress
from src.runtime.local_enrichment_priority import priority
from src.sources.shared.euraxess_local_transport import AccessGuard, LocalAccessStopped, LocalBrowserSession
from src.sources.shared.euraxess_local import clean_detail_text, DetailCache
from src.sources.shared import euraxess as eu
from scripts.local_inbox_cli import stage_report

def enrich(record, session, cache):
    source = record["source"]
    response = session.get(source["detail_url"])
    response.raise_for_status()
    meta = eu.parse_detail_metadata(response.text)
    detail = clean_detail_text(response.text)
    country = record["location"]["country_code"]
    if not meta.get("country") or not eu._country_matches_requested(meta["country"], country):
        raise ValueError("Unverified detail country")
    if "Offer Description" not in detail or "Job Information" not in detail:
        raise ValueError("Unrecognized detail content")
    item = {"id":source["source_job_id"], "url":source["detail_url"],
            "title":record["position"]["title_raw"], "context":record.get("raw_extra",{}).get("listing_context","")}
    entry = cache.put(item, country, meta, detail)
    updated = copy.deepcopy(record)
    now = datetime.now(timezone.utc).isoformat()
    updated["source"]["retrieved_at"] = now
    updated["dates"]["collected_at"] = now
    updated["description"] = {"full_jd":detail,"detail_status":"PARTIAL",
        "detail_failure_reason":None,"detail_retrieved_at":entry["retrieved_at"]}
    return updated

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--preview", action="store_true", help="Print selected records without browser, upload, or state writes")
    args = parser.parse_args()
    root = args.root
    progress = Progress(root / "progress.json")
    queue = progress.pending(5)
    print(json.dumps({"enrichment_selection": [
        {"id": r["source"]["source_job_id"], "title": (r.get("position") or {}).get("title_raw"),
         "country": (r.get("location") or {}).get("country_code"),
         "deadline": (r.get("dates") or {}).get("deadline_at"),
         "priority": list(priority(r))} for r in queue]}, ensure_ascii=True))
    if args.preview or not queue:
        return 0
    guard = AccessGuard(root / "access-pause.json")
    try:
        guard.check()
        from playwright.sync_api import sync_playwright
        cache = DetailCache(root / "detail-cache.json")
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=False)
            try:
                session = LocalBrowserSession(browser.new_page(), guard=guard)
                for record in queue:
                    time.sleep(15)
                    updated = enrich(record, session, cache)
                    stage_report({"records":[updated],"diagnostics":{"queue":"PARTIAL"}},
                                 root / "outbox", "euraxess", {updated["location"]["country_code"]})
                    progress.resolved(updated)
            finally:
                browser.close()
    except Exception as exc:
        print("Detail queue stopped:", type(exc).__name__, str(exc)[:300])
        return 1
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
