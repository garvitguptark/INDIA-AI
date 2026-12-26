"""SQLite storage. One file, no server: enough for a pilot desk of 40 people."""
import json
import sqlite3
import threading
import time

SCHEMA = """
create table if not exists conv (
  ndr_id text primary key, awb text, phone text, attempted_at text, created_at real,
  first_contact_at real, last_bot_at real, last_customer_at real, resolved_at real,
  state text, outcome text, human integer default 0, data text);
create table if not exists msg (id integer primary key, ndr_id text, sender text, text text, at real, billable integer default 0, sim integer default 0, en text);
create table if not exists tms_write (idem_key text primary key, ndr_id text, action text, awb text, payload text,
  ok_text text, ok_en text, status text, attempts integer default 0, last_error text, at real);
create table if not exists llm_call (id integer primary key, ndr_id text, payload text, tokens_in int, tokens_out int, cost_inr real, at real);
create table if not exists kv (k text primary key, v text);
create index if not exists msg_ndr on msg(ndr_id);
"""


class Store:
    def __init__(self, path):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.RLock()  # ponytail: one writer at a time; move to Postgres if the desk outgrows it
        with self.lock:
            self.db.executescript(SCHEMA)

    def q(self, sql, args=()):
        with self.lock:
            cur = self.db.execute(sql, args)
            self.db.commit()
            return cur.fetchall()

    # kv
    def get(self, k):
        r = self.q("select v from kv where k=?", (k,))
        return r[0]["v"] if r else None

    def put(self, k, v):
        self.q("insert into kv values(?,?) on conflict(k) do update set v=excluded.v", (k, v))

    # conversations
    def has(self, ndr_id):
        return bool(self.q("select 1 from conv where ndr_id=?", (ndr_id,)))

    def insert_conv(self, conv, ndr):
        self.q("insert or ignore into conv(ndr_id,awb,phone,attempted_at,created_at,state,data) values(?,?,?,?,?,?,?)",
               (conv["ndr_id"], conv["awb"], (ndr.get("customer") or {}).get("phone"), ndr.get("attempted_at"),
                time.time(), conv["state"], json.dumps(conv)))

    def load(self, ndr_id):
        r = self.q("select * from conv where ndr_id=?", (ndr_id,))
        return (json.loads(r[0]["data"]), r[0]) if r else (None, None)

    def save(self, conv):
        resolved = time.time() if conv["state"] in ("RESOLVED", "OPTED_OUT", "CLOSED", "OPS") else None
        self.q("update conv set state=?, outcome=?, data=?, resolved_at=coalesce(resolved_at, ?) where ndr_id=?",
               (conv["state"], conv.get("outcome"), json.dumps(conv), resolved, conv["ndr_id"]))

    def add_msg(self, ndr_id, sender, text, billable=0, sim=0, en=None):
        now = time.time()
        en = en if en is not None else getattr(text, "en", None)
        self.q("insert into msg(ndr_id,sender,text,at,billable,sim,en) values(?,?,?,?,?,?,?)",
               (ndr_id, sender, str(text), now, billable, sim, en))
        col = {"bot": "last_bot_at", "agent": "last_bot_at", "customer": "last_customer_at"}.get(sender)
        if col:
            self.q(f"update conv set {col}=? where ndr_id=?", (now, ndr_id))
        if sender in ("bot", "agent"):
            self.q("update conv set first_contact_at=coalesce(first_contact_at, ?) where ndr_id=?", (now, ndr_id))

    def msgs(self, ndr_id):
        return [dict(r) for r in self.q("select sender,text,at,sim,en from msg where ndr_id=? order by id", (ndr_id,))]
