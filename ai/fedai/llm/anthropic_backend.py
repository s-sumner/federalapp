"""Real Claude API backend (official `anthropic` SDK).

Cost levers applied here:
  * Prompt caching: tools + system are a frozen, deterministic prefix with cache_control on the last system block
    (and an optional large `cache_prefix` block, e.g. a document being contextualized, is cached too).
  * Model routing by tier (answer=Sonnet, cheap=Haiku). Effort set per tier (output_config.effort) - lower effort = fewer tokens.
  * max_tokens caps on every call. SDK retries are used as-is (no hand-rolled retry loops).
  * Server-side refusal fallback (beta) enabled by default for Sonnet 5.5 per Anthropic guidance; if the SDK
    rejects the kwargs we transparently retry without it.
  * Batch API (50% discount) for bulk jobs via `batch_complete`.
Citations: tool results carry `search_result` blocks with citations enabled. Claude's cited text blocks come back with
`search_result_location` citations whose `source` is our label (S1, S2...) and we convert them to [[S#]] markers so
the same server-side validator runs for every backend.
Not exercised in the offline test environment (needs ANTHROPIC_API_KEY); keep behind the factory's explicit selection.
"""
from __future__ import annotations

import time

from .base import LLMBackend, LLMRequest, LLMResponse, ToolCall, Usage


class AnthropicBackend(LLMBackend):
    name = "anthropic"
    native_citations = True
    supports_batch = True

    def __init__(self, settings):
        import anthropic  # imported lazily so the package works without the SDK installed
        self.s = settings
        self.client = anthropic.Anthropic()
        self._anthropic = anthropic

    def _model(self, tier: str) -> str:
        return self.s.cheap_model if tier == "cheap" else (self.s.judge_model if tier == "judge" else self.s.answer_model)

    def _build(self, req: LLMRequest) -> dict:
        system = [{"type": "text", "text": req.system, "cache_control": {"type": "ephemeral"}}]
        tools = None
        if req.tools:
            tools = [dict(t) for t in req.tools]           # order is deterministic -> stable cache prefix
        messages = list(req.messages)
        if req.cache_prefix:
            first = messages[0]
            blocks = [{"type": "text", "text": req.cache_prefix, "cache_control": {"type": "ephemeral"}},
                      {"type": "text", "text": first["content"] if isinstance(first["content"], str) else first["content"][0]["text"]}]
            messages[0] = {"role": "user", "content": blocks}
        kw = dict(model=self._model(req.tier), max_tokens=req.max_tokens, system=system, messages=messages)
        if tools:
            kw["tools"] = tools
        if req.effort:
            kw["output_config"] = {"effort": req.effort}
        return kw

    def complete(self, req: LLMRequest) -> LLMResponse:
        kw = self._build(req)
        t0 = time.time()
        try:
            if self.s.use_server_fallbacks and kw["model"] in ("claude-sonnet-5-5", "claude-opus-5-5"):
                msg = self.client.beta.messages.create(betas=["server-side-fallback-2026-07-01"], fallbacks="default", **kw)
            else:
                msg = self.client.messages.create(**kw)
        except TypeError:   # older SDK without fallbacks kwarg
            msg = self.client.messages.create(**kw)
        return self._parse(msg, kw["model"], (time.time() - t0) * 1000)

    @staticmethod
    def _parse(msg, model: str, ms: float) -> LLMResponse:
        text_parts, calls, content = [], [], []
        for b in msg.content:
            if b.type not in ("text", "tool_use"):          # e.g. thinking blocks: replay verbatim on the next turn (API requirement)
                content.append(b.model_dump(exclude_none=True))
                continue
            if b.type == "text":
                t = b.text
                labels = []
                for c in (getattr(b, "citations", None) or []):
                    src = getattr(c, "source", None)
                    if src and src not in labels:
                        labels.append(src)
                if labels:
                    t = t.rstrip() + " " + " ".join(f"[[{l}]]" for l in labels)
                text_parts.append(t)
                content.append({"type": "text", "text": b.text})
            elif b.type == "tool_use":
                calls.append(ToolCall(b.id, b.name, dict(b.input)))
                content.append({"type": "tool_use", "id": b.id, "name": b.name, "input": dict(b.input)})
        u = msg.usage
        usage = Usage(input_tokens=getattr(u, "input_tokens", 0) or 0, output_tokens=getattr(u, "output_tokens", 0) or 0,
                      cache_write_tokens=getattr(u, "cache_creation_input_tokens", 0) or 0,
                      cache_read_tokens=getattr(u, "cache_read_input_tokens", 0) or 0)
        return LLMResponse(text="".join(text_parts).strip(), tool_calls=calls, usage=usage, model=model,
                           stop_reason=msg.stop_reason or "end_turn", latency_ms=ms, assistant_content=content)

    # ------------------------------------------------------------------ Batch API (50% off, async)
    def batch_complete(self, reqs: list[LLMRequest], poll_s: float = 30.0) -> list[LLMResponse]:
        from anthropic.types.message_create_params import MessageCreateParamsNonStreaming
        from anthropic.types.messages.batch_create_params import Request
        batch = self.client.messages.batches.create(requests=[
            Request(custom_id=f"r{i}", params=MessageCreateParamsNonStreaming(**self._build(r))) for i, r in enumerate(reqs)])
        while self.client.messages.batches.retrieve(batch.id).processing_status != "ended":
            time.sleep(poll_s)
        out: dict[str, LLMResponse] = {}
        for res in self.client.messages.batches.results(batch.id):     # any order -> key by custom_id
            if res.result.type == "succeeded":
                out[res.custom_id] = self._parse(res.result.message, res.result.message.model, 0.0)
            else:
                out[res.custom_id] = LLMResponse(text="", stop_reason=res.result.type)
        return [out.get(f"r{i}", LLMResponse()) for i in range(len(reqs))]
