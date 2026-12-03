"""Citation enforcement. The model is *asked* to cite; the server *guarantees* it.

Backend-neutral contract: answers carry [[S#]] markers (native Anthropic citations are converted to markers by the backend).
For every sentence that states a fact we require >=1 marker, every marker must name a label issued this request
(i.e. evidence that passed authorisation + hygiene), the source must still be authorised for the user, and the sentence must be
lexically supported by the cited text. Violations trigger one corrective retry; anything still failing is *removed*, so what
reaches the user is always cited and supported. If nothing survives we abstain.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from ..indexes.embeddings import tokenize
from ..security.acl import can_read_doc
from ..security.identity import Principal

MARK = re.compile(r"\[\[(S\d+)\]\]")
_SPLIT = re.compile(r"(?:(?<=[.!?])|(?<=\]\]))\s+")
NON_CLAIM = re.compile(r"(?i)^(i (couldn.t|could not|can.t|cannot|don.t|do not|wasn.t|was unable|did not|didn.t)|sorry|unfortunately|"
                       r"there (is|are) no|no (matching|relevant)|one of the records|please |let me know|if you|note:)")
ABSTAIN = "I couldn't find a supported answer to that in the documents available to you."


@dataclass
class CitationReport:
    ok: bool = True
    issues: list = field(default_factory=list)
    claims: int = 0
    cited_claims: int = 0
    labels_used: list = field(default_factory=list)
    support_min: float = 1.0


def split_sentences(text: str) -> list[str]:
    text = re.sub(r"\s+(\[\[S\d+\]\])", r"\1", text.strip())
    return [s for s in _SPLIT.split(text) if s.strip()]


def is_claim(clean: str) -> bool:
    return len(clean.split()) >= 5 and not NON_CLAIM.match(clean.strip()) and not clean.strip().endswith("?")


def _support(clean: str, texts: list[str]) -> float:
    toks = {t for t in tokenize(clean) if len(t) > 2}
    if not toks:
        return 1.0
    src = set()
    for t in texts:
        src |= set(tokenize(t))
    return len(toks & src) / len(toks)


def analyze(text: str, registry, p: Principal, min_support: float = 0.45) -> tuple[CitationReport, list[tuple[str, list[str], bool]]]:
    """-> (report, [(clean_sentence, valid_labels, keep)])"""
    rep, out = CitationReport(), []
    for s in split_sentences(text):
        labels = MARK.findall(s)
        clean = MARK.sub("", s).strip()
        if not is_claim(clean):
            out.append((clean, [l for l in labels if l in registry.by_label], True))
            continue
        rep.claims += 1
        valid = [l for l in dict.fromkeys(labels) if l in registry.by_label and _authorised(registry.by_label[l], p)]
        if not labels:
            rep.issues.append(f"uncited claim: {clean[:80]}"); out.append((clean, [], False)); continue
        if not valid:
            rep.issues.append(f"citation to unknown/unauthorised source in: {clean[:80]}"); out.append((clean, [], False)); continue
        sup = _support(clean, [registry.by_label[l].text + " " + registry.by_label[l].context for l in valid])
        rep.support_min = min(rep.support_min, sup)
        if sup < min_support:
            rep.issues.append(f"sentence not supported by cited text ({sup:.2f}): {clean[:80]}"); out.append((clean, valid, False)); continue
        rep.cited_claims += 1
        out.append((clean, valid, True))
    rep.ok = not rep.issues
    return rep, out


def _authorised(src, p: Principal) -> bool:
    if src.kind == "chunk":
        return can_read_doc(p, src.agency, src.sens, src.gmask)
    return True   # case/receipt evidence came from a tool that already authorised it for this request


def render(sentences: list[tuple[str, list[str], bool]], registry, enforce: bool) -> tuple[str, list[dict]]:
    order: dict[str, int] = {}
    parts = []
    for clean, labels, keep in sentences:
        if enforce and not keep:
            continue
        marks = ""
        for l in labels:
            if l not in order:
                order[l] = len(order) + 1
            marks += f"[{order[l]}]"
        parts.append(f"{clean}{(' ' + marks) if marks else ''}")
    text = " ".join(parts).strip()
    cites = []
    for l, n in order.items():
        s = registry.by_label[l]
        cites.append({"n": n, "label": l, "kind": s.kind, "title": s.title, "doc_id": s.doc_id, "chunk_id": s.chunk_id,
                      "section": s.section_path, "agency": s.agency, "doc_date": s.doc_date, "status": s.status,
                      "ref_id": s.ref_id, "quote": s.text[:240]})
    return text, cites
