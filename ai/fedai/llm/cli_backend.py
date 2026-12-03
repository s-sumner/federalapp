"""Use your local Claude login as the LLM: shells out to Claude Code in headless mode (`claude -p`).

Honest note: there is no API for the Claude *Desktop app* itself. The nearest thing is the Claude Code CLI, which
reuses the same account sign-in and can be driven non-interactively. This backend:
  * disables every built-in tool (`--tools ""`), MCP, skills, hooks/settings, and session persistence, replaces the
    system prompt, and asks for JSON output -> it behaves as a plain text-completion model,
  * emulates tool use with a JSON protocol (the model replies {"tool_calls":[...]} or {"answer":"..."}),
  * emulates citations with [[S#]] markers (validated server-side exactly like every other backend).
Limitations: slow (a process per call, ~2-10 s), no prompt-cache control, usage is billed to your plan,
and a protocol-following model is less reliable than native tool use. Great for trying the app without an API key.
Enable with FEDAI_LLM=claude_cli.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import time

from .base import LLMBackend, LLMRequest, LLMResponse, ToolCall, Usage

_MODEL_ALIAS = {"answer": "sonnet", "judge": "sonnet", "cheap": "haiku"}


def available() -> bool:
    return shutil.which("claude") is not None


def _flatten(messages: list) -> str:
    out = []
    for m in messages:
        c = m["content"]
        if isinstance(c, str):
            out.append(f"[{m['role'].upper()}]\n{c}")
            continue
        for b in c:
            if b["type"] == "text":
                out.append(f"[{m['role'].upper()}]\n{b['text']}")
            elif b["type"] == "tool_use":
                out.append(f"[ASSISTANT TOOL CALL] {b['name']} {json.dumps(b['input'])}")
            elif b["type"] == "tool_result":
                parts = []
                for x in b["content"]:
                    if x["type"] == "search_result":
                        parts.append(f"<source id=\"{x['source']}\" title=\"{x['title']}\">{' '.join(i['text'] for i in x['content'])}</source>")
                    else:
                        parts.append(x.get("text", ""))
                out.append(f"[TOOL RESULT{' (error)' if b.get('is_error') else ''}]\n" + "\n".join(parts))
    return "\n\n".join(out)


class ClaudeCLIBackend(LLMBackend):
    name = "claude_cli"
    native_citations = False

    def __init__(self, settings, timeout_s: int = 180):
        if not available():
            raise RuntimeError("`claude` CLI not found on PATH")
        self.s, self.timeout = settings, timeout_s

    def complete(self, req: LLMRequest) -> LLMResponse:
        system = req.system
        if req.tools:
            spec = json.dumps([{k: t[k] for k in ("name", "description", "input_schema")} for t in req.tools])
            system += ("\n\nYou have these tools (JSON schemas): " + spec +
                       "\nRespond with ONLY one JSON object, no prose, no code fences. To call tools: "
                       "{\"tool_calls\":[{\"name\":\"<tool>\",\"input\":{...}}]}. To answer: {\"answer\":\"<text with [[S#]] citation markers>\"}.")
        prompt = (req.cache_prefix + "\n\n" if req.cache_prefix else "") + _flatten(req.messages)
        cmd = ["claude", "-p", "--output-format", "json", "--tools", "", "--no-session-persistence", "--disable-slash-commands",
               "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}', "--setting-sources", "",
               "--model", _MODEL_ALIAS.get(req.tier, "sonnet"), "--system-prompt", system]
        t0 = time.time()
        proc = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=self.timeout)
        if proc.returncode != 0:
            raise RuntimeError(f"claude CLI failed: {proc.stderr[:300]}")
        data = json.loads(proc.stdout)
        raw = (data.get("result") or "").strip()
        u = data.get("usage", {})
        usage = Usage(input_tokens=u.get("input_tokens", 0), output_tokens=u.get("output_tokens", 0),
                      cache_write_tokens=u.get("cache_creation_input_tokens", 0), cache_read_tokens=u.get("cache_read_input_tokens", 0))
        text, calls, content = raw, [], []
        if req.tools:
            m = re.search(r"\{.*\}", raw, re.S)
            try:
                obj = json.loads(m.group(0)) if m else {}
            except json.JSONDecodeError:
                obj = {}
            if obj.get("tool_calls"):
                for i, tc in enumerate(obj["tool_calls"][:4]):
                    calls.append(ToolCall(f"cli_{int(t0*1000)}_{i}", tc.get("name", ""), tc.get("input", {}) or {}))
                    content.append({"type": "tool_use", "id": calls[-1].id, "name": calls[-1].name, "input": calls[-1].input})
                text = ""
            else:
                text = obj.get("answer", raw) if isinstance(obj, dict) else raw
        if not calls:
            content = [{"type": "text", "text": text}]
        return LLMResponse(text=text, tool_calls=calls, usage=usage, model=f"claude-cli:{_MODEL_ALIAS.get(req.tier)}",
                           stop_reason="tool_use" if calls else "end_turn", latency_ms=(time.time() - t0) * 1000,
                           assistant_content=content, cost_usd_reported=data.get("total_cost_usd"))
