"""Streaming client for an OpenAI-compatible endpoint (llama-server, or the stub)."""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable

import httpx


@dataclass
class Partial:
    """Everything received so far from one model call.

    The caller owns this object, so the text survives if the call is cancelled.
    """
    text: str = ""
    calls: dict[int, dict] = field(default_factory=dict)  # index -> {id, name, args}
    timings: dict[str, Any] | None = None
    finish_reason: str | None = None

    def complete_calls(self) -> list[dict]:
        """Tool calls whose arguments are fully received (only valid after a clean finish)."""
        return [self.calls[i] for i in sorted(self.calls)]


class LLM:
    def __init__(self, base_url: str = "http://127.0.0.1:8080/v1", model: str = "local",
                 temperature: float = 0.2, id_slot: int = 0):
        self.url = base_url.rstrip("/") + "/chat/completions"
        self.model = model
        self.temperature = temperature
        self.id_slot = id_slot
        # No read timeout: prompt processing can be silent for a long time.
        self.http = httpx.AsyncClient(timeout=httpx.Timeout(10.0, read=None))

    async def stream(self, messages: list[dict], tools: list[dict], out: Partial,
                     on_text: Callable[[str], None] | None = None) -> None:
        payload = {
            "model": self.model,
            "messages": messages,
            "tools": tools,
            "stream": True,
            "temperature": self.temperature,
            "cache_prompt": True,      # llama.cpp: reuse the KV cache for the common prefix
            "id_slot": self.id_slot,   # llama.cpp: always use the same slot
        }
        async with self.http.stream("POST", self.url, json=payload) as r:
            if r.status_code != 200:
                body = (await r.aread()).decode(errors="replace")[:300]
                raise RuntimeError(f"model server returned {r.status_code}: {body}")
            async for line in r.aiter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                chunk = json.loads(data)
                if chunk.get("timings"):
                    out.timings = chunk["timings"]
                for choice in chunk.get("choices", []):
                    delta = choice.get("delta") or {}
                    if delta.get("content"):
                        out.text += delta["content"]
                        if on_text:
                            on_text(delta["content"])
                    for tc in delta.get("tool_calls") or []:
                        slot = out.calls.setdefault(
                            tc.get("index", 0),
                            {"id": None, "name": "", "args": ""})
                        slot["id"] = tc.get("id") or slot["id"]
                        fn = tc.get("function") or {}
                        slot["name"] += fn.get("name") or ""
                        slot["args"] += fn.get("arguments") or ""
                    if choice.get("finish_reason"):
                        out.finish_reason = choice["finish_reason"]
        for c in out.calls.values():
            c["id"] = c["id"] or f"call_{uuid.uuid4().hex[:8]}"
