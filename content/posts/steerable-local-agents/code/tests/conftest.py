import asyncio
import sys
from pathlib import Path

import pytest
import pytest_asyncio
from aiohttp.test_utils import TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from stub_server import make_app  # noqa: E402
from steer.agent import Agent, Ev  # noqa: E402
from steer.llm import LLM  # noqa: E402
from steer.tools import Toolbox  # noqa: E402


class Rig:
    """An agent wired to a stub server, with helpers to watch its event bus."""

    def __init__(self, server, agent, bus, llm):
        self.server, self.agent, self.bus, self.llm = server, agent, bus, llm
        self.events: list[Ev] = []

    async def until(self, kind: str, pred=lambda d: True, timeout: float = 15.0) -> Ev:
        async def go():
            while True:
                ev = await self.bus.get()
                self.events.append(ev)
                if ev.kind == kind and pred(ev.data):
                    return ev
        return await asyncio.wait_for(go(), timeout)

    async def finish(self, timeout: float = 15.0) -> None:
        await self.until("turn_end", timeout=timeout)
        while not self.bus.empty():
            self.events.append(self.bus.get_nowait())

    def kinds(self) -> list[str]:
        return [e.kind for e in self.events]

    async def stats(self) -> dict:
        r = await self.llm.http.get(str(self.server.make_url("/stats")))
        return r.json()


@pytest_asyncio.fixture
async def make_rig(tmp_path):
    made = []

    async def factory(tps=300, prefill_ms=0.5, sleep=1.0, preempt=True):
        (tmp_path / "notes.txt").write_text("remember the milk\n")
        server = TestServer(make_app(tps, prefill_ms, sleep))
        await server.start_server()
        bus: asyncio.Queue = asyncio.Queue()
        llm = LLM(str(server.make_url("/v1")))
        agent = Agent(llm, Toolbox(tmp_path), bus, preempt=preempt)
        made.append((server, llm))
        return Rig(server, agent, bus, llm)

    yield factory
    for server, llm in made:
        await llm.http.aclose()
        await server.close()


def check_history(history):
    """Every assistant tool call must be answered by a tool message right after it."""
    i = 0
    while i < len(history):
        m = history[i]
        if m["role"] == "assistant" and m.get("tool_calls"):
            ids = [c["id"] for c in m["tool_calls"]]
            following = history[i + 1: i + 1 + len(ids)]
            assert [x["role"] for x in following] == ["tool"] * len(ids), history
            assert [x["tool_call_id"] for x in following] == ids
            i += len(ids)
        elif m["role"] == "tool":
            raise AssertionError(f"orphan tool message at {i}")
        i += 1
