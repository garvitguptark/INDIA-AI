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
    def __init__(self, base, key=None, session=None, rpm=30, retries=6, sleep=time.sleep, clock=time.monotonic, timeout=60):
        self.base, self.key, self.rpm, self.retries = base.rstrip("/"), key, rpm, retries
        self.s = session or requests.Session()
        self.sleep, self.clock = sleep, clock
        self._calls, self._lock = deque(), threading.Lock()
        self.timeout = timeout  # the sandbox is slow; 20s was too short in production
        self.stats = {"calls": 0, "retries": 0, "errors": 0, "last_failure": None}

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

    def _fail(self, what):
        self.stats["retries"] += 1
        self.stats["last_failure"] = f"{time.strftime('%H:%M:%S')} {what}"[:300]

    def _req(self, method, path, json=None, params=None, idem=None, timeout=None, retries=None):
        if method != "GET" and not idem and not path.startswith("/v1/sandbox"):
            raise ValueError("refusing to write to the TMS without an Idempotency-Key")
        headers = {"User-Agent": "dellivery-ndr-rescue/1.0", "Accept": "application/json"}
        if self.key:
            headers["Authorization"] = f"Bearer {self.key}"
        if idem:
            headers["Idempotency-Key"] = idem
        for attempt in range(retries or self.retries):
            self._throttle()
            self.stats["calls"] += 1
            wait = min(30, 2 ** attempt) * (0.5 + random.random())
            try:
                r = self.s.request(method, self.base + path, json=json, params=params, headers=headers,
                                   timeout=timeout or self.timeout)
            except requests.RequestException as e:
                self._fail(f"{method} {path}: {type(e).__name__}")
                self.sleep(wait)
                continue
            if r.status_code == 429:
                self._fail(f"{method} {path}: 429")
                try:
                    ra = float(r.headers.get("Retry-After") or wait)
                except ValueError:
                    ra = wait
                self.sleep(min(ra, 60))
                continue
            if r.status_code >= 500:
                self._fail(f"{method} {path}: {r.status_code} {r.text[:120]}")
                self.sleep(wait)
                continue
            if r.status_code >= 400:
                self.stats["errors"] += 1
                self.stats["last_failure"] = f"{method} {path}: {r.status_code} {r.text[:200]}"
                raise TMSError(r.status_code, r.text)
            return r.json() if r.content else {}
        self.stats["errors"] += 1
        raise TMSError("retries_exhausted", self.stats["last_failure"])

    # ---- sandbox ----
    def create_tenant(self, name="ndr-rescue"):
        # Each try uses a fresh name: an earlier try may have created the tenant before timing out,
        # and reusing its name made the sandbox answer 500. Creation seeds 2,000 NDRs, so wait long.
        name = f"{name}-{int(time.time())}-{random.randint(1000, 9999)}"
        data = self._req("POST", "/v1/sandbox/tenants", json={"name": name}, timeout=180, retries=1)
        nested = data.get("tenant") or data.get("data") or {}
        self.key = next((d[k] for d in (data, nested) if isinstance(d, dict)
                         for k in ("api_key", "key", "token", "apiKey", "access_token", "secret") if d.get(k)), None)
        if not self.key:
            raise TMSError("no_key_in_response", list(data))  # field names only, never values
        return self.key

    # ---- reads ----
    def ndr_page(self, page, status="open", per_page=50):
        data = self._req("GET", "/v1/ndr", params={"status": status, "page": page, "per_page": per_page})
        if isinstance(data, list):
            return data
        return next((data[k] for k in ("data", "items", "ndrs", "results", "events") if isinstance(data.get(k), list)), [])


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
