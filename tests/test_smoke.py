"""End-to-end smoke test of the runtime against the flaky fake TMS: poll -> chat -> write -> dashboard stats.
Run: python -m tests.test_smoke"""
import json
import os
import pathlib
import tempfile

os.environ.update(DB_PATH=tempfile.mktemp(suffix=".db"), DISABLE_WORKER="1", TMS_API_KEY="")
os.environ.pop("LLM_API_KEY", None), os.environ.pop("GROQ_API_KEY", None)

from app import main  # noqa: E402
from eval.fake_tms import FakeTMS  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[1]
ndrs = [{"ndr_id": f"N{i}", "awb": f"AWB{i}", "brand": "boAt", "payment_mode": "COD", "cod_amount": 499,
         "attempted_at": "2026-12-25T08:00:00Z", "customer": {"name": "Ravi Kumar", "phone": "98765432%02d" % i,
         "preferred_language": None}, "address": {"line1": "1, X Road", "city": "Pune", "pincode": "411001"}}
        for i in range(120)]
fake = FakeTMS(fail_rate=0.3, seed=1, ndrs=ndrs, bad_pincodes={"411099"})
main.tms.s, main.tms.sleep, main.tms.key = fake, (lambda s: None), None
import datetime as dt  # noqa: E402
main.today = lambda: dt.date(2026, 12, 28)  # a Monday, so "kal" is never a Sunday

main.poll_once()
main.poll_once()  # second poll must not duplicate anything
assert main.stats()["total"] == 120, main.stats()


def say(nid, text):
    main.store.add_msg(nid, "customer", text)
    main.handle(nid, ("customer", text))


say("N1", "kal shaam aa jao"); say("N1", "haan sahi hai")
say("N2", "Address galat hai. Flat 9, MG Road, Metro ke paas, pincode 411099")  # unserviceable
say("N2", "Sorry, 411021 hai"); say("N2", "haan")
say("N3", "STOP"); say("N3", "hello?")
say("N4", "Discount do toh le lunga")
for _ in range(10):
    main.flush_writes()

c1 = main.conv_detail("N1")
assert c1["writes"][0]["status"] == "done" and c1["conv"]["state"] == "RESOLVED", c1
assert any("411099" in m["text"] for m in main.store.msgs("N2")), "bad pincode not rejected"
assert main.conv_detail("N2")["writes"][0]["status"] == "done"
n3 = main.store.msgs("N3")
assert [m["sender"] for m in n3].count("bot") == 2 and n3[-1]["sender"] == "customer", n3  # greet + opt-out ack only
assert not main.conv_detail("N4")["writes"]
assert len([a for a in fake.applied if a["action"] == "reattempt"]) == 1, "double-booked!"
assert "9876543201" not in json.dumps(main.convs()), "phone leaked to dashboard"
s = main.stats()
assert s["rescued"] == 2 and s["opted_out"] == 1, s
print("smoke ok:", {k: s[k] for k in ("total", "rescued", "opted_out", "cost_total_inr", "cost_per_rescue_inr", "reached_30min_pct")})
