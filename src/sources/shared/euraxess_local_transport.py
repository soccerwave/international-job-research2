"""Opt-in local browser transport prototype; never used by production.

Uses standard browser navigation only. A blocked or rate-limited response
halts the session; no retry or challenge handling is attempted.
"""
from urllib.parse import urlparse, parse_qsl, urlencode, urlunparse
import requests

class LocalAccessStopped(RuntimeError):
    pass

class LocalBrowserSession:
    def __init__(self, page, timeout_ms=60000):
        self.page = page
        self.timeout_ms = timeout_ms
        self.stopped = False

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
            response = self.page.goto(url, wait_until="domcontentloaded",
                                      timeout=self.timeout_ms)
            if response is None:
                raise LocalAccessStopped("No navigation response")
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
