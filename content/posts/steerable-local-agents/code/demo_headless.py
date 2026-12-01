"""Drive the agent without the TUI, and print its events. Useful against a real llama-server.

    python demo_headless.py --url http://127.0.0.1:8082/v1 --workdir /tmp/demo_proj \
        --task "List the files, then read README.txt and summarise it." \
        --steer "Also read todo.txt." --steer-after tool_result
"""
import argparse
import asyncio
import time

from steer.agent import Agent
from steer.llm import LLM
from steer.tools import Toolbox


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8080/v1")
    ap.add_argument("--workdir", default=".")
    ap.add_argument("--task", required=True)
    ap.add_argument("--steer", help="message to send while the agent works")
    ap.add_argument("--steer-after", default="tool_start", help="event kind that triggers the steer")
    ap.add_argument("--mode", default="steer", choices=["steer", "now", "queue"])
    a = ap.parse_args()

    bus: asyncio.Queue = asyncio.Queue()
    agent = Agent(LLM(a.url), Toolbox(a.workdir), bus)
    t0 = time.monotonic()
    agent.submit(a.task)
    sent = False
    streaming = False
    while True:
        ev = await asyncio.wait_for(bus.get(), 300)
        stamp = f"[{time.monotonic() - t0:6.1f}s]"
        if ev.kind == "text":
            if not streaming:
                print(f"{stamp} assistant: ", end="", flush=True)
                streaming = True
            print(ev.data, end="", flush=True)
        else:
            if streaming:
                print()
                streaming = False
            print(f"{stamp} {ev.kind}: {str(ev.data)[:160]!r}")
        if ev.kind == a.steer_after and a.steer and not sent:
            sent = True
            agent.submit(a.steer, a.mode)
        if ev.kind == "turn_end":
            break
    print("\n--- history sent to the model ---")
    for m in agent.history[1:]:
        print(m["role"], "|", (m.get("content") or "")[:100].replace("\n", " "),
              "|", [c["function"]["name"] for c in m.get("tool_calls", [])] or "")


asyncio.run(main())
