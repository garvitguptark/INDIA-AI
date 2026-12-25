"""Small checks for the rules that must never break. Run: python -m tests.test_core"""
import datetime as dt

from app import agent, nlu, pii
from app.tms import TMS
from eval.fake_tms import FakeTMS

FRI = dt.date(2026, 12, 25)  # +2 days is a Sunday


def run(turns, today=FRI):
    conv = agent.new_conv({"ndr_id": "X", "awb": "A1", "brand": "boAt", "customer": {"name": "Ravi"}, "address": {"city": "Pune"}})
    ctx, out = agent.Ctx(today, lambda p: len(p) == 6), []
    out += agent.step(conv, ("start",), ctx)
    for t in turns:
        out += agent.step(conv, ("customer", t), ctx)
    return conv, out


# Sunday and range rules
assert agent.valid_day(1, FRI) and not agent.valid_day(2, FRI) and not agent.valid_day(4, FRI)
conv, out = run(["parso shaam", "kal shaam", "haan"])
assert "Ravivaar" in out[1]["send"] and out[-1]["write"]["payload"] == {"date": "2026-12-26", "slot": "evening"}, out

# asks for the missing half, then merges
conv, out = run(["tomorrow please", "evening", "yes"])
assert out[-1]["write"]["payload"]["slot"] == "evening"

# idempotency key is deterministic, so a replay can't double-book
a, b = run(["kal subah", "haan"])[1][-1], run(["kal subah", "haan"])[1][-1]
assert a["write"]["idempotency_key"] == b["write"]["idempotency_key"]

# STOP wins everywhere and silences the bot, including timers
conv, out = run(["kal subah", "STOP", "hello?"])
assert conv["state"] == "OPTED_OUT" and agent.step(conv, ("timeout",), agent.Ctx(FRI, None)) == []

# TMS client refuses an unkeyed write and survives a 30% failure rate
t = TMS("http://fake", key="k", session=FakeTMS(fail_rate=0.3, seed=3), rpm=10**9, sleep=lambda s: None)
try:
    t._req("POST", "/v1/shipments/A1/rto", json={})
    raise AssertionError("unkeyed write allowed")
except ValueError:
    pass
for i in range(30):
    t.write("reattempt", f"A{i}", {"date": "2026-12-26", "slot": "morning"}, f"k{i}")
assert len(t.s.applied) == 30, len(t.s.applied)

# rate limiter: 31st call in a minute waits
waits = []
t2 = TMS("http://fake", key="k", session=FakeTMS(), rpm=30, sleep=waits.append, clock=lambda: 0.0)
for _ in range(30):
    t2._throttle()
assert not waits
t2.clock = lambda: 1.0 if not waits else 61.0
t2._throttle()
assert waits and waits[0] > 58, waits

# PII never reaches the LLM: addresses are gated, numbers redacted
assert nlu.classify("Flat 4, Rose Villa, near temple, 560001", FRI)["intent"] == "address"
assert not pii.leaks(pii.redact("call 9876543210 at 560001"))
print("core ok")
