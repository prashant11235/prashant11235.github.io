"""A scripted OpenAI-compatible server that imitates the parts of llama-server the agent relies on.

It is a test double, not a model. Its replies come from a fixed policy. It does simulate:
  * SSE streaming at a configurable tokens/second,
  * a prompt cache with one slot (cache_n / prompt_n in `timings`, like llama-server),
  * prefill time proportional to the uncached prompt tokens,
  * generation stopping when the client disconnects.
Tokens are whitespace-separated words, so the numbers are only meaningful relative to each other.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import time

from aiohttp import web


def render(messages: list[dict]) -> list[str]:
    out: list[str] = []
    for m in messages:
        out.append(f"<{m['role']}>")
        out += (m.get("content") or "").split()
        for tc in m.get("tool_calls") or []:
            out += json.dumps(tc["function"]).split()
        out.append("<end>")
    return out


def call(name: str, args: dict) -> dict:
    return {"name": name, "arguments": json.dumps(args)}


def policy(messages: list[dict], sleep: float = 3) -> tuple[str, list[dict]]:
    """The fake 'model'. Phase 1 looks around, phase 2 runs a slow build, phase 3 summarises.
    Any user message after the first one makes it drop its plan and acknowledge."""
    users = [m for m in messages if m["role"] == "user"]
    assistants = [m for m in messages if m["role"] == "assistant"]
    last = messages[-1]
    if last["role"] == "user" and len(users) > 1:
        return (f"Understood. New instruction: {users[-1]['content'].splitlines()[-1]} "
                "I am dropping the old plan and will follow this instead.", [])
    if not assistants:
        return ("I will list the project files first, then run the build and read the notes.",
                [call("list_dir", {"path": "."})])
    if len(assistants) == 1:
        return ("Now I will run the slow build and read the notes file.",
                [call("shell", {"command": f"sleep {sleep}; echo build ok"}),
                 call("read_file", {"path": "notes.txt"})])
    return ("All steps finished. The build passed and the notes were read.", [])


async def chat(request: web.Request) -> web.StreamResponse:
    st = request.app["state"]
    body = await request.json()
    messages = body["messages"]
    prompt = render(messages) + ["<assistant>"]      # the chat template ends with the assistant header
    lcp = 0
    for a, b in zip(st["slot"], prompt):
        if a != b:
            break
        lcp += 1
    cache_n = min(lcp, len(prompt) - 1) if body.get("cache_prompt", True) else 0
    prompt_n = len(prompt) - cache_n
    st["requests"].append({"cache_n": cache_n, "prompt_n": prompt_n, "n_messages": len(messages)})

    resp = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
    await resp.prepare(request)

    async def send(obj):
        await resp.write(b"data: " + json.dumps(obj).encode() + b"\n\n")

    t0 = time.monotonic()
    try:
        # prefill: only the uncached tokens cost time; the slot cache grows as we go
        st["slot"] = st["slot"][:cache_n]
        done = 0
        while done < prompt_n:
            n = min(16, prompt_n - done)
            await asyncio.sleep(n * st["prefill_ms"] / 1000)
            st["slot"] += prompt[cache_n + done: cache_n + done + n]
            done += n
        prompt_ms = (time.monotonic() - t0) * 1000

        text, calls = policy(messages, st["sleep"])
        words = text.split()
        gen = 0
        for w in words:
            await asyncio.sleep(1 / st["tps"])
            st["slot"].append(w)
            gen += 1
            await send({"choices": [{"index": 0, "delta": {"content": w + " "}}]})
        for i, c in enumerate(calls):
            await send({"choices": [{"index": 0, "delta": {"tool_calls": [{
                "index": i, "id": f"call_{len(st['requests'])}_{i}", "type": "function",
                "function": {"name": c["name"], "arguments": ""}}]}}]})
            args = c["arguments"]
            for j in range(0, len(args), 12):
                await asyncio.sleep(1 / st["tps"])
                st["slot"] += args[j:j + 12].split()
                gen += 1
                await send({"choices": [{"index": 0, "delta": {"tool_calls": [{
                    "index": i, "function": {"arguments": args[j:j + 12]}}]}}]})
        st["slot"].append("<end>")
        await send({"choices": [{"index": 0, "delta": {},
                                 "finish_reason": "tool_calls" if calls else "stop"}],
                    "timings": {"cache_n": cache_n, "prompt_n": prompt_n, "prompt_ms": prompt_ms,
                                "predicted_n": gen}})
        await resp.write(b"data: [DONE]\n\n")
    except (asyncio.CancelledError, ConnectionResetError):
        st["cancelled"] += 1       # client went away: stop generating, keep what is in the cache
        raise
    return resp


async def stats(request: web.Request) -> web.Response:
    st = request.app["state"]
    return web.json_response({"requests": st["requests"], "cancelled": st["cancelled"],
                              "slot_tokens": len(st["slot"])})


def make_app(tps: float = 20, prefill_ms: float = 2, sleep: float = 3) -> web.Application:
    app = web.Application()
    app["state"] = {"slot": [], "requests": [], "cancelled": 0, "tps": tps, "prefill_ms": prefill_ms,
                    "sleep": sleep}
    app.router.add_post("/v1/chat/completions", chat)
    app.router.add_get("/stats", stats)
    return app


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8081)
    ap.add_argument("--tps", type=float, default=20)
    ap.add_argument("--prefill-ms", type=float, default=2)
    ap.add_argument("--sleep", type=float, default=3, help="seconds the fake build command sleeps")
    a = ap.parse_args()
    web.run_app(make_app(a.tps, a.prefill_ms, a.sleep), port=a.port)
