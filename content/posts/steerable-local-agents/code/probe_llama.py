"""Measure the llama-server behaviour that steering depends on. Run against a real server:

    llama-server -m model.gguf --jinja -c 8192 -np 1 --port 8082
    python probe_llama.py http://127.0.0.1:8082

Prints measurements only. Nothing here is a benchmark of the model, only of cache and cancel behaviour.
"""
import asyncio
import json
import sys
import time
import uuid

import httpx

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8082").rstrip("/")
FILLER = " ".join(f"Line {i}: the quick brown fox number {i} jumps over lazy dog {i * 7}." for i in range(120))


async def stream(http, messages, cache_prompt=True, max_tokens=64, stop_after=None, tag=""):
    """Returns (text, timings, wall_seconds_to_first_token, cancelled)."""
    body = {"messages": messages, "stream": True, "max_tokens": max_tokens, "temperature": 0,
            "cache_prompt": cache_prompt, "id_slot": 0}
    text, timings, ttft, n = "", None, None, 0
    t0 = time.monotonic()
    async with http.stream("POST", f"{BASE}/v1/chat/completions", json=body) as r:
        async for line in r.aiter_lines():
            if not line.startswith("data:") or line.strip() == "data: [DONE]":
                continue
            c = json.loads(line[5:])
            if c.get("timings"):
                timings = c["timings"]
            for ch in c.get("choices", []):
                d = (ch.get("delta") or {}).get("content")
                if d:
                    ttft = ttft or time.monotonic() - t0
                    text += d
                    n += 1
            if stop_after and n >= stop_after:
                break              # leaving the `async with` closes the connection
    return text, timings, ttft, stop_after is not None


async def slot_busy(http):
    r = await http.get(f"{BASE}/slots")
    return r.json()[0]["is_processing"]


def show(label, t, ttft):
    if t:
        print(f"{label:46s} cache_n={t['cache_n']:5d} prompt_n={t['prompt_n']:5d} "
              f"prompt_ms={t['prompt_ms']:8.1f} first_token={ttft and round(ttft, 2)}s")
    else:
        print(f"{label:46s} (no timings)  first_token={ttft and round(ttft, 2)}s")


async def main():
    async with httpx.AsyncClient(timeout=None) as http:
        base = [{"role": "system", "content": f"You are a terse assistant. Run id {uuid.uuid4().hex}."},  # unique prefix: truly cold
                {"role": "user", "content": "Here is a log:\n" + FILLER + "\nSummarise it in one sentence."}]

        print("== 1. cold prompt, then the same conversation with a steer appended")
        text, t, ttft, _ = await stream(http, base, max_tokens=24)
        show("first call (cold)", t, ttft)
        steered = base + [{"role": "assistant", "content": text},
                          {"role": "user", "content": "Actually, answer in French."}]
        _, t, ttft, _ = await stream(http, steered, max_tokens=24)
        show("steer appended, cache_prompt=true", t, ttft)
        _, t, ttft, _ = await stream(http, steered, cache_prompt=False, max_tokens=24)
        show("same request, cache_prompt=false", t, ttft)

        print("\n== 2. cancel mid-stream, then replay with the partial reply + a steer")
        long_task = base[:1] + [{"role": "user", "content": "Here is a log:\n" + FILLER +
                                 "\nWrite a long, detailed analysis of it."}]
        await stream(http, long_task, max_tokens=8)        # warm the slot
        partial, _, _, _ = await stream(http, long_task, max_tokens=400, stop_after=25)
        t0 = time.monotonic()
        while await slot_busy(http):
            await asyncio.sleep(0.02)
        print(f"slot idle {time.monotonic() - t0:.2f}s after the client disconnected "
              f"(partial reply: {len(partial)} chars)")
        redirected = long_task + [{"role": "assistant", "content": partial},
                                  {"role": "user", "content": "Stop. Give me one sentence instead."}]
        _, t, ttft, _ = await stream(http, redirected, max_tokens=24)
        show("replay with partial reply + steer", t, ttft)

        print("\n== 3. cancel during prompt processing")
        big = [{"role": "user", "content": f"New topic {uuid.uuid4().hex}. " + FILLER * 3 + " Summarise."}]
        task = asyncio.ensure_future(stream(http, big, max_tokens=8))
        await asyncio.sleep(0.4)
        busy_before = await slot_busy(http)
        task.cancel()
        t0 = time.monotonic()
        try:
            await task
        except asyncio.CancelledError:
            pass
        while await slot_busy(http):
            await asyncio.sleep(0.02)
        print(f"slot was busy at cancel: {busy_before}; idle {time.monotonic() - t0:.2f}s after cancel")


asyncio.run(main())
