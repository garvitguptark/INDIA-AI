# Architecture

## Diagram

```mermaid
flowchart LR
    subgraph TMS["Dellivery TMS sandbox"]
        FEED["GET /v1/ndr<br/>50 per page"]
        PIN["GET /v1/pincodes/{pin}"]
        WRITES["POST /v1/shipments/{awb}/<br/>reattempt · address · payment-mode · rto · opt-out"]
    end

    FEED -->|poll every 60s, 8 pages per cycle| ING[ingest<br/>dedupe on ndr_id]
    HOOK["POST /webhooks/tms"] --> ING
    ING --> SM["agent.step()<br/>pure state machine"]
    CUST["customer reply<br/>(simulator or WhatsApp BSP)"] --> SM
    SM --> NLU["nlu: rules first"]
    NLU -. "only if rules can't place it,<br/>redacted, intent only" .-> LLM[(LLM, optional)]
    SM --> TXT["texts.py<br/>human-written, 4 languages"]
    SM -->|effects| OUT[("tms_write outbox<br/>SQLite")]
    OUT --> CLIENT["TMS client<br/>30/min limiter · retries · Idempotency-Key"]
    CLIENT --> WRITES
    SM -->|pincode check| PIN
    DB[("SQLite<br/>conv · msg · tms_write · llm_call")] --- DESK["Desk dashboard /<br/>take over · KPIs · cost"]
```

## Conversation states

```mermaid
stateDiagram-v2
    [*] --> WAITING: greet in customer's language
    WAITING --> CONFIRMING: day+slot / address / prepaid / RTO understood
    WAITING --> AWAIT_SLOT: day or slot missing, or Sunday / out of range
    WAITING --> AWAIT_PINCODE: pincode not served
    AWAIT_SLOT --> CONFIRMING
    AWAIT_PINCODE --> CONFIRMING
    CONFIRMING --> RESOLVED: "yes" -> write to TMS (Idempotency-Key)
    CONFIRMING --> WAITING: "no"
    WAITING --> OPS: no reply after one reminder, or 3 unclear replies
    WAITING --> CLOSED: abusive -> polite close, desk contact
    WAITING --> HUMAN: desk takes over
    HUMAN --> WAITING: desk hands back
    note right of WAITING: STOP from any state -> OPTED_OUT, never messaged again
```

## Data model (SQLite)

| Table | Key columns | Purpose |
|---|---|---|
| `conv` | `ndr_id` (PK), `awb`, `phone`, `state`, `outcome`, `human`, `attempted_at`, `first_contact_at`, `resolved_at`, `data` (JSON) | One row per NDR. `data` holds the state-machine state (language, pending action, counters). Phone is stored once and masked everywhere it is shown. |
| `msg` | `ndr_id`, `sender` (bot/customer/agent), `text`, `en`, `billable`, `sim`, `at` | Full conversation. `en` is the English line shown on the desk; `billable` marks business-initiated messages for cost; `sim` marks simulated customer replies. |
| `tms_write` | `idem_key` (PK), `ndr_id`, `action`, `awb`, `payload`, `status` (pending/done/failed), `attempts`, `last_error` | Outbox. The primary key is the Idempotency-Key, so a write can't be queued twice, and retries reuse the same key. |
| `llm_call` | `ndr_id`, `payload`, `tokens_in`, `tokens_out`, `cost_inr` | Audit log of exactly what was sent to the LLM (already redacted) and what it cost. |
| `kv` | `k`, `v` | The sandbox tenant key, so restarts reuse it. |

## Trade-offs

| Decision | Why | Cost / when I'd change it |
|---|---|---|
| Rules first, LLM only as fallback | Free, instant, deterministic, auditable, and the eval is reproducible | Rules miss new phrasing (85% on my unseen paraphrases). Log fallback cases and promote common ones to rules. |
| LLM picks an intent, never writes text | No model can promise a discount or refund | Replies are less flexible than generated ones. Worth it for a brand-sensitive pilot. |
| Addresses never go to the LLM | Legal: no addresses or phones in third-party AI logs | Unusual address formats need the customer to resend in the standard shape. |
| Deterministic Idempotency-Key + outbox | A retry, crash or duplicate webhook can't double-book a courier | Needs the TMS to honour the header (it says it does). |
| Polling as source of truth, webhook as speed-up | Karan said the webhook drops events | Up to 60s extra latency; well inside the 30-minute target. |
| 8 feed pages per cycle | Leaves room in the 30 req/min budget for writes and pincode checks | A full 2,000-NDR backfill takes ~5 minutes on first start. |
| SQLite, one process | Zero ops for a pilot desk | Postgres and a shared rate limiter for more than one worker. |
| Pure state machine | Eval, tests and production run the same code | None worth noting. |
| Offline demo fallback | The sandbox returned 500s on tenant creation; the demo shouldn't depend on it | Clearly labelled on the dashboard; not a substitute for the live sandbox. |
| No login on the desk | Time-boxed pilot | Phones are masked, but production needs SSO. |
