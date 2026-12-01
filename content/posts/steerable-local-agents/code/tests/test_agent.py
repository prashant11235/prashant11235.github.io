import asyncio
import subprocess
import time

import pytest

from conftest import check_history
from steer.llm import LLM, Partial
from steer.tools import Progress, Toolbox

pytestmark = pytest.mark.asyncio


def contents(history, role):
    return [m["content"] for m in history if m["role"] == role]


async def test_baseline_runs_three_model_calls(make_rig):
    rig = await make_rig()
    rig.agent.submit("Run the build.")
    await rig.finish()
    h = rig.agent.history
    check_history(h)
    assert len((await rig.stats())["requests"]) == 3
    assert any("build ok" in c for c in contents(h, "tool"))
    assert "All steps finished" in contents(h, "assistant")[-1]


async def test_steer_during_tool_lets_it_finish_and_skips_the_rest(make_rig):
    rig = await make_rig(sleep=1.0)
    rig.agent.submit("Run the build.")
    await rig.until("tool_start", lambda d: d["name"] == "shell")
    rig.agent.submit("Use the staging config.", "steer")
    await rig.finish()
    h = rig.agent.history
    check_history(h)
    tools = contents(h, "tool")
    assert any("build ok" in c for c in tools), "running tool must be allowed to finish"
    assert any(c.startswith("Not run") for c in tools), "later calls must be skipped"
    assert "staging config" in contents(h, "user")[-1]
    assert "Understood" in contents(h, "assistant")[-1]
    assert h[-2]["role"] == "user" and h[-3]["role"] == "tool"   # steer lands after all tool results
    assert "tool_skipped" in rig.kinds()


async def test_steer_while_streaming_cuts_the_stream_and_reuses_cache(make_rig):
    rig = await make_rig(tps=15)                      # slow stream, so we can hit it mid-sentence
    rig.agent.submit("Run the build.")
    await rig.until("text")
    await rig.until("text")
    rig.agent.submit("Stop. Only list the files.")
    await rig.finish()
    h = rig.agent.history
    check_history(h)
    done = [e.data for e in rig.events if e.kind == "assistant_done"]
    assert done[0]["cut"] is True
    partial = contents(h, "assistant")[0]
    assert 0 < len(partial) < len("I will list the project files first, then run the build and read the notes.")
    reqs = (await rig.stats())["requests"]
    assert len(reqs) == 2
    # the second request shares the whole first prompt plus the partial reply with the cache
    assert reqs[1]["cache_n"] >= reqs[0]["prompt_n"] + 2
    assert reqs[1]["prompt_n"] < reqs[0]["prompt_n"]


async def test_without_preempt_a_steer_waits_for_the_stream_to_end(make_rig):
    rig = await make_rig(tps=100, preempt=False)
    rig.agent.submit("Run the build.")
    await rig.until("text")
    rig.agent.submit("Actually only list the files.")
    await rig.finish()
    done = [e.data for e in rig.events if e.kind == "assistant_done"]
    assert done[0]["cut"] is False
    # the first call's tool (list_dir) was skipped because the steer was already pending
    assert any(c.startswith("Not run") for c in contents(rig.agent.history, "tool"))
    assert "Understood" in contents(rig.agent.history, "assistant")[-1]


async def test_steer_during_final_answer_is_not_lost(make_rig):
    rig = await make_rig(tps=200, sleep=0.1, preempt=False)
    rig.agent.submit("Run the build.")
    await rig.until("text", lambda d: d.startswith("All"))      # inside the last model call
    rig.agent.submit("One more thing: print the date.")
    await rig.finish()
    h = rig.agent.history
    assert "print the date" in contents(h, "user")[-1]
    assert "Understood" in contents(h, "assistant")[-1]
    assert rig.agent.state == "idle"


async def test_interrupt_kills_the_running_tool_quickly(make_rig):
    rig = await make_rig(sleep=30)
    rig.agent.submit("Run the build.")
    await rig.until("tool_start", lambda d: d["name"] == "shell")
    t0 = time.monotonic()
    rig.agent.interrupt()
    await rig.finish()
    assert time.monotonic() - t0 < 3
    h = rig.agent.history
    check_history(h)
    tools = contents(h, "tool")
    assert any(c.startswith("Cancelled by the user") for c in tools)
    assert any("interrupted" in c for c in tools if c.startswith("Not run"))
    assert not any("build ok" in c for c in tools)
    assert "interrupted" in rig.kinds()
    assert rig.agent.state == "idle"


async def test_now_mode_interrupts_and_delivers_the_message(make_rig):
    rig = await make_rig(sleep=30)
    rig.agent.submit("Run the build.")
    await rig.until("tool_start", lambda d: d["name"] == "shell")
    rig.agent.submit("Forget the build, say hello.", "now")
    await rig.finish()
    h = rig.agent.history
    check_history(h)
    assert "say hello" in contents(h, "user")[-1]
    assert "Understood" in contents(h, "assistant")[-1]


async def test_queue_mode_waits_for_the_turn_to_finish(make_rig):
    rig = await make_rig(sleep=0.1)
    rig.agent.submit("Run the build.")
    await rig.until("tool_start", lambda d: d["name"] == "shell")
    rig.agent.submit("Then write a summary.", "queue")
    await rig.finish()
    h = rig.agent.history
    users = contents(h, "user")
    assert users[-1] == "Then write a summary."          # no steering frame: it is a normal turn
    assert any("build ok" in c for c in contents(h, "tool"))   # the first task completed unharmed


async def test_two_quick_submits_start_one_turn(make_rig):
    rig = await make_rig(tps=100, sleep=0.1)
    rig.agent.submit("First.")
    rig.agent.submit("Second, sent in the same tick.")
    await rig.finish()
    assert rig.kinds().count("turn_start") == 1
    assert "Second" in contents(rig.agent.history, "user")[-1]


async def test_cancelling_during_prefill_closes_the_connection(make_rig):
    rig = await make_rig(prefill_ms=50)
    messages = [{"role": "user", "content": " ".join(["word"] * 400)}]    # ~20 s of fake prefill
    part = Partial()
    task = asyncio.ensure_future(rig.llm.stream(messages, [], part))
    await asyncio.sleep(0.3)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.sleep(0.3)
    assert (await rig.stats())["cancelled"] == 1


async def test_bad_tool_calls_come_back_as_errors_not_crashes(tmp_path):
    box = Toolbox(tmp_path)
    for name, args in [("nope", {}), ("read_file", {"path": "../../etc/passwd"}), ("read_file", {})]:
        with pytest.raises(Exception):
            await box.run(name, args, Progress())


async def test_toolbox_shell_cancel_kills_the_process_group(tmp_path):
    box = Toolbox(tmp_path)
    prog = Progress()
    task = asyncio.ensure_future(box.run("shell", {"command": "echo started; sleep 31.337"}, prog))
    await asyncio.sleep(0.5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert "started" in prog.text
    out = subprocess.run(["pgrep", "-f", "sleep 31.337"], capture_output=True, text=True).stdout
    assert out.strip() == ""
