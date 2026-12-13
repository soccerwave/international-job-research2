"""Local EURAXESS collection from an already user-selected country filter.

No automated challenge handling, no fallback after denial, no production writes.
The first page is the result of the ordinary browser filter form.
"""
from urllib.parse import urlparse, urljoin, parse_qsl
from bs4 import BeautifulSoup
from . import euraxess as eu
from .common import make_record, html_to_text, CODE_TO_COUNTRY_NAME
from .euraxess_local_transport import LocalBrowserSession
import time
import re
from datetime import datetime, timezone, timedelta
from hashlib import sha256
from src.runtime.local_outbox import atomic_write, canonical_bytes
import json
from pathlib import Path
from .common import day_iso


def listing_metadata(item):
    context = item.get('context', '')
    posted = re.search(r'Posted on:\s*(\d{1,2} [A-Za-z]+ \d{4})', context, re.I)
    deadline = re.search(r'Application Deadline:\s*(\d{1,2} [A-Za-z]+ \d{4})(?:\s*-\s*\d{2}:\d{2}(?:\s*\([^)]*\))?)?', context, re.I)
    prefix = 'JOB ' + item.get('listing_country_name', '') + ' '
    institution = None
    if context.startswith(prefix) and posted:
        institution = re.sub(r'^EXPIRES SOON\s+', '', context[len(prefix):posted.start()].strip()) or None
    return {'institution': institution, 'posted': posted.group(1) if posted else None,
            'deadline': deadline.group(1) if deadline else None,
            'deadline_raw': deadline.group(0) if deadline else None}


def clean_detail_text(html):
    text = html_to_text(html)
    # Strip only the observed page chrome, not expiration statements in the JD.
    text = re.sub(r"^STATUS:\s*EXPIRED\s+(?=\d{1,2} [A-Za-z]+ \d{4} Job Information)", "", text, flags=re.I)
    text = re.sub(r"\s+STATUS:\s*EXPIRED\s+Apply now\s+Share this page\b.*$", "", text, flags=re.I)
    return text


def next_filtered_page(html, url, country, offer):
    soup = BeautifulSoup(html, "html.parser")
    candidates = set()
    for a in soup.select("a[href]"):
        text = " ".join(a.stripped_strings).strip().lower()
        rel = a.get("rel", [])
        if text != "next" and "next" not in rel:
            continue
        target = urljoin(url, a["href"])
        parsed = urlparse(target)
        if parsed.scheme != "https" or parsed.netloc != eu.EURAXESS_HOST or parsed.path != "/jobs/search":
            continue
        if not any(k == "page" for k, v in parse_qsl(parsed.query)):
            continue
        eu._assert_filtered_url(target, country, offer)
        candidates.add(target)
    if len(candidates) > 1:
        raise ValueError("Ambiguous Next links")
    return next(iter(candidates), None)

CACHE_VERSION = 1

class DetailCache:
    def __init__(self, path, max_age_days=7):
        self.path = Path(path)
        self.max_age = timedelta(days=max_age_days)
        self.entries = {}
        if self.path.exists():
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if data.get("version") != CACHE_VERSION or not isinstance(data.get("entries"), dict):
                raise ValueError("Invalid detail cache")
            self.entries = data["entries"]

    @staticmethod
    def signature(item):
        context = re.sub(r"\bEXPIRES SOON\b", "", item.get("context", ""))
        return sha256(canonical_bytes([item["url"], item["title"], " ".join(context.split())])).hexdigest()

    def get(self, item, country):
        entry = self.entries.get(str(item["id"]))
        if not entry or entry.get("signature") != self.signature(item) or entry.get("country") != country:
            return None
        try:
            age = datetime.now(timezone.utc) - datetime.fromisoformat(entry["retrieved_at"])
            if not timedelta(0) <= age < self.max_age or not entry["detail"] or not isinstance(entry["meta"], dict):
                return None
            return entry
        except (KeyError, TypeError, ValueError):
            return None

    def put(self, item, country, meta, detail):
        entry = {"signature": self.signature(item), "country": country,
                 "meta": meta, "detail": detail,
                 "retrieved_at": datetime.now(timezone.utc).isoformat()}
        self.entries[str(item["id"])] = entry
        atomic_write(self.path, canonical_bytes({"version": CACHE_VERSION, "entries": self.entries}))
        return entry


def collect_filtered(page, *, country_code, max_pages=None, enrich_detail=False,
                     pace_seconds=15.0, cache=None, guard=None, checkpoint=None, resume=False):
    if pace_seconds < 1:
        raise ValueError("Minimum navigation interval is one second")
    session = LocalBrowserSession(page, guard=guard)
    items = {}
    visited = set()
    pages = 0
    next_url = None
    last_valid_url = None
    complete = False
    reason = "unknown"
    expected = CODE_TO_COUNTRY_NAME.get(country_code)
    if not expected:
        raise ValueError("Unknown country")
    try:
        while True:
            url = page.url
            parsed = urlparse(url)
            if parsed.scheme != "https" or parsed.netloc != eu.EURAXESS_HOST or parsed.path != "/jobs/search":
                raise ValueError("Expected EURAXESS search page")
            if url in visited:
                raise ValueError("Repeated listing URL")
            visited.add(url)
            html = page.content()
            facets = eu.discover_country_facets(html)
            country = eu._facet_for_code(facets, country_code)
            offer = eu.discover_offer_type_facet(html)
            if not country or not offer:
                raise ValueError("Missing filter controls")
            selected = eu._selected_option_values(html, "job_country[]")
            selected_offer = eu._selected_option_values(html, "offer_type[]")
            if selected not in ({country}, {country.split(":",1)[1]}) or selected_offer not in ({offer}, {offer.split(":",1)[1]}):
                raise ValueError("Wrong or inactive filters")
            batch = eu.parse_listing(html, url)
            if not batch:
                raise ValueError("Empty or unrecognized listing")
            if not any(str(item["id"]) not in items for item in batch):
                raise ValueError("Repeated listing content")
            for item in batch:
                if item.get("listing_country_name") and not eu._country_matches_requested(item["listing_country_name"], country_code):
                    raise ValueError("Listing country mismatch")
                if item.get("offer_type") and item["offer_type"] != "JOB":
                    raise ValueError("Unexpected offer type")
            for item in batch:
                items.setdefault(str(item["id"]), item)
            pages += 1
            next_url = next_filtered_page(html, url, country, offer)
            last_valid_url = url
            if checkpoint:
                atomic_write(checkpoint, canonical_bytes({"country":country_code,"last_url":url,"next_url":next_url,"saved_at":datetime.now(timezone.utc).isoformat(),"items":list(items.values())}))
            if not next_url:
                complete, reason = True, "no_next_link"
                break
            if max_pages is not None and pages >= max_pages:
                reason = "configured_page_limit"
                break
            eu._assert_filtered_url(next_url, country, offer)
            if not guard: time.sleep(pace_seconds)
            session.get(next_url).raise_for_status()
    except Exception as exc:
        reason = f"{type(exc).__name__}: {exc}"
        session.stopped = True

    records = []
    detail_failures = 0
    first_detail_failure = None
    cache_hits = detail_requests = 0
    for item in items.values():
        listing = listing_metadata(item)
        meta, detail, failure = {}, None, None
        status = "NOT_ATTEMPTED"
        cached = cache.get(item, country_code) if cache else None
        detail_timestamp = None
        if cached:
            meta, detail = cached['meta'], cached['detail']
            detail_timestamp = cached['retrieved_at']
            status = 'PARTIAL'
            cache_hits += 1
        elif enrich_detail and not session.stopped:
            try:
                if not guard: time.sleep(pace_seconds)
                detail_requests += 1
                response = session.get(item["url"])
                response.raise_for_status()
                meta = eu.parse_detail_metadata(response.text)
                detail = clean_detail_text(response.text)
                if 'Offer Description' not in detail or 'Job Information' not in detail:
                    raise ValueError('Unrecognized detail content')
                status = "PARTIAL" if detail else "UNAVAILABLE"
                if cache and meta.get("country") and eu._country_matches_requested(meta["country"], country_code):
                    detail_timestamp = cache.put(item, country_code, meta, detail)["retrieved_at"]
            except Exception as exc:
                session.stopped = True
                detail = None
                status, failure = "FETCH_FAILED", str(exc)
                detail_failures += 1
                first_detail_failure = {"job_id": str(item["id"]), "error_type": type(exc).__name__, "reason": str(exc)[:500]}
        elif enrich_detail:
            detail_failures += 1
        actual = meta.get("country")
        if actual and not eu._country_matches_requested(actual, country_code):
            complete = False
            reason = "detail_country_mismatch"
            resolved = item.get("listing_country_code")
            resolved_name = item.get("listing_country_name")
        else:
            resolved, resolved_name = country_code, expected
        records.append(make_record(
            source_key=eu.SOURCE_KEY, source_kind="SHARED_AGGREGATOR",
            provider=eu.PROVIDER, source_job_id=item["id"],
            listing_url=eu.SEARCH_URL, detail_url=item["url"],
            title=meta.get("title") or item["title"],
            institution=meta.get("institution") or listing["institution"],
            country_code=resolved, country_name=resolved_name,
            posted_text=meta.get("posted") if day_iso(meta.get("posted")) else listing["posted"],
            deadline_text=listing["deadline"] or meta.get("deadline"),
            full_jd=detail, detail_status=status,
            detail_failure_reason=failure, source_language="en",
            source_status="UNKNOWN", raw_extra={"listing_context":item.get("context",""),
                "filter_transport":"LOCAL_BROWSER_FORM",
                "requested_country_code":country_code,
                "deadline_raw":listing["deadline_raw"], "detail_deadline_raw":meta.get("deadline")}))
        if detail_timestamp:
            records[-1]["description"]["detail_retrieved_at"] = detail_timestamp
    for record in records:
        if record["description"]["detail_status"] == "FULL":
            record["description"]["detail_status"] = "PARTIAL"
    return records, {"coverage":"OK" if complete and not resume and not detail_failures else "PARTIAL",
                     "listing_complete":complete and not resume, "segment_complete":complete, "resumed":resume, "next_url":next_url, "last_valid_url":last_valid_url, "pages":pages,
                     "records":len(records), "detail_failures":detail_failures,
                     "stop_reason":reason, "session_stopped":session.stopped,
                     "cache_hits":cache_hits, "detail_requests":detail_requests,
                     "first_detail_failure":first_detail_failure}
