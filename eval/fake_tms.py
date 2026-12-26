"""In-memory stand-in for the TMS sandbox that behaves badly on purpose:
random 500s (including 500s AFTER the write was applied, the nastiest case), 429s, and
Idempotency-Key dedupe exactly as Karan described. Used by the eval to prove no double-booking."""
import datetime
import json
import random


class Resp:
    def __init__(self, status, body=None, headers=None):
        self.status_code, self.headers = status, headers or {}
        self.text = json.dumps(body) if body is not None else ""
        self.content = self.text.encode()

    def json(self):
        return json.loads(self.text)


class FakeTMS:
    def __init__(self, fail_rate=0.0, seed=0, bad_pincodes=(), ndrs=()):
        self.rng = random.Random(seed)
        self.ndrs = list(ndrs)
        self.fail_rate, self.bad_pincodes = fail_rate, set(bad_pincodes)
        self.applied = []          # writes the TMS actually applied (what a courier would see)
        self.seen_keys = {}        # Idempotency-Key -> response
        self.requests = 0

    def request(self, method, url, json=None, params=None, headers=None, timeout=None):
        self.requests += 1
        path = url.split("/v1/", 1)[1]
        if self.rng.random() < self.fail_rate / 3:
            return Resp(429, {"error": "rate"}, {"Retry-After": "0"})
        if method == "POST" and path == "sandbox/tenants":
            return Resp(201, {"api_key": "test-key"})
        if method == "GET" and path == "ndr":
            if self.rng.random() < self.fail_rate:
                return Resp(500, {"error": "boom"})
            page, per = int(params.get("page", 1)), int(params.get("per_page", 50))
            return Resp(200, {"data": self.ndrs[(page - 1) * per: page * per], "page": page})
        if method == "POST" and path == "sandbox/ndr":
            n = len(self.ndrs) + 1
            ndr = {"ndr_id": f"NDRDEMO{n:05d}", "awb": f"DLVDEMO{n:06d}", "brand": "boAt",
                   "reason_code": json.get("reason_code"), "payment_mode": "COD", "cod_amount": 599,
                   "attempted_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                   "customer": {"name": json.get("customer_name"), "phone": "9000000000",
                                "preferred_language": json.get("language")},
                   "address": {"line1": "1, Demo Street", "city": "Chennai", "pincode": "600020"}}
            self.ndrs.insert(0, ndr)
            return Resp(201, {"ndr": ndr})
        if method == "GET" and path.startswith("pincodes/"):
            if self.rng.random() < self.fail_rate:
                return Resp(500, {"error": "boom"})
            pin = path.split("/")[1]
            return Resp(200, {"pincode": pin, "serviceable": pin not in self.bad_pincodes})
        if method == "POST" and path.startswith("shipments/"):
            if self.rng.random() < self.fail_rate / 2:
                return Resp(500, {"error": "boom"})  # failed before applying
            key = (headers or {}).get("Idempotency-Key")
            if key and key in self.seen_keys:
                return Resp(200, self.seen_keys[key])
            awb, action = path.split("/")[1:3]
            self.applied.append({"awb": awb, "action": action, "payload": json, "key": key})
            body = {"ok": True, "awb": awb, "action": action}
            if key:
                self.seen_keys[key] = body
            if self.rng.random() < self.fail_rate / 2:
                return Resp(500, {"error": "boom after apply"})  # applied, but the caller sees a failure
            return Resp(200, body)
        return Resp(404, {"error": "not found"})
