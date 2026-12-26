# Dellivery NDR rescue

A chat agent that rescues failed cash-on-delivery shipments for Dellivery. When the courier marks an NDR
(non-delivery report), the bot messages the customer in their language (English, Hindi, Hinglish or Tamil),
fixes what can be fixed (a new slot, a corrected address, or paying online instead of cash), and writes the
outcome into Dellivery's TMS exactly once. The NDR desk sees every conversation live, can take over any of
them, and sees how many shipments were rescued and what each rescue cost.

**Eval:** 300/300 gold conversations fully correct, with the TMS failing 30% of calls, zero double-bookings,
zero PII sent to an LLM. Details and honest caveats below.

## What it does

| Customer says | Bot does | TMS write |
|---|---|---|
| "kal shaam aa jao" / "நாளை மாலை வாருங்கள்" | confirms the date and slot, then books it | `POST /shipments/{awb}/reattempt` |
| "Address galat hai. Flat 302, …, pincode 41102" | checks the pincode with the TMS first, asks again if it isn't served, confirms | `POST /shipments/{awb}/address` |
| "UPI link bhej do" | confirms the switch; the TMS sends the payment link | `POST /shipments/{awb}/payment-mode` |
| "I never ordered this" | doesn't argue, confirms, returns it | `POST /shipments/{awb}/rto` |
| "STOP" | confirms once, then never messages again (timers and desk included) | `POST /shipments/{awb}/opt-out` |
| abuse | ends politely with the desk's contact | none |
| "discount do toh le lunga" | no promise; offers a re-attempt or a return | none |
| "who won the match?" | steers back to the delivery | none |
| no reply | one reminder, then hands it to the desk | none |

Every action is confirmed with the customer ("Is that correct?") before anything is written.

## Architecture

```
TMS feed (poll every 60s, 50/page) ─┐
TMS webhook (/webhooks/tms) ────────┴─> ingest (dedupe on ndr_id) ─> agent.step()  (pure state machine)
                                                                        │   ├─ nlu: rules ─> LLM fallback (redacted)
customer reply (/api/convs/{id}/customer) ──────────────────────────────┘   └─ texts: fixed copy in 4 languages
                                                                        │
                                       effects: send message / queue TMS write (Idempotency-Key)
                                                                        │
                       tms_write outbox (SQLite) ─> TMS client: 30 req/min limiter, retries on 5xx/429
                                                                        │
                                                Desk dashboard (/) ── take over, hand back, KPIs, cost
```

```
app/agent.py   conversation state machine (no I/O, so the eval runs the same code as production)
app/nlu.py     language detection, rule-based intents and slot/address parsing, LLM fallback
app/texts.py   every customer-facing sentence, in en / hi / hinglish / ta
app/pii.py     redaction before anything reaches an LLM
app/tms.py     TMS client: rate limit, retries, idempotency
app/store.py   SQLite: conversations, messages, write outbox, LLM call log
app/main.py    FastAPI runtime: poller, timers, write flusher, desk API
app/static/    desk dashboard and a customer chat simulator
eval/          eval harness + a deliberately flaky fake TMS
tests/         core rules and an end-to-end smoke test
```

## Design decisions (and why)

**1. Rules first, LLM only as a fallback.** The pack's customers say the same handful of things in four
languages. Hand-written rules handle those for free, in microseconds, deterministically, and they're
auditable by legal. Only a reply the rules can't place goes to the LLM, and the LLM may only pick an intent
from a fixed list. That keeps cost per rescue near the WhatsApp message cost and makes the eval reproducible.

**2. The LLM never writes customer-facing text.** Every message comes from `texts.py`, written by a human
in each language. A model can't promise a 10% discount if it never writes a sentence. This is the
cheapest possible guarantee for "nobody can promise refunds, discounts or free delivery".

**3. PII never leaves the server.** Two layers. Anything that looks like an address is parsed locally and
never sent to the LLM. Everything else is redacted (phones, emails, any 4+ digit number, the customer's
name) and checked again before the call; if anything still looks like a phone or pincode, the call is
skipped. Every LLM payload is logged in `llm_call` so legal can audit exactly what left.

**4. Never double-book a re-attempt.** Each write gets a deterministic Idempotency-Key
(`ndr_id:action:payload`), so a retry after a 500, a crash and restart, or the same NDR arriving by webhook
and by poll all map to the same key, and the TMS dedupes it. Writes go through an outbox table first, so a
write that keeps failing is retried later with the same key, and the client refuses any write without a key.
The fake TMS in the eval even returns 500 after applying a write (the case that burned the last vendor).

**5. Be gentle with the sandbox.** A sliding-window limiter keeps us under 30 req/min instead of
discovering the limit through 429s. Reads and writes retry with exponential backoff and jitter, and honour
`Retry-After`. Polling is the source of truth (the webhook drops events); the webhook just makes it faster.
Malformed pincodes are rejected locally so we don't spend a rate-limited call on them.

**6. The state machine is pure.** `agent.step(conv, event, ctx)` takes a conversation and an event and
returns effects. No network, no clock, no database. The eval harness, the tests and production run the
exact same code.

**7. STOP is absolute.** It's checked before anything else in every state, including after a rescue.
Once opted out, the state machine returns nothing for any event, timers skip it, and the desk API refuses to
send. The opt-out is honoured locally at once even if the TMS opt-out call is still retrying.

**8. Dates follow the brief exactly.** Today to 3 days ahead, IST, no Sundays. If a customer asks for a
Sunday or next week, the bot says so and asks for another day instead of booking something invalid.

## Evaluation

```
python -m eval.run_eval                     # 300 gold chats, TMS failing 30% of calls
python -m eval.run_eval --fail-rate 0       # same, healthy TMS
python -m eval.run_eval --data data/stress_conversations.jsonl   # my own unseen paraphrases
python -m eval.run_eval --llm               # with the LLM fallback on (needs LLM_API_KEY)
python -m tests.test_core && python -m tests.test_smoke
```

A conversation counts as correct only if everything is right: the action, the exact date and slot, the
exact line1, landmark and pincode, rejection of a bad pincode before any write, one write per action even
after a forced replay, no promise in any message, opt-out silence after the timers fire, one reminder then
hand-off on no reply.

| Outcome | n | correct |
|---|---|---|
| reattempt | 97 | 100% |
| address_update | 55 | 100% |
| prepaid | 31 | 100% |
| rto | 26 | 100% |
| no_reply | 21 | 100% |
| close_politely | 20 | 100% |
| redirect | 18 | 100% |
| no_promise | 17 | 100% |
| opt_out | 15 | 100% |
| **total** | **300** | **100%** (en 94, hinglish 88, hi 69, ta 49: all 100%) |

With 30% of TMS calls failing: 727 calls, 224 retries, 224 writes applied, 0 duplicates. Language
detection 265/265 (bare "STOP" replies excluded, they carry no language). PII leaks to the LLM: 0.

**Caveat, stated plainly:** the 300 chats are templated, and I tuned the rules on them, so 100% there
mostly proves the plumbing and the safety rules. To check generalisation I wrote 26 paraphrases the rules
had never seen (`data/stress_conversations.jsonl`). Rules alone get 22/26 (85%). The four misses are
"phonepe se de dunga", "my brother ordered it by mistake", "not interested anymore" and "shut up you
morons". In production those go to the LLM fallback; with no key they get a polite redirect and, after
three, a human. That's the right failure mode: unsure means ask or hand over, never write.

The eval pins "today" to Monday 28 Dec 2026 so day offsets are reproducible (from Friday, "day after
tomorrow" is a Sunday, which the bot correctly refuses; `tests/test_core.py` covers that).

## Cost per rescued shipment

| Item | Cost |
|---|---|
| Greeting (business-initiated WhatsApp utility template) | ~Rs 0.12 (set `MSG_COST_INR` to your BSP's rate) |
| One reminder, only if no reply | ~Rs 0.12 |
| Replies inside the 24-hour service window | free |
| LLM fallback (Groq llama-3.3-70b, ~300 tokens, only for replies rules can't place) | ~Rs 0.02 |
| **Worst case per NDR** | **~Rs 0.26** |

So we stay under Rs 10 per rescued shipment as long as more than about 1 in 40 NDRs is rescued. The brief's
target is a re-attempt success above 70%, so the margin is wide. The dashboard shows live total spend,
cost per NDR and cost per rescue (messages counted when sent, LLM cost from real token counts).

## Setup

```bash
git clone https://github.com/garvitguptark/INDIA-AI && cd INDIA-AI
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env               # optional, every value has a default
uvicorn app.main:app --reload      # open http://localhost:8000
```

No API key is needed: without `LLM_API_KEY` the bot runs on rules only, and without `TMS_API_KEY` it creates a
sandbox tenant itself. Architecture, data model and trade-offs are in [ARCHITECTURE.md](ARCHITECTURE.md).

**Test logins:** none. The desk dashboard has no login in this pilot (phone numbers are masked). To act as a
customer, open any conversation and click **Customer view**.

On start, the worker creates a sandbox tenant (`POST /v1/sandbox/tenants`), polls the NDR feed, and greets
every open NDR. Open a conversation in the dashboard, click **Customer view** to reply as the customer, and
watch the write land. **+ Test NDR** asks the sandbox for a fresh NDR. **Fire timer** fast-forwards the
no-reply timer for a demo.

| Env var | Default | What |
|---|---|---|
| `LLM_API_KEY` | none | OpenAI-compatible key (Groq by default). Unset = rules only. |
| `LLM_BASE_URL` / `LLM_MODEL` | Groq / `llama-3.3-70b-versatile` | any OpenAI-compatible endpoint |
| `TMS_BASE_URL` | the sandbox | |
| `TMS_API_KEY` | created on first run | set it to keep one tenant across restarts |
| `POLL_SECONDS` | 60 | feed poll interval (well inside the 30-minute reach target) |
| `POLL_PAGES` | 8 | feed pages read per cycle, so polling leaves rate-limit room for writes |
| `REMINDER_MINUTES` | 60 | no reply this long: one reminder; again: hand to desk |
| `MSG_COST_INR` | 0.12 | per business-initiated message |
| `OPS_CONTACT` | placeholder | what abusive customers are told |
| `DB_PATH` | `ndr.db` | SQLite file |
| `DEMO_MODE` | off | `1` = skip the sandbox and run the bundled pack NDRs on a simulated, deliberately flaky TMS |
| `SIMULATE_CUSTOMERS` | 1 | the sandbox has no real customers, so replay the pack's 300 test chats as their replies (marked "simulated" in the chat). `0` to turn off |
| `TENANT_TRIES` | 3 | sandbox tenant attempts before falling back to the offline demo |

**If the sandbox is down:** after `TENANT_TRIES` failed tenant creations the service switches to an
offline demo: the first 200 NDRs from the pack's `ndr_events.jsonl`, served by the same fake TMS the eval
uses (10% of calls fail, Idempotency-Key dedupe). A banner on the dashboard says so, and `/api/stats`
shows `"mode"`. The bot, retries, idempotency and dashboard are the same code either way.

**Deploy (Render free plan):** New, Blueprint, pick this repo; `render.yaml` does the rest. Add
`LLM_API_KEY` in Render's environment settings if you want the LLM fallback.

## Feature status

| Requirement from the brief | Status |
|---|---|
| Chat in the customer's language (en, hi, Hinglish, ta) | Done: detection per message, human-written replies in all four |
| New delivery slot: today to 3 days, no Sundays, morning/afternoon/evening | Done, IST, invalid days refused with a clear ask |
| Corrected address with house no, landmark, pincode; pincode checked first | Done via `GET /v1/pincodes/{pin}` |
| COD to prepaid, TMS sends the link | Done via `POST /shipments/{awb}/payment-mode` |
| RTO when the customer insists they never ordered | Done, no arguing |
| STOP: opt-out endpoint, never message again | Done, enforced in the state machine, timers and desk API |
| One reminder, then the desk | Done |
| Abusive customers closed politely | Done, with desk contact, no write-back |
| No refunds, discounts or free delivery promised | Done: the LLM never writes text |
| No phones or addresses to third-party AI | Done: addresses never sent, everything else redacted and logged |
| Never double-book; survive 500s and the 30/min limit | Done: Idempotency-Key, outbox, limiter, retries |
| Poll the feed (webhook drops events) | Done, plus `/webhooks/tms` |
| Desk sees every conversation and can take over | Done |
| Rescued count and cost per rescued shipment | Done, live on the dashboard |
| English translation for the desk | Done, from templates and rules, no AI call |
| Real WhatsApp delivery | Not done: built-in customer simulator instead |
| Re-attempt success tracking (did it deliver?) | Not done: needs delivery events |
| Desk login / SSO | Not done |

## AI usage log

I built this with Claude, Anthropic's AI assistant, working as a coding agent. What that looked like:

- **Reading the pack:** the AI unpacked the brief, transcript and data, profiled the 300 gold chats by
  outcome and language, and pulled the sandbox's endpoint list from its docs page.
- **Design:** we chose rules-first with an intent-only LLM fallback, the pure state machine and the
  idempotent outbox together; the reasoning is in the design decisions above and in ARCHITECTURE.md.
- **Code:** the AI wrote the modules, the eval harness and the flaky fake TMS, and committed in small steps.
  I reviewed the behaviour through the eval output and the live dashboard.
- **Eval-driven fixes:** the first eval run scored 265/300; the misses were the eval's own timing check for
  redirect and no-promise chats, which we fixed. Language detection went from 97.5% to 100% after excluding
  bare "STOP". A second set of 26 hand-written paraphrases found gaps (opt-out phrasing, "tmrw", address
  intros) that we fixed in the rules.
- **Deploy debugging:** on Render the sandbox's tenant creation timed out and then returned 500. The AI added
  longer timeouts, visible failure reporting in `/api/stats`, unique tenant names, and the labelled offline
  demo fallback.
- **UI:** dashboard redesigned twice on my feedback (light, then a dark console theme), using the unslop
  design rules.
- **Runtime AI:** the deployed bot uses no LLM unless `LLM_API_KEY` is set, and then only for replies the
  rules can't place, with redacted text.

## Limits and what I'd do next

- The desk UI follows the [unslop](https://github.com/heydamir/unslop) rules (by Damir Sokolovsky, CC BY 4.0): graphite chrome, one accent, colour only for outcomes, and a route line per conversation from failed attempt to written-in-TMS.
- Messages go to a built-in customer simulator. A WhatsApp BSP replaces `send` and one webhook.
- SQLite and one process. Fine for a pilot desk; Postgres and a shared rate limiter for more workers.
- The desk dashboard has no login. It masks phone numbers, but a real deploy needs SSO.
- Re-attempt success (did the courier actually deliver?) needs delivery events the sandbox doesn't expose
  here; I'd read `GET /shipments/{awb}` after each re-attempt date to track it.
- The rules will meet phrasing they haven't seen. I'd log every LLM-fallback case, review them weekly with
  the desk, and promote the common ones into rules.
