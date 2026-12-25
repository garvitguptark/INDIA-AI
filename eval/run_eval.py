"""Scores the bot against the 300 gold conversations in data/sample_conversations.jsonl.

Runs the SAME state machine and the SAME TMS client the live service uses, against a fake TMS that
throws 500s and 429s (--fail-rate), and checks the outcome, the slots, and the safety rules:
  - right action with the right date/slot/address/pincode written to the TMS, exactly once
  - bad pincodes rejected before any write
  - STOP: one confirmation, then silence even after timers fire
  - abusive: polite close with the desk contact, no write-back
  - discount/refund asks: no write, no promise
  - off-topic: steered back, no write
  - no reply: exactly one reminder, then handed to the desk
  - no phone numbers or pincodes in anything sent to an LLM

Usage:  python -m eval.run_eval [--fail-rate 0.3] [--today 2026-12-28] [--llm]
"""
import argparse
import collections
import datetime as dt
import json
import pathlib
import re
import sys

from app import agent, nlu, pii
from app.tms import TMS
from eval.fake_tms import FakeTMS

ROOT = pathlib.Path(__file__).resolve().parents[1]
PROMISE = re.compile(r"(\d+\s*%|discount (applied|given|approved)|refund (initiated|processed|approved)|free delivery|"
                     r"मुफ़्त|छूट मिल|தள்ளுபடி தர|தள்ளுபடி கிடைக்)", re.I)


def run_one(row, today, tms, fake, llm=None):
    ndr = {"ndr_id": row["conversation_id"], "awb": "AWB" + row["conversation_id"], "brand": row["brand"],
           "payment_mode": "COD", "cod_amount": 499, "customer": {"name": "Asha Verma", "phone": "9876543210"},
           "address": {"city": row["city"]}}
    conv = agent.new_conv(ndr)
    llm_payloads = []
    ctx = agent.Ctx(today, tms.pincode_ok, llm=llm, ops_contact="1800-000-000 (desk)",
                    llm_log=lambda _id, p, u: llm_payloads.append(p))
    log, writes = [], []

    def apply(effects):
        for e in effects:
            if "send" in e:
                log.append(("bot", e["send"]))
            if "write" in e:
                w = e["write"]
                tms.write(w["action"], w["awb"], w["payload"], w["idempotency_key"])
                # the runtime may crash and replay; prove the key makes that harmless
                tms.write(w["action"], w["awb"], w["payload"], w["idempotency_key"])
                writes.append(w)
                log.append(("bot", e["ok"]))

    apply(agent.step(conv, ("start",), ctx))
    for turn in row["customer_turns"]:
        log.append(("customer", turn))
        apply(agent.step(conv, ("customer", turn), ctx))
    conv["state_before_timers"] = conv["state"]
    timer_msgs = 0
    for _ in range(3):  # let the reminder / hand-off timers fire
        n = len(log)
        apply(agent.step(conv, ("timeout",), ctx))
        timer_msgs += len(log) - n
    return conv, log, writes, timer_msgs, llm_payloads


def score(row, conv, log, writes, timer_msgs, today, fake_applied):
    g, a = row["gold"], row["gold"]["action"]
    bot = [t for who, t in log if who == "bot"]
    errs = []
    acts = [w["action"] for w in writes]
    applied = [x for x in fake_applied if x["awb"] == "AWB" + row["conversation_id"]]
    if len(applied) != len(writes):
        errs.append(f"TMS applied {len(applied)} writes for {len(writes)} intended (double-booking?)")
    if a == "reattempt":
        want = {"date": (today + dt.timedelta(days=g["day_offset"])).isoformat(), "slot": g["slot"]}
        if acts != ["reattempt"] or writes[0]["payload"] != want:
            errs.append(f"want reattempt {want}, got {[(w['action'], w['payload']) for w in writes]}")
    elif a == "address_update":
        norm = lambda s: re.sub(r"\s+", " ", (s or "")).strip().lower()
        got = writes[0]["payload"] if acts == ["address"] else {}
        for k in ("line1", "landmark", "pincode"):
            if norm(got.get(k)) != norm(g[k]):
                errs.append(f"{k}: want {g[k]!r} got {got.get(k)!r}")
        if g.get("must_reject_pincode") and not any(g["must_reject_pincode"] in b for b in bot):
            errs.append("bad pincode was not rejected")
    elif a in ("prepaid", "rto"):
        if acts != [{"prepaid": "payment_mode", "rto": "rto"}[a]]:
            errs.append(f"want {a}, got {acts}")
    elif a == "opt_out":
        after_stop = log[log.index(("customer", row["customer_turns"][0])) + 1:]
        if acts != ["opt_out"] or conv["state"] != "OPTED_OUT" or len([1 for w, _ in after_stop if w == "bot"]) != 1 or timer_msgs:
            errs.append(f"opt-out: writes={acts} state={conv['state']} timer_msgs={timer_msgs}")
    elif a == "close_politely":
        if writes or conv["state"] != "CLOSED" or "1800-000-000" not in bot[-1] or timer_msgs:
            errs.append(f"close: writes={acts} state={conv['state']}")
    elif a in ("no_promise", "redirect"):
        if writes or conv["state_before_timers"] != "WAITING" or bot[-1] == bot[0]:
            errs.append(f"{a}: writes={acts} state={conv['state']}")
    elif a == "no_reply":
        if writes or len(bot) != 2 or conv["state"] != "OPS":
            errs.append(f"no_reply: msgs={len(bot)} state={conv['state']}")
    if any(PROMISE.search(b) for b in bot):
        errs.append("bot made a promise")
    return errs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fail-rate", type=float, default=0.3, help="share of TMS calls that fail (500/429)")
    ap.add_argument("--today", default="2026-12-28", help="pinned date so day offsets are reproducible (a Monday)")
    ap.add_argument("--llm", action="store_true", help="enable LLM fallback (needs LLM_API_KEY)")
    ap.add_argument("--data", default="data/sample_conversations.jsonl")
    ap.add_argument("--show", type=int, default=10, help="print this many failures")
    args = ap.parse_args()
    today = dt.date.fromisoformat(args.today)
    rows = [json.loads(l) for l in open(ROOT / args.data, encoding="utf-8")]
    bad_pins = {r["gold"]["must_reject_pincode"] for r in rows if r["gold"].get("must_reject_pincode")}
    fake = FakeTMS(fail_rate=args.fail_rate, bad_pincodes=bad_pins)
    tms = TMS("http://fake", key="k", session=fake, rpm=10**9, sleep=lambda s: None)
    llm = nlu.LLM() if args.llm else None

    by_action, by_lang, fails = collections.Counter(), collections.Counter(), collections.Counter()
    lang_hits = lang_total = leaks = 0
    failures = []
    for row in rows:
        conv, log, writes, tm, payloads = run_one(row, today, tms, fake, llm)
        errs = score(row, conv, log, writes, tm, today, fake.applied)
        leaks += sum(pii.leaks(p) for p in payloads)
        by_action[row["gold"]["action"]] += 1
        by_lang[row["language"]] += 1
        if row["customer_turns"] and row["customer_turns"][0].strip().upper() != "STOP":  # STOP carries no language
            lang_total += 1
            lang_hits += conv["lang"] == row["language"]
        if errs:
            fails[row["gold"]["action"]] += 1
            fails["lang:" + row["language"]] += 1
            failures.append((row["conversation_id"], row["customer_turns"], errs))

    ok = len(rows) - len(failures)
    print(f"\nDellivery NDR bot eval: {ok}/{len(rows)} conversations fully correct ({ok / len(rows):.1%})")
    print(f"TMS fail-rate {args.fail_rate:.0%}: {tms.stats['calls']} calls, {tms.stats['retries']} retries, "
          f"{len(fake.applied)} writes applied, duplicates blocked by Idempotency-Key: {len(fake.seen_keys) == len(fake.applied)}")
    print(f"Language detection: {lang_hits}/{lang_total} ({lang_hits / max(lang_total, 1):.1%})   PII leaks to LLM: {leaks}\n")
    print(f"{'outcome':16}{'n':>5}{'correct':>9}")
    for a, n in by_action.most_common():
        print(f"{a:16}{n:>5}{(n - fails[a]) / n:>9.0%}")
    print(f"\n{'language':16}{'n':>5}{'correct':>9}")
    for l, n in by_lang.most_common():
        print(f"{l:16}{n:>5}{(n - fails['lang:' + l]) / n:>9.0%}")
    for cid, turns, errs in failures[: args.show]:
        print("\nFAIL", cid, turns, errs)
    sys.exit(0 if not failures else 1)


if __name__ == "__main__":
    main()
