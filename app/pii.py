"""PII guard: nothing that identifies a customer leaves our server for a third-party LLM.

Two layers:
1. Gating (in nlu.py): any message that looks like an address never goes to the LLM at all;
   addresses are parsed locally with rules.
2. Redaction (here): phone numbers, any run of 4+ digits (pincodes, house numbers, AWBs)
   and the customer's name are masked before a prompt is built.
"""
import re

PHONE = re.compile(r"(?:\+?91[\s-]?)?[6-9]\d{9}\b")
EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.]+\b")
LONG_NUM = re.compile(r"\d{4,}")


def redact(text: str, names=()) -> str:
    t = PHONE.sub("[PHONE]", text)
    t = EMAIL.sub("[EMAIL]", t)
    t = LONG_NUM.sub("[NUM]", t)
    for n in names:
        for part in (n or "").split():
            if len(part) > 2:
                t = re.sub(rf"\b{re.escape(part)}\b", "[NAME]", t, flags=re.I)
    return t


def leaks(text: str) -> bool:
    """True if text still holds something that looks like a phone number or pincode."""
    return bool(PHONE.search(text) or re.search(r"\b\d{5,6}\b", text))


if __name__ == "__main__":
    s = redact("Call me on +91 98765 43210 or 9876543210, Kavya Sharma, pin 560038", ["Kavya Sharma"])
    assert "9876543210" not in s and "560038" not in s and "Kavya" not in s, s
    assert not leaks(s), s
    print("ok", s)
