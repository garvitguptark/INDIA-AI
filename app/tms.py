"""Client for Dellivery's TMS sandbox: slow, flaky, rate-limited. We must not break it or double-book.

- 30 requests/minute per key: a sliding-window limiter waits before each call instead of hitting 429s.
- 5xx, timeouts and 429 are retried with backoff (honouring Retry-After).
- Every write carries an Idempotency-Key and is retried with the SAME key, so the TMS dedupes it.
"""
import random
import threading
import time
from collections import deque

import requests

WRITE_PATHS = {"reattempt": "reattempt", "address": "address", "payment_mode": "payment-mode",
               "rto": "rto", "opt_out": "opt-out"}


class TMSError(Exception):
    def __init__(self, status, body=""):
        super().__init__(f"TMS {status}: {str(body)[:200]}")
        self.status = status


class TMS:
    def __init__(self, base, key=None, session=None, rpm=30, retries=6, sleep=time.sleep, clock=time.monotonic):
        self.base, self.key, self.rpm, self.retries = base.rstrip("/"), key, rpm, retries
        self.s = session or requests.Session()
        self.sleep, self.clock = sleep, clock
        self._calls, self._lock = deque(), threading.Lock()
        self.stats = {"calls": 0, "retries": 0, "errors": 0}

    def _throttle(self):
        with self._lock:  # ponytail: one key, one process; use a shared limiter (Redis) if we run >1 worker
            while True:
                now = self.clock()
                while self._calls and now - self._calls[0] >= 60:
                    self._calls.popleft()
                if len(self._calls) < self.rpm:
                    self._calls.append(now)
                    return
                self.sleep(60 - (now - self._calls[0]) + 0.05)

    def _req(self, method, path, json=None, params=None, idem=None):
        if method != "GET" and not idem and not path.startswith("/v1/sandbox"):
            raise ValueError("refusing to write to the TMS without an Idempotency-Key")
        headers = {"Authorization": f"Bearer {self.key}"} if self.key else {}
        if idem:
            headers["Idempotency-Key"] = idem
        for attempt in range(self.retries):
            self._throttle()
            self.stats["calls"] += 1
            wait = min(30, 2 ** attempt) * (0.5 + random.random())
            try:
                r = self.s.request(method, self.base + path, json=json, params=params, headers=headers, timeout=20)
            except requests.RequestException:
                self.stats["retries"] += 1
                self.sleep(wait)
                continue
            if r.status_code == 429:
                self.stats["retries"] += 1
                self.sleep(float(r.headers.get("Retry-After") or wait))
                continue
            if r.status_code >= 500:
                self.stats["retries"] += 1
                self.sleep(wait)
                continue
            if r.status_code >= 400:
                self.stats["errors"] += 1
                raise TMSError(r.status_code, r.text)
            return r.json() if r.content else {}
        self.stats["errors"] += 1
        raise TMSError("retries_exhausted")

    # ---- sandbox ----
    def create_tenant(self, name="ndr-rescue-pilot"):
        data = self._req("POST", "/v1/sandbox/tenants", json={"name": name})
        self.key = next((data[k] for k in ("api_key", "key", "token", "apiKey") if data.get(k)), None) \
            or (data.get("tenant") or {}).get("api_key")
        if not self.key:
            raise TMSError("no_key_in_response", data)
        return self.key

    # ---- reads ----
    def ndr_page(self, page, status="open", per_page=50):
        data = self._req("GET", "/v1/ndr", params={"status": status, "page": page, "per_page": per_page})
        if isinstance(data, list):
            return data
        return next((data[k] for k in ("data", "items", "ndrs", "results", "events") if isinstance(data.get(k), list)), [])

    def all_open_ndrs(self, per_page=50, max_pages=200):
        page = 1
        while page <= max_pages:
            items = self.ndr_page(page, per_page=per_page)
            yield from items
            if len(items) < per_page:
                return
            page += 1

    def pincode_ok(self, pincode):
        if not (len(pincode) == 6 and pincode.isdigit() and pincode[0] != "0"):
            return False  # don't spend a rate-limited call on a pincode that can't exist
        try:
            data = self._req("GET", f"/v1/pincodes/{pincode}")
        except TMSError as e:
            if isinstance(e.status, int) and 400 <= e.status < 500:
                return False
            return True  # TMS down: accept a well-formed pincode; the address write will catch it
        for k in ("serviceable", "is_serviceable", "deliverable", "ok", "valid"):
            if k in data:
                return bool(data[k])
        return True

    # ---- writes ----
    def write(self, action, awb, payload, idempotency_key):
        try:
            return self._req("POST", f"/v1/shipments/{awb}/{WRITE_PATHS[action]}", json=payload, idem=idempotency_key)
        except TMSError as e:
            if e.status == 409:  # already applied: the TMS says it has this one
                return {"status": "already_applied"}
            raise
