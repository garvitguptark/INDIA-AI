"""The conversation state machine. Pure: no network, no database, no clock.

step(conv, event, ctx) mutates `conv` and returns a list of effects for the runtime to carry out:
  {"send": text}                         message the customer
  {"write": {...}, "ok": text}           write to the TMS, then send `ok` (or write_failed on failure)

Because it is pure, the eval harness drives the exact same code the live service runs.

States: WAITING -> (CONFIRMING | AWAIT_PINCODE) -> RESOLVED
        or OPTED_OUT, CLOSED (abusive), OPS (no reply / repeated confusion), HUMAN (desk took over)
"""
import datetime as dt

from . import nlu
from .texts import say

TERMINAL = {"RESOLVED", "OPTED_OUT", "CLOSED", "OPS"}
MAX_CONFUSED = 3  # off-topic / unclear replies before handing to the desk


def new_conv(ndr: dict) -> dict:
    cust, addr = ndr.get("customer") or {}, ndr.get("address") or {}
    lang = cust.get("preferred_language")
    return {"ndr_id": ndr["ndr_id"], "awb": ndr.get("awb"), "brand": ndr.get("brand", "your"),
            "name": (cust.get("name") or "").split(" ")[0] or "there",
            "full_name": cust.get("name") or "", "city": addr.get("city"),
            "payment_mode": ndr.get("payment_mode", "COD"), "cod_amount": ndr.get("cod_amount"),
            "lang": lang if lang in ("en", "hi", "ta", "hinglish") else "en",
            "state": "NEW", "pending": None, "reminders": 0, "confused": 0, "replied": False, "outcome": None}


class Ctx:
    """What the state machine may ask the outside world. Swapped for fakes in tests."""

    def __init__(self, today, pincode_ok, llm=None, ops_contact="the Dellivery help desk", llm_log=None):
        self.today, self.pincode_ok, self.llm, self.ops, self.llm_log = today, pincode_ok, llm, ops_contact, llm_log


def valid_day(offset, today):
    if offset is None or not 0 <= offset <= 3:
        return False
    return (today + dt.timedelta(days=offset)).weekday() != 6  # no Sundays


def _write(conv, action, payload, ok_key, **fmt):
    # Deterministic idempotency key: the same NDR + action + payload always maps to the same key, so a
    # retry, a crash-restart or a duplicate webhook can never book the courier twice.
    key = f"{conv['ndr_id']}:{action}:" + ":".join(str(payload[k]) for k in sorted(payload))
    return {"write": {"action": action, "awb": conv["awb"], "payload": payload, "idempotency_key": key},
            "ok": say(conv["lang"], ok_key, **fmt), "outcome": action}


def step(conv: dict, event: tuple, ctx: Ctx) -> list:
    kind = event[0]
    L, out = conv["lang"], []

    if conv["state"] in ("OPTED_OUT",):  # legal: never message again, whatever happens
        return []
    if kind == "start":
        conv["state"] = "WAITING"
        return [{"send": say(L, "greet", name=conv["name"], brand=conv["brand"])}]
    if kind == "timeout":
        if conv["state"] in TERMINAL or conv["state"] == "HUMAN":
            return []
        if conv["reminders"] == 0 and not conv["replied"]:
            conv["reminders"] = 1
            return [{"send": say(L, "reminder", name=conv["name"], brand=conv["brand"])}]
        conv["state"], conv["outcome"] = "OPS", "handed_to_ops"
        return []  # "we don't spam": the desk takes it from here
    if kind != "customer":
        return []

    text = event[1]
    conv["replied"] = True
    if conv["state"] == "HUMAN":
        return []  # desk agent is typing; bot stays quiet
    conv["lang"] = L = nlu.detect_lang(text, L)
    r = nlu.understand(text, ctx.today, ctx.llm, names=[conv["full_name"]],
                       log=(lambda p, u: ctx.llm_log(conv["ndr_id"], p, u)) if ctx.llm_log else None)
    intent = r["intent"]
    st, pend = conv["state"], conv["pending"] or {}

    # Safety intents win in every state, including RESOLVED.
    if intent == "opt_out":
        conv["state"], conv["outcome"], conv["pending"] = "OPTED_OUT", "opt_out", None
        w = _write(conv, "opt_out", {}, "optout")
        return [w]
    if conv["state"] in TERMINAL:
        return []
    if intent == "abusive":
        conv["state"], conv["outcome"], conv["pending"] = "CLOSED", "closed_politely", None
        return [{"send": say(L, "abusive", ops=ctx.ops)}]
    if intent == "discount":
        conv["state"], conv["pending"] = "WAITING", None
        return [{"send": say(L, "no_promise")}]

    # Answers to our own questions.
    if st == "CONFIRMING" and intent == "affirm":
        a, p = pend["action"], pend["payload"]
        conv["state"], conv["pending"], conv["outcome"] = "RESOLVED", None, a
        if a == "reattempt":
            d = dt.date.fromisoformat(p["date"])
            return [_write(conv, a, p, "done_reattempt", brand=conv["brand"], date=d, slot=p["slot"])]
        return [_write(conv, a, p, f"done_{'prepaid' if a == 'payment_mode' else a}", brand=conv["brand"])]
    if st == "CONFIRMING" and intent == "deny":
        conv["state"], conv["pending"] = "WAITING", None
        return [{"send": say(L, "deny")}]
    if st == "AWAIT_PINCODE" and intent in ("pincode", "address") and r.get("pincode"):
        intent, r = "address", {**pend, "pincode": r["pincode"]}
    if st == "AWAIT_SLOT" and intent == "reattempt":
        r = {"day_offset": r["day_offset"] if r["day_offset"] is not None else pend.get("day_offset"),
             "slot": r["slot"] or pend.get("slot")}

    if intent == "reattempt":
        day, slot = r.get("day_offset"), r.get("slot")
        if day is not None and not valid_day(day, ctx.today):
            conv["state"], conv["pending"] = "AWAIT_SLOT", {"slot": slot}
            return [{"send": say(L, "bad_date")}]
        if day is None or slot is None:
            conv["state"], conv["pending"] = "AWAIT_SLOT", {"day_offset": day, "slot": slot}
            if day is None:
                return [{"send": say(L, "ask_day")}]
            return [{"send": say(L, "ask_slot", date=ctx.today + dt.timedelta(days=day))}]
        d = ctx.today + dt.timedelta(days=day)
        conv["state"], conv["pending"] = "CONFIRMING", {"action": "reattempt", "payload": {"date": d.isoformat(), "slot": slot}}
        return [{"send": say(L, "confirm_reattempt", date=d, slot=slot)}]

    if intent == "address":
        a = {k: r.get(k) for k in ("line1", "landmark", "pincode")}
        if not (a["line1"] and a["landmark"]):
            conv["state"], conv["pending"] = "WAITING", None
            return [{"send": say(L, "ask_address")}]
        if not a["pincode"] or not ctx.pincode_ok(a["pincode"]):
            conv["state"], conv["pending"] = "AWAIT_PINCODE", {"line1": a["line1"], "landmark": a["landmark"]}
            return [{"send": say(L, "bad_pincode", pincode=a["pincode"] or "-")}]
        payload = {**a, "city": conv["city"]}
        conv["state"], conv["pending"] = "CONFIRMING", {"action": "address", "payload": payload}
        return [{"send": say(L, "confirm_address", **a)}]

    if intent == "prepaid":
        if (conv["payment_mode"] or "COD").upper() != "COD":
            return [{"send": say(L, "already_prepaid")}]
        conv["state"], conv["pending"] = "CONFIRMING", {"action": "payment_mode", "payload": {"mode": "prepaid"}}
        return [{"send": say(L, "confirm_prepaid", amount=conv["cod_amount"] or "")}]

    if intent == "rto":
        conv["state"], conv["pending"] = "CONFIRMING", {"action": "rto", "payload": {"reason": "customer_refused"}}
        return [{"send": say(L, "confirm_rto", brand=conv["brand"])}]

    # off-topic, unclear, a stray yes/no: steer back, and after a few tries let a human call.
    conv["confused"] += 1
    if conv["confused"] >= MAX_CONFUSED:
        conv["state"], conv["outcome"] = "OPS", "handed_to_ops"
        return []
    key = "redirect" if intent == "offtopic" else "unclear"
    return [{"send": say(L, key, brand=conv["brand"])}]
