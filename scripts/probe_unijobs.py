"""Isolated UniJobs technical probe. No production imports, credentials or state writes."""
import argparse
import collections
import hashlib
import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlsplit, parse_qs

import requests
from bs4 import BeautifulSoup

BASE = "https://www.unijobs.ac"
ULSTER = BASE + "/jobs/lecturer-in-sport-exercise-science-health-promotion"
OFFICIAL = "https://recruitment.ulster.ac.uk/job/lecturer-in-sport-and-exercise-science-health-promotion-044566"
ROLE = re.compile(r"lectur|research|post.?doc|professor|teaching|fellow|scientist|exercise|sport|neuro|rehab|health promotion", re.I)

def clean(s):
    return " ".join(str(s or "").split())

def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()

def listing(html):
    soup = BeautifulSoup(html, "html.parser")
    root = soup.find("main") or soup
    txt = clean(root.get_text(" ", strip=True))
    m = re.search(r"([\d,]+)\s+roles?\s+match", txt, re.I)
    total = int(m.group(1).replace(",", "")) if m else None
    rows = {}
    pages = []
    for a in root.select("a[href]"):
        u = urlsplit(urljoin(BASE, a["href"]))
        if u.hostname not in ("unijobs.ac", "www.unijobs.ac"):
            continue
        path = u.path.rstrip("/")
        if path == "/jobs":
            p = parse_qs(u.query).get("page", [""])[0]
            if p.isdigit():
                pages.append(int(p))
        elif re.fullmatch(r"/jobs/[a-zA-Z0-9][a-zA-Z0-9_-]*", path):
            label = clean(a.get_text(" ", strip=True))
            heading = a.find(["h2", "h3", "h4"])
            if not label:
                continue
            row = {"url": BASE + path, "slug": path.split("/")[-1],
                   "title": clean(heading.get_text(" ", strip=True)) if heading else label,
                   "listing_text": label,
                   "data_attrs": {k: v for k, v in a.attrs.items() if k.startswith("data-") and "id" in k}}
            if path not in rows or len(label) > len(rows[path]["listing_text"]):
                rows[path] = row
    return total, list(rows.values()), sorted(set(pages))

def structured(soup):
    def walk(v):
        if isinstance(v, dict):
            kind = v.get("@type", [])
            if "JobPosting" in ([kind] if isinstance(kind, str) else kind or []):
                yield v
            for x in v.values():
                yield from walk(x)
        elif isinstance(v, list):
            for x in v:
                yield from walk(x)
    for node in soup.select('script[type="application/ld+json"]'):
        try:
            yield from walk(json.loads(node.string or node.get_text()))
        except (ValueError, TypeError):
            continue

def detail(html, url):
    soup = BeautifulSoup(html, "html.parser")
    root = soup.find("main") or soup
    txt = clean(root.get_text(" ", strip=True))
    h = root.find("h1")
    obj = next(structured(soup), {})
    links = []
    for a in root.select("a[href]"):
        label = clean(a.get_text(" ", strip=True))
        if re.search(r"\bapply\b", label, re.I):
            u = urljoin(url, a["href"])
            if urlsplit(u).scheme in ("http", "https"):
                links.append({"label": label, "url": u,
                              "staging": bool(re.search(r"staging|sandbox|test\.", urlsplit(u).hostname or "", re.I))})
    desc = obj.get("description")
    if isinstance(desc, str):
        desc = clean(BeautifulSoup(desc, "html.parser").get_text(" ", strip=True))
    else:
        desc = ""
    paragraphs = [clean(p.get_text(" ", strip=True)) for p in root.select("p")]
    refs = re.findall(r"(?:job\s+reference|reference\s*(?:number|no\.?)?|job\s+ref)\s*[:#]?\s*([A-Z0-9][A-Z0-9-]{3,})", txt, re.I)
    return {"url": url, "title": clean(h.get_text(" ", strip=True)) if h else None,
            "structured": obj, "identifier": obj.get("identifier"), "refs_candidates": refs,
            "apply_links": links, "structured_description_chars": len(desc),
            "paragraph_chars": sum(map(len, paragraphs)), "paragraphs_unvalidated": paragraphs,
            "visible_text": txt, "closed_marker": bool(re.search(r"this (?:job|vacancy|position) (?:has expired|is closed|is no longer available)|applications (?:are now closed|have closed)", txt, re.I)),
            "institution_links": [clean(a.get_text(" ", strip=True)) for a in root.select('a[href*="/institutions/"]')],
            "date_elements": [dict(text=clean(t.get_text(" ", strip=True)), datetime=t.get("datetime")) for t in root.select("time")]}

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--out", default="probe-output")
    p.add_argument("--max-pages", type=int, default=100)
    p.add_argument("--sample", type=int, default=12)
    p.add_argument("--delay", type=float, default=2.0)
    args = p.parse_args()
    if args.delay < 2 or not 1 <= args.max_pages <= 150 or not 1 <= args.sample <= 30:
        p.error("bounded sequential probe only")
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    s = requests.Session()
    s.headers["User-Agent"] = "PersonalAcademicJobSearch/1.0 (authorized technical probe; low rate)"
    events, rows, pages, details = [], {}, [], []
    stopped = False
    def get(url):
        nonlocal stopped
        if stopped:
            return None
        time.sleep(args.delay)
        start = time.monotonic()
        ev = {"url": url}
        try:
            r = s.get(url, timeout=(10, 30), allow_redirects=True)
            ev.update(status=r.status_code, final_url=r.url, bytes=len(r.content),
                      content_type=r.headers.get("Content-Type"), retry_after=r.headers.get("Retry-After"))
            if r.status_code in (401, 403, 429, 503):
                stopped = True
            return r if r.ok else None
        except requests.RequestException as e:
            ev["error"] = str(e)
            return None
        finally:
            ev["seconds"] = round(time.monotonic() - start, 3)
            events.append(ev)
    reason = "page_cap"
    first_urls = set()
    signatures = set()
    for i in range(1, args.max_pages + 1):
        r = get(BASE + "/jobs" + (f"?page={i}" if i > 1 else ""))
        if r is None:
            reason = "request_failed"
            break
        total, batch, links = listing(r.text)
        keys = {x["url"] for x in batch}
        if i == 1:
            first_urls = keys
        overlap = len(keys & rows.keys())
        signature = digest("\n".join(sorted(keys)))
        pages.append(dict(page=i, advertised_total=total, extracted=len(keys),
                          overlap=overlap, pagination_links=links, fingerprint=signature))
        if not keys:
            reason = "empty_page"
            break
        if signature in signatures or overlap == len(keys):
            reason = "repeated_page"
            break
        signatures.add(signature)
        rows.update({x["url"]: x for x in batch})
        if total is not None and len(keys) < 25 and i * 25 >= total:
            reason = "expected_last_page"
            break
        if total is not None and i * 25 >= total and not any(x > i for x in links):
            reason = "expected_last_page"
            break
    # Revisit first page to detect live ordering/total drift, not silently certify snapshot coverage.
    recheck = None
    if not stopped and pages:
        r = get(BASE + "/jobs")
        if r is not None:
            total, batch, _ = listing(r.text)
            keys = {x["url"] for x in batch}
            recheck = dict(total=total, added=len(keys-first_urls), removed=len(first_urls-keys))
    # Deterministic role-aware spread over listing order, plus the known missed Ulster advert.
    candidates = [u for u,x in rows.items() if ROLE.search(x["listing_text"])]
    others = [u for u,x in rows.items() if not ROLE.search(x["listing_text"])]
    def spread(seq, n):
        if len(seq) <= n:
            return seq
        return [seq[round(i*(len(seq)-1)/max(1,n-1))] for i in range(n)]
    sample = list(dict.fromkeys([ULSTER]+spread(candidates,max(1,args.sample-3))+spread(others,2)))[:args.sample]
    for u in sample:
        r = get(u)
        if r is not None:
            d = detail(r.text, u)
            details.append(d)
    # Known official comparator only; never follow arbitrary aggregator apply links automatically.
    if not stopped:
        r = get(OFFICIAL)
        if r is not None:
            d = detail(r.text, OFFICIAL)
            d["official_comparator"] = True
            details.append(d)
    totals = [x["advertised_total"] for x in pages if x["advertised_total"] is not None]
    jd = [x for x in details if not x.get("official_comparator")]
    report = {"timestamp": datetime.now(timezone.utc).isoformat(), "stop_reason":reason,
              "pages": pages, "unique_urls":len(rows), "advertised_totals":sorted(set(totals)),
              "first_page_recheck":recheck, "blocked_or_throttled":stopped,
              "request_statuses":dict(collections.Counter(str(x.get("status","exception")) for x in events)),
              "details_requested":len(sample), "details_parsed":len(jd),
              "structured_jobposting":sum(bool(x["structured"]) for x in jd),
              "structured_identifier":sum(bool(x["identifier"]) for x in jd),
              "apply_link_present":sum(bool(x["apply_links"]) for x in jd),
              "staging_link_count":sum(any(a["staging"] for a in x["apply_links"]) for x in jd),
              "structured_description_present":sum(x["structured_description_chars"]>0 for x in jd),
              "official_comparator_retrieved":any(x.get("official_comparator") for x in details),
              "coverage_candidate":bool(reason=="expected_last_page" and totals and len(set(totals))==1 and len(rows)==totals[0] and len(totals)==len(pages) and recheck and recheck["total"]==totals[0] and not recheck["added"] and not recheck["removed"] and not any(x["overlap"] for x in pages)),
              "note":"URL uniqueness is not stable ID proof; coverage_candidate is not proof of a frozen snapshot. Visible text and paragraphs are unvalidated."}
    for filename, value in [("report.json",report),("listings.json",list(rows.values())),("details.json",details),("requests.json",events)]:
        (out/filename).write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps({k:v for k,v in report.items() if k!="pages"},indent=2))
    if not report["coverage_candidate"] or stopped or len(jd)!=len(sample):
        return 2
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
