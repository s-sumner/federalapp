"""Backend-neutral LLM contract. Messages use the Anthropic content-block shape everywhere, so the real backend is a
pass-through and the other backends adapt *from* it.

content blocks: {"type":"text"} | {"type":"tool_use","id","name","input"} |
                {"type":"tool_result","tool_use_id","content":[text | search_result blocks],"is_error"?}
search_result: {"type":"search_result","source":<label>,"title":..,"content":[{"type":"text","text":..}],
                "citations":{"enabled":True}}
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_write_tokens: int = 0
    cache_read_tokens: int = 0

    def add(self, o: "Usage"):
        self.input_tokens += o.input_tokens; self.output_tokens += o.output_tokens
        self.cache_write_tokens += o.cache_write_tokens; self.cache_read_tokens += o.cache_read_tokens


@dataclass
class ToolCall:
    id: str
    name: str
    input: dict


@dataclass
class LLMRequest:
    tier: str                      # "answer" | "cheap" | "judge"  (mapped to a model id by the backend)
    purpose: str                   # "agent" | "rerank" | "contextualize" | "judge"
    system: str
    messages: list
    tools: list | None = None
    max_tokens: int = 800
    effort: str | None = None
    cache_prefix: str | None = None   # large reusable block (e.g. a whole document) -> cached prefix


@dataclass
class LLMResponse:
    text: str = ""                              # text with [[S#]] markers already inserted where citations apply
    tool_calls: list = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    model: str = ""
    stop_reason: str = "end_turn"
    latency_ms: float = 0.0
    assistant_content: list = field(default_factory=list)   # blocks to append to history (assistant turn)
    cost_usd_reported: float | None = None      # some backends (CLI) report their own cost


class LLMBackend:
    name = "base"
    native_citations = False   # True if the backend returns provider-native citations (converted to markers)
    supports_batch = False

    def complete(self, req: LLMRequest) -> LLMResponse:  # pragma: no cover - interface
        raise NotImplementedError


def est_tokens(text: str) -> int:
    return max(1, (len(text) + 3) // 4)
