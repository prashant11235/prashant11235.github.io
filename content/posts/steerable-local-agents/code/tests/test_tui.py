import asyncio
import os

import pytest
from aiohttp.test_utils import TestServer

from stub_server import make_app
from steer.agent import Agent
from steer.llm import LLM
from steer.tools import Toolbox
from steer.tui import SteerApp

pytestmark = pytest.mark.asyncio


async def wait_until(pred, timeout=15.0):
    async def go():
        while not pred():
            await asyncio.sleep(0.05)
    await asyncio.wait_for(go(), timeout)


def log_text(app) -> str:
    log = app.query_one("#log")
    return "\n".join(line.text for line in log.lines)


async def make_app_under_test(tmp_path, **kw):
    (tmp_path / "notes.txt").write_text("hello\n")
    server = TestServer(make_app(**kw))
    await server.start_server()
    bus = asyncio.Queue()
    llm = LLM(str(server.make_url("/v1")))
    agent = Agent(llm, Toolbox(tmp_path), bus)
    return server, llm, agent, SteerApp(agent, bus)


async def test_typing_while_the_agent_works_steers_it(tmp_path):
    server, llm, agent, app = await make_app_under_test(tmp_path, tps=300, prefill_ms=0.5, sleep=1.5)
    async with app.run_test(size=(110, 40)) as pilot:
        await pilot.press(*"Run the build.", "enter")
        await wait_until(lambda: "shell(" in log_text(app))
        # the input box still has focus and accepts text while the tool runs
        assert app.query_one("Input").has_focus
        await pilot.press(*"Use staging.", "enter")
        await pilot.pause(0.1)
        assert "pending steer" in str(app.query_one("#pending").render())
        if os.environ.get("SHOT_DIR"):
            app.save_screenshot("tui-pending-steer.svg", os.environ["SHOT_DIR"])
        await wait_until(lambda: agent.state == "idle" and "Understood" in log_text(app))
        text = log_text(app)
        assert "you (steer): Use staging." in text
        assert "skipped" in text
        assert str(app.query_one("#pending").render()).strip() == ""
        if os.environ.get("SHOT_DIR"):
            app.save_screenshot("tui-steer-landed.svg", os.environ["SHOT_DIR"])
    await llm.http.aclose()
    await server.close()


async def test_escape_interrupts_a_running_tool(tmp_path):
    server, llm, agent, app = await make_app_under_test(tmp_path, tps=300, prefill_ms=0.5, sleep=30)
    async with app.run_test(size=(110, 40)) as pilot:
        await pilot.press(*"Run the build.", "enter")
        await wait_until(lambda: "shell(" in log_text(app))
        await pilot.press("escape")
        await wait_until(lambda: agent.state == "idle", timeout=5)
        assert "[interrupted while tool]" in log_text(app)
    await llm.http.aclose()
    await server.close()
