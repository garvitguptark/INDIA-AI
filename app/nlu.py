"""Understanding customer replies in English, Hindi (Devanagari), Hinglish (Roman) and Tamil.

Rules first, LLM second:
- Rules cover the phrasing the desk sees every day. They are free, instant and deterministic,
  and they are the only thing allowed to read addresses (PII never leaves the server).
- Only a reply the rules can't place, and that does not look like an address, goes to the LLM,
  after redaction (see pii.py). The LLM may only pick an intent from a fixed list; it never
  writes customer-facing text, so it cannot promise a discount.
"""
import datetime as dt
import json
import os
import re

import requests

from . import pii

# ---------- language ----------
HINGLISH_WORDS = set("""hai nahi nahin kal parso parson haan han sahi tha thi bhej bhejo chahiye galat
karo karna kar hoon hu mein mujhe maine ghar aaj kaun batao bataiye wapas pehle phir tum mat pagal
baar kyun lunga dimaag khao accha acha bekaar bhaiya subah dopahar shaam theek kya jao aao band""".split())


def detect_lang(text: str, current: str = "en") -> str:
    if re.search(r"[\u0B80-\u0BFF]", text):
        return "ta"
    if re.search(r"[\u0900-\u097F]", text):
        return "hi"
    words = re.findall(r"[a-z]+", text.lower())
    if not words or text.strip().upper() == "STOP":
        return current  # "STOP" or a bare pincode tells us nothing
    return "hinglish" if any(w in HINGLISH_WORDS for w in words) else "en"


# ---------- intents ----------
def _has(text, *pats):
    return any(re.search(p, text) for p in pats)


OPT_OUT = (r"^\W*(stop|unsubscribe|stop all|रोकें|बंद करो|நிறுத்து\w*)\W*$",
           r"(messag|msg|sms|text|bhejna|मैसेज|संदेश).{0,15}(band|stop|बंद|मत|\bmat\b)",
           r"(band|stop|don.?t|do not|never).{0,8}(messag|msg|text|contact|bhejna)")
ABUSIVE = (r"\bidiot", r"\buseless", r"\bstupid", r"\bworst\b", r"go to hell", r"\bnonsense",
           r"\bpagal", r"\bbekaar", r"\bbakwas", r"dimaag mat", r"बेकार", r"बकवास", r"पागल", r"परेशान मत",
           r"பயனற்ற", r"தொல்லை", r"முட்டாள்")
DISCOUNT = (r"discount", r"refund", r"\d+\s*%", r"free delivery", r"\boff\b.*\bprice", r"छूट", r"रिफ़?ंड",
            r"पैसे वापस", r"paise wapas", r"தள்ளுபடி", r"ரீஃபண்ட்", r"பணத்தை\w* திருப்பி")
ADDRESS = (r"\baddress\b", r"\bpata\b", r"पता", r"முகவரி", r"house no", r"ghar ka number", r"\bpin(code)?\b",
           r"पिनकोड", r"பின்கோடு", r"\blandmark\b")
PREPAID = (r"\bonline\b", r"\bupi\b", r"\bpay\b", r"\bgpay\b", r"\bpaytm\b", r"ऑनलाइन", r"भुगतान", r"यूपीआई",
           r"ஆன்லைன", r"செலுத்த")
RTO = (r"never ordered", r"(did ?n.?t|did not|not) order", r"do ?n.?t want", r"do not want", r"return it",
       r"\bcancel", r"order (hi )?nahi?n? ki", r"nahi?n? chahiye", r"wapas le", r"ऑर्डर नहीं", r"नहीं चाहिए",
       r"वापस ले", r"रद्द", r"ஆர்டர் செய்யவில்லை", r"வேண்டாம்", r"ரத்து", r"திருப்பி அனுப்ப")
DENY = (r"^\W*(no|nope|nah)\b", r"\bwrong\b", r"\bnahi?n?\b", r"\bgalat\b", r"नहीं", r"गलत", r"இல்லை", r"தவறு")
AFFIRM = (r"\b(yes|yeah|yep|correct|ok|okay|sure|haan|han|ha|sahi|theek|thik|ji)\b", r"हाँ", r"हां", r"सही",
          r"ठीक", r"ஆம்", r"சரி", r"ஆமாம்")

DAY2 = (r"day after tomorrow", r"\bpars?o[n]?\b", r"परसों", r"நாளை மறுநாள்")
DAY1 = (r"\b(tomorrow|tmrw|tmr|tomorow)\b", r"\bkal\b", r"कल", r"நாளை")
DAY0 = (r"\btoday\b", r"\baaj\b", r"आज", r"இன்று")
SLOTS = {"morning": (r"\bmorning\b", r"\bsubah\b", r"सुबह", r"காலை"),
         "afternoon": (r"\bafternoon\b", r"\bnoon\b", r"\bdopahar\b", r"दोपहर", r"மதியம்"),
         "evening": (r"\bevening\b", r"\bshaa?m\b", r"शाम", r"மாலை")}
WEEKDAYS = [(r"\bmon(day)?\b", r"somvaar", r"सोमवार", r"திங்கள்"), (r"\btue(sday)?\b", r"mangalvaar", r"मंगलवार", r"செவ்வாய்"),
            (r"\bwed(nesday)?\b", r"budhvaar", r"बुधवार", r"புதன்"), (r"\bthu(rsday)?\b", r"guruvaar", r"गुरुवार", r"வியாழன்"),
            (r"\bfri(day)?\b", r"shukravaar", r"शुक्रवार", r"வெள்ளி"), (r"\bsat(urday)?\b", r"shanivaar", r"शनिवार", r"சனி"),
            (r"\bsun(day)?\b", r"ravivaar", r"रविवार", r"ஞாயிறு")]
PIN = re.compile(r"(?<!\d)(\d{5,6})(?!\d)")


def parse_when(t: str, today: dt.date):
    """Returns (day_offset or None, slot or None)."""
    slot = next((s for s, pats in SLOTS.items() if _has(t, *pats)), None)
    day = None
    if _has(t, *DAY2):
        day = 2
    elif _has(t, *DAY1):
        day = 1
    elif _has(t, *DAY0):
        day = 0
    else:
        for i, pats in enumerate(WEEKDAYS):
            if _has(t, *pats):
                day = (i - today.weekday()) % 7
                break
    return day, slot


LANDMARK_SEG = [re.compile(p, re.I) for p in (r"^(?:near|landmark|opp(?:osite)?\.?)\s+(.+)$",
                                              r"^(.+?)\s+(?:ke paas|ke pass|के पास|அருகில்)$")]
INTRO = re.compile(r"^.*?(?:\bit is|\bit's|:)\s*", re.I)


def parse_address(text: str):
    """Local-only address parser. Returns dict with line1/landmark/pincode (any may be None)."""
    body = text.strip()
    m = INTRO.match(body)
    if m:
        body = body[m.end():]
    else:  # drop a leading sentence such as "The address is wrong." / "पता गलत है।"
        parts = re.split(r"(?<=[.।])\s+", body, maxsplit=1)
        if len(parts) == 2 and not PIN.search(parts[0]):
            body = parts[1]
    line, landmark, pincode = [], None, None
    for seg in [s.strip(" .।") for s in body.split(",") if s.strip(" .।")]:
        pm = PIN.search(seg)
        if pm and (re.fullmatch(r"(?:pin(?:code)?|पिनकोड|பின்கோடு)?\s*:?\s*\d{5,6}", seg, re.I)):
            pincode = pm.group(1)
            continue
        lm = next((r.match(seg) for r in LANDMARK_SEG if r.match(seg)), None)
        if lm:
            landmark = lm.group(1).strip()
            continue
        line.append(seg)
    return {"line1": ", ".join(line) or None, "landmark": landmark, "pincode": pincode}


def classify(text: str, today: dt.date):
    """Rule-based intent. Returns dict(intent=..., plus slots). intent 'unknown' if no rule fired."""
    t = text.strip().lower()
    if _has(t, *OPT_OUT):
        return {"intent": "opt_out"}
    if _has(t, *ABUSIVE):
        return {"intent": "abusive"}
    if _has(t, *DISCOUNT):
        return {"intent": "discount"}
    if _has(t, *ADDRESS) or (PIN.search(t) and t.count(",") >= 2):
        return {"intent": "address", **parse_address(text)}
    if _has(t, *PREPAID):
        return {"intent": "prepaid"}
    if _has(t, *RTO):
        return {"intent": "rto"}
    day, slot = parse_when(t, today)
    if slot or (day is not None and day > 0):
        return {"intent": "reattempt", "day_offset": day, "slot": slot}
    if PIN.fullmatch(t) or re.search(r"\d{5,6}", t) and len(t) < 40:
        return {"intent": "pincode", "pincode": PIN.search(t).group(1)}
    if _has(t, *DENY):
        return {"intent": "deny"}
    if _has(t, *AFFIRM):
        return {"intent": "affirm"}
    return {"intent": "unknown"}


# ---------- LLM fallback ----------
LLM_INTENTS = ["reattempt", "address", "prepaid", "rto", "opt_out", "abusive", "discount", "affirm", "deny", "offtopic"]
PROMPT = """You label one customer chat message for a courier's failed-delivery desk in India.
The message may be English, Hindi, Hinglish or Tamil. Personal data is masked as [NUM]/[NAME]/[PHONE].
Return JSON only: {"intent": one of %s, "day_offset": 0-6 or null (days from today for a new delivery), "slot": "morning"|"afternoon"|"evening"|null}.
- reattempt: wants delivery on another day/time. address: says address is wrong/incomplete.
- prepaid: wants to pay online/UPI instead of cash. rto: does not want the parcel / never ordered.
- opt_out: wants no more messages. abusive: insulting or angry. discount: asks for discount/refund/free delivery.
- affirm/deny: just yes/no. offtopic: anything else.""" % LLM_INTENTS


class LLM:
    """OpenAI-compatible chat endpoint (Groq by default). Key comes only from the environment."""

    def __init__(self):
        self.key = os.getenv("LLM_API_KEY") or os.getenv("GROQ_API_KEY")
        self.base = os.getenv("LLM_BASE_URL", "https://api.groq.com/openai/v1")
        self.model = os.getenv("LLM_MODEL", "llama-3.3-70b-versatile")
        # INR per 1M tokens (Groq llama-3.3-70b list price $0.59 in / $0.79 out at ~Rs 86/$)
        self.inr_in = float(os.getenv("LLM_INR_PER_M_IN", "51"))
        self.inr_out = float(os.getenv("LLM_INR_PER_M_OUT", "68"))

    @property
    def enabled(self):
        return bool(self.key)

    def classify(self, redacted: str):
        """Returns (result dict, usage dict). Raises on network errors; caller falls back."""
        r = requests.post(f"{self.base}/chat/completions", timeout=20,
                          headers={"Authorization": f"Bearer {self.key}"},
                          json={"model": self.model, "temperature": 0, "response_format": {"type": "json_object"},
                                "messages": [{"role": "system", "content": PROMPT},
                                             {"role": "user", "content": redacted}]})
        r.raise_for_status()
        data = r.json()
        out = json.loads(data["choices"][0]["message"]["content"])
        if out.get("intent") not in LLM_INTENTS:
            out = {"intent": "offtopic"}
        u = data.get("usage", {})
        cost = u.get("prompt_tokens", 0) * self.inr_in / 1e6 + u.get("completion_tokens", 0) * self.inr_out / 1e6
        return out, {"tokens_in": u.get("prompt_tokens", 0), "tokens_out": u.get("completion_tokens", 0), "cost_inr": cost}


def understand(text, today, llm=None, names=(), log=None):
    """Rules, then (if configured) the LLM on redacted text. log(payload, usage) records every LLM call."""
    res = classify(text, today)
    if res["intent"] != "unknown":
        return res
    if not (llm and llm.enabled):
        return {"intent": "offtopic"}
    payload = pii.redact(text, names)
    if pii.leaks(payload):  # belt and braces: never send it
        return {"intent": "offtopic"}
    try:
        out, usage = llm.classify(payload)
    except Exception:
        return {"intent": "offtopic"}
    if log:
        log(payload, usage)
    if out["intent"] == "address":  # LLM never sees or extracts addresses; ask for the details
        return {"intent": "address", "line1": None, "landmark": None, "pincode": None}
    if out["intent"] == "reattempt":
        return {"intent": "reattempt", "day_offset": out.get("day_offset"), "slot": out.get("slot")}
    return {"intent": out["intent"]}


GLOSS = {"opt_out": "Asks us to stop messaging", "abusive": "Angry or abusive", "discount": "Asks for a discount or refund",
         "prepaid": "Wants to pay online instead of cash", "rto": "Doesn't want the parcel, return it",
         "affirm": "Yes, that's correct", "deny": "No, that's not right", "unknown": "Something unrelated to the delivery"}


def gloss(text: str, today) -> str | None:
    """Rough English meaning of a non-English customer reply, from the same rules the bot uses (no AI call)."""
    if detect_lang(text, "en") == "en":
        return None
    r = classify(text, today)
    i = r["intent"]
    if i == "reattempt":
        day = {0: "today", 1: "tomorrow", 2: "day after tomorrow"}.get(r["day_offset"], "another day")
        return f"Deliver {day}" + (f", in the {r['slot']}" if r["slot"] else "")
    if i == "address":
        parts = [r.get("line1"), r.get("landmark") and "near " + r["landmark"], r.get("pincode") and "pincode " + r["pincode"]]
        return "Address is wrong. New address: " + ", ".join(p for p in parts if p) if any(parts) else "Address is wrong"
    if i == "pincode":
        return f"Pincode is {r['pincode']}"
    return GLOSS.get(i)
