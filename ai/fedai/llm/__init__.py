"""LLM backends behind one interface. `make_backend(settings)` picks by FEDAI_LLM:
   anthropic  - real API (needs ANTHROPIC_API_KEY or `ant auth login`)
   claude_cli - your local Claude login via `claude -p`
   simulated  - deterministic offline policy model (default when no key)
   auto       - anthropic if ANTHROPIC_API_KEY is set, else simulated  (never silently spends a subscription)"""
from __future__ import annotations

import os

from .base import LLMBackend, LLMRequest, LLMResponse, ToolCall, Usage  # noqa: F401


def make_backend(settings) -> LLMBackend:
    kind = settings.llm_backend
    if kind == "auto":
        kind = "anthropic" if os.environ.get("ANTHROPIC_API_KEY") else "simulated"
    if kind == "anthropic":
        from .anthropic_backend import AnthropicBackend
        return AnthropicBackend(settings)
    if kind == "claude_cli":
        from .cli_backend import ClaudeCLIBackend
        return ClaudeCLIBackend(settings)
    if kind == "simulated":
        from .simulated import SimulatedLLM
        return SimulatedLLM(settings)
    raise ValueError(f"unknown llm backend {kind!r}")
