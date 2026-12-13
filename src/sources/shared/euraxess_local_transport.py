"""Opt-in local browser transport prototype; never used by production.

Uses standard browser navigation only. A blocked or rate-limited response
halts the session; no retry or challenge handling is attempted.
"""
from urllib.parse import urlparse, parse_qsl, urlencode, urlunparse
import requests
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from src.runtime.local_outbox import atomic_write, canonical_bytes
import json
import time

def retry_after_until(value, now):
    try:
        value = value.strip()
        if value.isascii() and value.isdigit():
            return now + timedelta(seconds=int(value))
        until = parsedate_to_datetime(value)
        if until.tzinfo is None or until < now:
            return None
        return until.astimezone(timezone.utc)
    except (AttributeError, ValueError, TypeError, OverflowError):
        return None

def cooldown_until(value, now=None, strikes=1):
    now = now or datetime.now(timezone.utc)
    announced = retry_after_until(value, now)
    if announced is not None:
        return announced
    return now + timedelta(hours=min(24, 2 ** min(5, max(0, strikes - 1))))

class AccessGuard:
    def __init__(self, path):
        self.path = Path(path)

    def load(self):
        return json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}

    def check(self):
        info = self.load()
        if info.get("manual_review") or (info.get("until") and datetime.now(timezone.utc) < datetime.fromisoformat(info["until"])):
            raise LocalAccessStopped("Persistent access pause; no network request made")

    def before_request(self):
        self.check()
        time.sleep(15)
        self.check()
        info = self.load()
        info["requests_since_limit"] = info.get("requests_since_limit", 0) + 1
        atomic_write(self.path, canonical_bytes(info))

    def observe(self, response):
        if response is None or response.status not in (401,403,429):
            return
        now = datetime.now(timezone.utc)
        info = self.load()
        previous = info.get("received_at")
        recent = False
        if previous:
            recent = now - datetime.fromisoformat(previous) < timedelta(days=7)
        strikes = info.get("strikes", 1) + 1 if recent and info.get("status") == 429 else 1
        raw = response.headers.get("retry-after")
        announced = retry_after_until(raw, now)
        until = cooldown_until(raw, now, strikes)
        event = {"status":response.status,"received_at":now.isoformat(),
                 "retry_after_raw":raw,"policy":"SERVER_RETRY_AFTER" if announced is not None else "LOCAL_BACKOFF",
                 "until":until.isoformat(),"manual_review":response.status != 429,
                 "strikes":strikes,"requests_since_limit":info.get("requests_since_limit",0)}
        history = info.get("history", []) + [event]
        atomic_write(self.path, canonical_bytes({**event,"requests_since_limit":0,"history":history[-100:]}))
        raise LocalAccessStopped(f"HTTP {response.status}; stopping until {until.isoformat()}; Retry-After={raw!r}; policy={event['policy']}")


class LocalAccessStopped(RuntimeError):
    pass

class LocalBrowserSession:
    def __init__(self, page, timeout_ms=60000, guard=None):
        self.page = page
        self.timeout_ms = timeout_ms
        self.stopped = False
        self.guard = guard

    def request(self, method, url, **kwargs):
        if self.stopped:
            raise LocalAccessStopped("Session stopped after access or navigation failure")
        parsed = urlparse(url)
        if parsed.scheme != "https" or parsed.netloc != "euraxess.ec.europa.eu":
            raise ValueError("Unexpected origin")
        if not (parsed.path == "/jobs/search" or
                (parsed.path.startswith("/jobs/") and parsed.path[6:].isdigit())):
            raise ValueError("Unexpected path")
        if method.upper() != "GET" or kwargs.get("data"):
            raise LocalAccessStopped("Only ordinary GET navigation supported")
        params = kwargs.get("params")
        if params:
            pairs = parse_qsl(parsed.query, keep_blank_values=True)
            pairs.extend(params.items() if isinstance(params, dict) else params)
            url = urlunparse(parsed._replace(query=urlencode(pairs, doseq=True)))
        try:
            if self.guard: self.guard.before_request()
            response = self.page.goto(url, wait_until="domcontentloaded",
                                      timeout=self.timeout_ms)
            if response is None:
                raise LocalAccessStopped("No navigation response")
            if self.guard: self.guard.observe(response)
            if response.status in (401, 403, 429):
                raise LocalAccessStopped(f"HTTP {response.status}; stopping")
            final = urlparse(self.page.url)
            if final.scheme != "https" or final.netloc != parsed.netloc:
                raise LocalAccessStopped("Unexpected redirect")
            result = requests.Response()
            result.status_code = response.status
            result.url = self.page.url
            result.headers.update(response.headers)
            result.encoding = "utf-8"
            result._content = self.page.content().encode("utf-8")
            return result
        except Exception:
            self.stopped = True
            raise

    def get(self, url, **kwargs):
        return self.request("GET", url, **kwargs)

    def post(self, url, **kwargs):
        return self.request("POST", url, **kwargs)
