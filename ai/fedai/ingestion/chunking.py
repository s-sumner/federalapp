"""Structured recursive chunking.

Why this and not fixed-size windows: at 50k documents, chunk quality dominates retrieval quality and cost.
  1. STRUCTURE first   - parse markdown-style headings into a section tree; a chunk never crosses a section boundary
                         and carries its breadcrumb ("Policy > Thresholds") as metadata for citations and filtering.
  2. RECURSE second    - a section longer than `max_chars` is split on progressively finer separators
                         (paragraph -> line -> sentence -> clause -> word), merging greedily back up to the budget so
                         we never emit a fragment mid-sentence unless a single sentence is oversized.
  3. OVERLAP last      - only between pieces of the *same* section (carry the previous sentence) so context isn't lost
                         at a split, without duplicating text across unrelated sections.
~900 chars (~200 tokens) keeps reranking cheap and citations precise; contextual headers (see contextualize.py)
repair the "lost context" problem small chunks create.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

SEPARATORS = ["\n\n", "\n", ". ", "; ", ", ", " "]
_HEADING = re.compile(r"^(#{1,6})\s+(.*\S)\s*$")


@dataclass
class Chunk:
    ord: int
    section_path: str
    text: str


def parse_sections(body: str) -> list[tuple[str, str]]:
    """-> [(section_path, text)] preserving order. Text before the first heading gets path ''."""
    stack: list[tuple[int, str]] = []
    sections: list[tuple[str, list[str]]] = [("", [])]
    for line in body.splitlines():
        m = _HEADING.match(line)
        if m:
            level, title = len(m.group(1)), m.group(2)
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, title))
            # the document title (level 1) is carried by metadata/context; keep it out of every breadcrumb
            path = " > ".join(t for lv, t in stack if lv > 1)
            sections.append((path, []))
        else:
            sections[-1][1].append(line)
    return [(p, "\n".join(ls).strip()) for p, ls in sections if "\n".join(ls).strip()]


def _merge(pieces: list[str], sep: str, max_chars: int) -> list[str]:
    out, cur = [], ""
    for p in pieces:
        cand = p if not cur else cur + sep + p
        if len(cand) <= max_chars or not cur:
            cur = cand
        else:
            out.append(cur)
            cur = p
    if cur:
        out.append(cur)
    return out


def recursive_split(text: str, max_chars: int, seps: list[str] | None = None) -> list[str]:
    seps = SEPARATORS if seps is None else seps
    if len(text) <= max_chars:
        return [text]
    for i, sep in enumerate(seps):
        if sep in text:
            parts = [p for p in text.split(sep) if p.strip()]
            if sep in (". ", "; ", ", "):           # keep the delimiter attached to the left piece
                parts = [p + sep.strip() if j < len(parts) - 1 else p for j, p in enumerate(parts)]
            pieces: list[str] = []
            for p in parts:
                pieces.extend(recursive_split(p, max_chars, seps[i + 1:]) if len(p) > max_chars else [p])
            return _merge(pieces, sep if sep not in (". ", "; ", ", ") else " ", max_chars)
    return [text[j:j + max_chars] for j in range(0, len(text), max_chars)]  # last resort: hard cut


def _tail_sentence(s: str, limit: int) -> str:
    sents = re.split(r"(?<=[.!?])\s+", s.strip())
    tail = sents[-1] if sents else ""
    return tail if 0 < len(tail) <= limit else ""


def chunk_document(body: str, max_chars: int = 900, min_chars: int = 220, overlap_chars: int = 120) -> list[Chunk]:
    chunks: list[Chunk] = []
    for path, text in parse_sections(body):
        pieces = recursive_split(text, max_chars)
        # fold a tiny trailing remainder into the previous piece (only within a section)
        if len(pieces) > 1 and len(pieces[-1]) < min_chars and len(pieces[-2]) + len(pieces[-1]) + 1 <= max_chars * 1.25:
            pieces[-2] = pieces[-2] + " " + pieces[-1]
            pieces.pop()
        prev = ""
        for p in pieces:
            t = p
            if prev and overlap_chars:
                ov = _tail_sentence(prev, overlap_chars)
                if ov and not p.startswith(ov):
                    t = ov + " " + p
            chunks.append(Chunk(len(chunks), path, t.strip()))
            prev = p
    return chunks
