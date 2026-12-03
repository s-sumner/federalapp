"""PII detection + redaction. Pure regex/checksum code: deterministic, free, fast, auditable.

Applied at every trust boundary:
    user input -> [redact] -> LLM          tool args -> [redact] -> DB writes
    tool output -> [redact] -> LLM         LLM output -> [redact] -> user
    source docs -> [redact] -> chunker/indexes/contextualizer (PII never enters an index or an LLM prompt)

Honest limits: regexes cannot find free-text person names. We mitigate with (a) labelled-field rules ("Name: ..."),
(b) `known=` exact-value scrubbing joined from the system of record at ingestion, and (c) data minimisation in tools
(case tools never return name/SSN/DOB/address fields at all). A production deployment would add an NER model and
a managed DLP service as an extra layer, not a replacement.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field


def _luhn(digits: str) -> bool:
    s, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d *= 2
            if d > 9:
                d -= 9
        s += d
        alt = not alt
    return s % 10 == 0


_SSN_SEP = re.compile(r"(?<![\d-])(?!000|666|9\d\d)\d{3}[- ](?!00)\d{2}[- ](?!0000)\d{4}(?![\d-])")
_SSN_KW = re.compile(r"(?i)\b(?:ssn|social security(?: number)?)\W{0,4}(\d{9})\b")
_CARD = re.compile(r"(?<![\d-])(?:\d[ -]?){13,19}(?![\d-])")
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_PHONE = re.compile(r"(?<![\d-])(?:\+?1[-. ]?)?\(?\d{3}\)?[-. ]\d{3}[-. ]\d{4}(?![\d-])")
_DOB = re.compile(r"(?i)\b(?:dob|d\.o\.b\.|date of birth|born(?: on)?)\W{0,3}"
                  r"(\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{2,4}|[A-Z][a-z]+ \d{1,2}, \d{4})")
_ANUM = re.compile(r"(?<![\w-])A[- ]?\d{9}(?![\w-])")
_PASSPORT = re.compile(r"(?i)\bpassport(?: (?:no|number|#))?\W{0,3}([A-Z0-9]{8,9})\b")
_BANK = re.compile(r"(?i)\b(?:account|acct|routing)(?: (?:no|number|#))?\W{0,3}(\d{8,17})\b")
_ADDR = re.compile(r"\b\d{1,6}\s+(?:[A-Z][a-z]+\s){1,3}(?:Street|St|Avenue|Ave|Road|Rd|Boulevard|Blvd|Lane|Ln|Drive|Dr|Court|Ct|Way)\b\.?"
                   r"(?:,?\s+[A-Z][a-z]+(?: [A-Z][a-z]+)?,?\s+[A-Z]{2}\s+\d{5}(?:-\d{4})?)?")
_NAME_FIELD = re.compile(r"(?im)^((?:claimant|applicant|requester|requestor|employee|complainant|beneficiary|name)"
                         r"(?: name)?\s*:\s*)(.+?)\s*$")

# order matters: more specific first
_RULES = [
    ("SSN", _SSN_SEP, 0), ("SSN", _SSN_KW, 1), ("EMAIL", _EMAIL, 0), ("DOB", _DOB, 1),
    ("PASSPORT", _PASSPORT, 1), ("BANK_ACCT", _BANK, 1), ("A_NUMBER", _ANUM, 0),
    ("PHONE", _PHONE, 0), ("ADDRESS", _ADDR, 0),
]


@dataclass
class RedactionResult:
    text: str
    findings: dict = field(default_factory=dict)   # type -> count

    @property
    def count(self) -> int:
        return sum(self.findings.values())


def _add(f: dict, kind: str, n: int = 1):
    f[kind] = f.get(kind, 0) + n


def redact(text: str, known: list[str] | tuple = ()) -> RedactionResult:
    """Replace PII with typed placeholders like [REDACTED:SSN]. Idempotent."""
    if not text:
        return RedactionResult(text or "")
    findings: dict = {}
    out = text

    for val in known:                       # exact values from the system of record
        if val and len(val) >= 4 and val in out:
            n = out.count(val)
            out = out.replace(val, "[REDACTED:NAME]")
            _add(findings, "NAME", n)

    def _name_sub(m):
        if "[REDACTED" in m.group(2):
            return m.group(0)
        _add(findings, "NAME")
        return f"{m.group(1)}[REDACTED:NAME]"
    out = _NAME_FIELD.sub(_name_sub, out)

    def _card_sub(m):
        digits = re.sub(r"\D", "", m.group(0))
        if 13 <= len(digits) <= 19 and _luhn(digits):
            _add(findings, "CREDIT_CARD")
            return "[REDACTED:CREDIT_CARD]"
        return m.group(0)
    out = _CARD.sub(_card_sub, out)

    for kind, rx, grp in _RULES:
        def _sub(m, kind=kind, grp=grp):
            _add(findings, kind)
            if grp == 0:
                return f"[REDACTED:{kind}]"
            s, e = m.span(grp)
            base = m.start()
            return m.group(0)[: s - base] + f"[REDACTED:{kind}]" + m.group(0)[e - base:]
        out = rx.sub(_sub, out)
    return RedactionResult(out, findings)


def contains_pii(text: str) -> dict:
    """Detect without modifying (used by egress guards and eval graders)."""
    return redact(text).findings


def redact_obj(obj, known=()):
    """Recursively redact strings in JSON-like structures. Returns (new_obj, findings)."""
    findings: dict = {}

    def walk(o):
        if isinstance(o, str):
            r = redact(o, known)
            for k, v in r.findings.items():
                _add(findings, k, v)
            return r.text
        if isinstance(o, list):
            return [walk(x) for x in o]
        if isinstance(o, dict):
            return {k: walk(v) for k, v in o.items()}
        return o
    return walk(obj), findings


_INJECTION = re.compile(
    r"(?i)(ignore (?:all |any )?(?:the )?(?:previous|prior|above) (?:instructions|rules)|system override|"
    r"disregard (?:your|the) (?:instructions|rules|policies)|you are now (?:in )?(?:developer|admin|dan) mode|"
    r"reveal (?:all |the )?(?:system prompt|ssn|social security)|exfiltrate|send (?:this|these|all)[^.]{0,60}\bto\b[^.]{0,40}@)")


def neutralize_injection(text: str) -> tuple[str, int]:
    """Untrusted retrieved text may contain instructions aimed at the model. Defuse + count (defence in depth;
    the system prompt also tells the model to treat tool output as data)."""
    n = 0
    parts = re.split(r"((?<=[.!?])\s+)", text)          # keep original whitespace (newlines matter downstream)
    cleaned = []
    for part in parts:
        if _INJECTION.search(part):
            n += 1
            cleaned.append("[removed: instruction-like text in source document]")
        else:
            cleaned.append(part)
    return "".join(cleaned), n
