"""Runtime: polls the TMS, runs conversations, executes writes, serves the desk dashboard.

Messages go to a built-in customer chat simulator (/c/{ndr_id}) in this pilot; swapping in a WhatsApp
BSP means replacing send() and the /api/convs/{id}/customer webhook, nothing else.
"""
import datetime as dt
import hashlib
import json
import os
import pathlib
import statistics
import threading
import time
import traceback
from zoneinfo import ZoneInfo

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse

NO_CACHE = {"Cache-Control": "no-store"}

from . import agent, nlu
from .store import Store
from .tms import TMS, TMSError

IST = ZoneInfo("Asia/Kolkata")
ENV = os.getenv
POLL_SECONDS = int(ENV("POLL_SECONDS", "60"))
POLL_PAGES = int(ENV("POLL_PAGES", "8"))  # pages per cycle: 2,000 NDRs = 40 pages, and we only get 30 calls/min
REMINDER_MIN = float(ENV("REMINDER_MINUTES", "60"))       # no reply this long after our message -> one reminder
SIMULATE = ENV("SIMULATE_CUSTOMERS", "1") == "1"          # sandbox has no real customers: replay the pack's chats
MSG_COST_INR = float(ENV("MSG_COST_INR", "0.12"))         # per business-initiated template message (greeting, reminder)
OPS_CONTACT = ENV("OPS_CONTACT", "the Dellivery help desk on 1800-000-000")
STATIC = pathlib.Path(__file__).parent / "static"

store = Store(ENV("DB_PATH", "ndr.db"))
tms = TMS(ENV("TMS_BASE_URL", "https://d2fx6o52qv8n2b.cloudfront.net"), ENV("TMS_API_KEY") or store.get("tms_key"))
llm = nlu.LLM()
lock = threading.RLock()  # ponytail: one lock for all conversations; per-conversation locks if this gets busy
status = {"simulated_customers": SIMULATE, "mode": "connecting", "phase": "starting", "last_poll": None, "last_error": None, "ingested": 0, "next_page": 1,
          "ndr_fields": None}


def today():
    return dt.datetime.now(IST).date()


def ctx():
    return agent.Ctx(today(), tms.pincode_ok, llm=llm, ops_contact=OPS_CONTACT,
                     llm_log=lambda nid, p, u: store.q(
                         "insert into llm_call(ndr_id,payload,tokens_in,tokens_out,cost_inr,at) values(?,?,?,?,?,?)",
                         (nid, p, u["tokens_in"], u["tokens_out"], u["cost_inr"], time.time())))


def handle(ndr_id, event):
    """Run one event through the state machine and carry out its effects."""
    with lock:
        conv, _ = store.load(ndr_id)
        if not conv:
            return
        effects = agent.step(conv, event, ctx())
        store.save(conv)
        billable = int(event[0] in ("start", "timeout"))  # replies inside the 24h service window are free
        for e in effects:
            if "send" in e:
                store.add_msg(ndr_id, "bot", e["send"], billable)
            if "write" in e:
                w = e["write"]
                if w["action"] == "opt_out":  # honour STOP locally at once; the TMS call can follow
                    store.add_msg(ndr_id, "bot", e["ok"])
                    e["ok"] = ""
                store.q("insert or ignore into tms_write(idem_key,ndr_id,action,awb,payload,ok_text,ok_en,status,at) "
                        "values(?,?,?,?,?,?,?,'pending',?)", (w["idempotency_key"], ndr_id, w["action"], w["awb"],
                                                             json.dumps(w["payload"]), str(e["ok"]),
                                                             getattr(e["ok"], "en", None), time.time()))


def ingest(ndr):
    if not isinstance(ndr, dict):
        return
    if not ndr.get("ndr_id") and ndr.get("id"):
        ndr = {**ndr, "ndr_id": ndr["id"]}
    if not ndr.get("ndr_id") or store.has(ndr["ndr_id"]):
        return  # polling + webhook both deliver the same event; first one wins
    conv = agent.new_conv(ndr)
    store.insert_conv(conv, ndr)
    status["ingested"] += 1
    handle(conv["ndr_id"], ("start",))


def flush_writes():
    """Send queued TMS writes. A write that hit 5xx stays pending and is retried with the SAME key."""
    for w in store.q("select * from tms_write where status='pending' order by at limit 20"):
        try:
            tms.write(w["action"], w["awb"], json.loads(w["payload"]), w["idem_key"])
        except TMSError as e:
            store.q("update tms_write set attempts=attempts+1, last_error=? where idem_key=?", (str(e), w["idem_key"]))
            if e.status != "retries_exhausted" or w["attempts"] >= 5:  # 4xx, or still failing after ~6 rounds
                store.q("update tms_write set status='failed' where idem_key=?", (w["idem_key"],))
                if w["action"] == "opt_out":
                    continue  # still opted out on our side; the desk sees the failed write
                with lock:
                    conv, _ = store.load(w["ndr_id"])
                    conv["state"], conv["outcome"] = "OPS", "write_failed"
                    store.save(conv)
                    if w["action"] != "opt_out":
                        store.add_msg(w["ndr_id"], "bot", agent.say(conv["lang"], "write_failed"))
            continue
        store.q("update tms_write set status='done', attempts=attempts+1 where idem_key=?", (w["idem_key"],))
        if w["ok_text"]:
            store.add_msg(w["ndr_id"], "bot", w["ok_text"], en=w["ok_en"])


def run_timers():
    cutoff = time.time() - REMINDER_MIN * 60
    for r in store.q("select ndr_id from conv where state in ('WAITING','CONFIRMING','AWAIT_PINCODE','AWAIT_SLOT') "
                     "and human=0 and last_bot_at < ? and (last_customer_at is null or last_customer_at < last_bot_at)",
                     (cutoff,)):
        handle(r["ndr_id"], ("timeout",))


def offline_demo(reason):
    """Sandbox unusable: switch to the bundled 2,000 pack NDRs behind a deliberately flaky in-process TMS,
    so the desk and the bot can still be demoed. Shown loudly on the dashboard; nothing pretends to be live."""
    from eval.fake_tms import FakeTMS
    now = dt.datetime.now(dt.timezone.utc)
    ndrs = []
    for i, line in enumerate(open(pathlib.Path(__file__).parents[1] / "data/ndr_events.jsonl", encoding="utf-8")):
        n = json.loads(line)
        n["attempted_at"] = (now - dt.timedelta(minutes=5 + i % 20)).isoformat()  # fresh, like the sandbox does
        ndrs.append(n)
    tms.s, tms.key = FakeTMS(fail_rate=0.1, ndrs=ndrs[:int(ENV("DEMO_NDRS", "200"))]), "offline-demo"
    tms.rpm = 600  # the simulated TMS is in-process; the 30/min limit protects the real sandbox only
    global REMINDER_MIN
    if not ENV("REMINDER_MINUTES"):
        REMINDER_MIN = 3  # so a demo shows the reminder and the desk hand-off within minutes
    status["mode"] = f"OFFLINE DEMO: pack NDRs on a simulated TMS ({reason})"


# ---------- simulated customers ----------
SCRIPTS = {}


def _scripts():
    if not SCRIPTS:
        for line in open(pathlib.Path(__file__).parents[1] / "data/sample_conversations.jsonl", encoding="utf-8"):
            r = json.loads(line)
            SCRIPTS.setdefault(r["language"], []).append(r["customer_turns"])
            SCRIPTS.setdefault("any", []).append(r["customer_turns"])
    return SCRIPTS


def script_for(conv):
    """Deterministic pick of a pack test chat for this NDR, in its language when the NDR has one."""
    pool = _scripts().get(conv["lang"]) or _scripts()["any"]
    h = int(hashlib.sha1(conv["ndr_id"].encode()).hexdigest(), 16)
    return pool[h % len(pool)], 10 + h % 150  # first reply 10s to ~2.5 min after our greeting


def simulate_customers(limit=4):
    """Post the next scripted customer turn where the bot is waiting. Marked sim=1 in the message log."""
    if not SIMULATE:
        return
    now = time.time()
    rows = store.q("select ndr_id, last_bot_at, last_customer_at from conv where human=0 and state in "
                   "('WAITING','CONFIRMING','AWAIT_PINCODE','AWAIT_SLOT') and last_bot_at is not null "
                   "and (last_customer_at is null or last_customer_at < last_bot_at) order by last_bot_at limit 200")
    sent = 0
    for r in rows:
        conv, _ = store.load(r["ndr_id"])
        turns, delay = script_for(conv)
        done = len([m for m in store.msgs(r["ndr_id"]) if m["sender"] == "customer"])
        if done >= len(turns) or now - r["last_bot_at"] < (delay if done == 0 else 8):
            continue
        store.add_msg(r["ndr_id"], "customer", turns[done], sim=1, en=nlu.gloss(turns[done], today()))
        handle(r["ndr_id"], ("customer", turns[done]))
        sent += 1
        if sent >= limit:
            return


def ensure_key():
    if tms.key:
        return
    if ENV("DEMO_MODE") == "1":
        return offline_demo("DEMO_MODE=1")
    status["phase"] = "creating sandbox tenant (can take a minute)"
    try:
        store.put("tms_key", tms.create_tenant())
        status["mode"] = "live sandbox"
    except TMSError:
        status["tenant_failures"] = status.get("tenant_failures", 0) + 1
        if status["tenant_failures"] >= int(ENV("TENANT_TRIES", "3")):
            return offline_demo("sandbox kept failing to create a tenant: " + str(tms.stats["last_failure"])[:120])
        raise


def poll_once():
    """Read up to POLL_PAGES pages, resuming where the last cycle stopped, so polling never eats the
    whole 30/min budget that writes and pincode checks also need."""
    ensure_key()
    status["phase"] = "polling NDR feed"
    for _ in range(POLL_PAGES):
        page = status["next_page"]
        items = tms.ndr_page(page)
        if items and not status["ndr_fields"]:
            status["ndr_fields"] = sorted(items[0]) if isinstance(items[0], dict) else type(items[0]).__name__
        for ndr in items:
            ingest(ndr)
        status["next_page"] = page + 1 if len(items) >= 50 else 1
        if status["next_page"] == 1:
            break
    status["last_poll"] = time.time()
    status["phase"] = "running"


def worker():
    last_poll = 0
    while True:
        try:
            flush_writes()  # writes first: they matter more than reading the next page
            if time.time() - last_poll >= POLL_SECONDS:
                last_poll = time.time()
                poll_once()
            run_timers()
            simulate_customers()
            status["last_error"] = None
        except Exception as e:  # keep the loop alive; show the error on the dashboard
            status["last_error"] = f"{type(e).__name__}: {e}"[:400]
            last_poll = time.time() - POLL_SECONDS + 20  # retry in ~20s, not on every 2s tick
            traceback.print_exc()
        time.sleep(2)


app = FastAPI(title="Dellivery NDR rescue")


@app.on_event("startup")
def _start():
    if ENV("DISABLE_WORKER") != "1":
        threading.Thread(target=worker, daemon=True).start()


@app.get("/")
def dashboard():
    return FileResponse(STATIC / "desk.html", headers=NO_CACHE)


@app.get("/c/{ndr_id}")
def customer_view(ndr_id: str):
    return FileResponse(STATIC / "customer.html", headers=NO_CACHE)


@app.post("/webhooks/tms")
async def webhook(req: Request):
    body = await req.json()
    ingest(body.get("data") or body.get("ndr") or body)
    return {"ok": True}


def mask(phone):
    return f"******{phone[-4:]}" if phone else ""


@app.get("/api/convs")
def convs(state: str = "", q: str = "", limit: int = 200):
    sql, args = "select * from conv where 1=1", []
    if state:
        sql += " and state=?"
        args.append(state)
    if q:
        sql += " and (ndr_id like ? or awb like ?)"
        args += [f"%{q}%"] * 2
    sql = sql.replace("select *", "select *, (select text from msg m where m.ndr_id=conv.ndr_id order by id desc limit 1) last_text,"
                      " (select sender from msg m where m.ndr_id=conv.ndr_id order by id desc limit 1) last_sender", 1)
    rows = store.q(sql + " order by max(coalesce(last_customer_at,0), coalesce(last_bot_at,0), created_at) desc limit ?",
                   (*args, limit))
    out = []
    for r in rows:
        d = json.loads(r["data"])
        out.append({"ndr_id": r["ndr_id"], "awb": r["awb"], "brand": d["brand"], "name": d["name"], "lang": d["lang"],
                    "phone": mask(r["phone"]), "state": r["state"], "outcome": r["outcome"], "human": r["human"],
                    "replied": d["replied"], "last": max(r["last_customer_at"] or 0, r["last_bot_at"] or 0) or r["created_at"],
                    "last_text": (r["last_text"] or "")[:90], "last_sender": r["last_sender"]})
    return out


@app.get("/api/convs/{ndr_id}")
def conv_detail(ndr_id: str):
    conv, row = store.load(ndr_id)
    if not conv:
        raise HTTPException(404)
    writes = [dict(w) for w in store.q("select action,payload,status,attempts,last_error,idem_key from tms_write where ndr_id=?", (ndr_id,))]
    return {"conv": {**conv, "full_name": None, "phone": mask(row["phone"])}, "messages": store.msgs(ndr_id), "writes": writes}


@app.post("/api/convs/{ndr_id}/customer")
async def customer_says(ndr_id: str, req: Request):
    text = (await req.json()).get("text", "").strip()[:1000]
    if not text or not store.has(ndr_id):
        raise HTTPException(400)
    store.add_msg(ndr_id, "customer", text, en=nlu.gloss(text, today()))
    handle(ndr_id, ("customer", text))
    return {"ok": True}


@app.post("/api/convs/{ndr_id}/takeover")
def takeover(ndr_id: str):
    with lock:
        conv, _ = store.load(ndr_id)
        if conv["state"] == "OPTED_OUT":
            raise HTTPException(409, "customer opted out")
        conv["before_human"], conv["state"] = conv["state"], "HUMAN"
        store.save(conv)
        store.q("update conv set human=1 where ndr_id=?", (ndr_id,))
    return {"ok": True}


@app.post("/api/convs/{ndr_id}/release")
def release(ndr_id: str):
    with lock:
        conv, _ = store.load(ndr_id)
        conv["state"] = "WAITING" if conv.get("before_human") in (None, "OPS", "CLOSED") else conv["before_human"]
        store.save(conv)
        store.q("update conv set human=0 where ndr_id=?", (ndr_id,))
    return {"ok": True}


@app.post("/api/convs/{ndr_id}/agent")
async def agent_says(ndr_id: str, req: Request):
    text = (await req.json()).get("text", "").strip()[:1000]
    conv, _ = store.load(ndr_id)
    if not conv or not text:
        raise HTTPException(400)
    if conv["state"] == "OPTED_OUT":
        raise HTTPException(409, "customer opted out: legal says no more messages")
    store.add_msg(ndr_id, "agent", text)
    return {"ok": True}


@app.post("/api/convs/{ndr_id}/timeout")
def fast_forward(ndr_id: str):
    """Demo only: pretend the reminder timer fired now."""
    handle(ndr_id, ("timeout",))
    return {"ok": True}


@app.post("/api/demo/ndr")
async def demo_ndr(req: Request):
    """Ask the TMS sandbox to create one fresh NDR, then pull it in."""
    b = await req.json()
    ensure_key()
    data = tms._req("POST", "/v1/sandbox/ndr", json={"reason_code": b.get("reason_code", "CUSTOMER_NOT_REACHABLE"),
                                                       "language": b.get("language", "en"),
                                                       "customer_name": b.get("customer_name", "Demo Customer")})
    ndr = data.get("ndr") or data.get("data") or data
    ingest(ndr)
    return {"ndr_id": ndr.get("ndr_id")}


@app.get("/api/stats")
def stats():
    rows = store.q("select state,outcome,human,attempted_at,first_contact_at,resolved_at,last_customer_at from conv")
    done = {r["ndr_id"] for r in store.q("select ndr_id from tms_write where status='done' and action in ('reattempt','address','payment_mode')")}
    n = len(rows)
    by = lambda col, v: sum(1 for r in rows if r[col] == v)
    msg_cost = (store.q("select count(*) c from msg where billable=1")[0]["c"] or 0) * MSG_COST_INR
    llm_cost = store.q("select coalesce(sum(cost_inr),0) c from llm_call")[0]["c"]
    reach = []
    for r in rows:
        if r["first_contact_at"] and r["attempted_at"]:
            try:
                t = dt.datetime.fromisoformat(r["attempted_at"].replace("Z", "+00:00")).timestamp()
                reach.append(r["first_contact_at"] - t)
            except ValueError:
                pass
    resolve = [r["resolved_at"] - r["first_contact_at"] for r in rows if r["resolved_at"] and r["first_contact_at"]
               and r["outcome"] in ("reattempt", "address", "payment_mode")]
    rescued = len(done)
    return {
        "total": n, "replied": sum(1 for r in rows if r["last_customer_at"]),
        "rescued": rescued, "rto": by("outcome", "rto"), "opted_out": by("state", "OPTED_OUT"),
        "closed": by("state", "CLOSED"), "with_desk": by("state", "OPS") + by("state", "HUMAN"),
        "in_progress": sum(1 for r in rows if r["state"] in ("WAITING", "CONFIRMING", "AWAIT_PINCODE", "AWAIT_SLOT")),
        "reached_30min_pct": round(100 * sum(1 for x in reach if x <= 1800) / len(reach), 1) if reach else None,
        "median_resolve_min": round(statistics.median(resolve) / 60, 1) if resolve else None,
        "cost_total_inr": round(msg_cost + llm_cost, 2), "cost_llm_inr": round(llm_cost, 4),
        "cost_per_rescue_inr": round((msg_cost + llm_cost) / rescued, 2) if rescued else None,
        "cost_per_ndr_inr": round((msg_cost + llm_cost) / n, 3) if n else None,
        "llm": llm.model if llm.enabled else "off (rules only)",
        "tms": {**tms.stats, "connected": bool(tms.key)}, "worker": status,
        "writes_pending": store.q("select count(*) c from tms_write where status='pending'")[0]["c"],
    }
