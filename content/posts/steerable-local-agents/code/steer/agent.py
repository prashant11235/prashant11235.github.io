"""The agent loop, the steering queue and the three ways to change a running task.

Everything here runs on one asyncio event loop. submit() and interrupt() are plain
synchronous calls that the TUI can make at any moment. They never await, so they
cannot interleave with the loop in the middle of a check.
"""
from __future__ import annotations

import asyncio
import json
from collections import deque
from dataclasses import dataclass
from typing import Any

from .llm import LLM, Partial
from .tools import TOOL_SPECS, Progress, Toolbox

SYSTEM = (
    "You are a coding agent working in a project directory. Use the tools to inspect it. "
    "All paths are relative to the project directory. Use '.' for the project root. "
    "The user may send new messages while you work. Treat the latest message as the current "
    "instruction, and drop plans that it contradicts."
)


@dataclass
class Ev:
    """Event sent from the agent loop to the UI."""
    kind: str
    data: Any = None


class Agent:
    def __init__(self, llm: LLM, tools: Toolbox, bus: asyncio.Queue[Ev], preempt: bool = True,
                 system: str = SYSTEM):
        self.llm, self.tools, self.bus, self.preempt = llm, tools, bus, preempt
        self.history: list[dict] = [{"role": "system", "content": system}]
        self.steers: deque[str] = deque()      # delivered at the next boundary
        self.followups: deque[str] = deque()   # delivered after the turn ends
        self.state = "idle"                    # idle | sampling | tools
        self._task: asyncio.Task | None = None
        self._interrupt = asyncio.Event()
        self._steer = asyncio.Event()

    # ------------------------------------------------------------------ UI-facing API
    def submit(self, text: str, mode: str = "steer") -> None:
        """mode: 'steer' (next boundary), 'queue' (after the turn), 'now' (interrupt, then send)."""
        if self.state == "idle":
            self.state = "sampling"       # claim the agent before the task gets its first turn
            self._task = asyncio.get_running_loop().create_task(self._worker(text))
        elif mode == "queue":
            self.followups.append(text)
            self._emit("queued", text)
        else:
            self.steers.append(text)
            self._steer.set()
            self._emit("steer_pending", text)
            if mode == "now":
                self._interrupt.set()

    def interrupt(self) -> None:
        """Stop the stream and any running tool now. Pending steers still go out as the next step."""
        if self.state != "idle":
            self._interrupt.set()

    async def wait_idle(self) -> None:
        while self._task and not self._task.done():
            await asyncio.shield(self._task)

    # ------------------------------------------------------------------ the loop
    def _emit(self, kind: str, data: Any = None) -> None:
        self.bus.put_nowait(Ev(kind, data))

    async def _worker(self, first: str) -> None:
        self._emit("turn_start")
        self._add_user([first], first=True)
        try:
            while True:
                await self._run_steps()
                # No await between the last emptiness check in _run_steps and the lines below,
                # so a steer cannot slip in between "nothing pending" and "idle".
                if not self.followups:
                    break
                self.state = "sampling"
                self._add_user([self.followups.popleft()], first=True)
        except Exception as exc:  # model server down, bad response, ...
            self._emit("error", f"{type(exc).__name__}: {exc}")
        finally:
            self.state = "idle"
            self._interrupt.clear()
            self._steer.clear()
            self._emit("turn_end")

    async def _run_steps(self) -> None:
        while True:
            if self.steers:
                self._add_user(list(self.steers), first=False)
                self.steers.clear()
                self._steer.clear()

            # ---- sample
            self.state = "sampling"
            part = Partial()
            cut = [self._interrupt] + ([self._steer] if self.preempt else [])
            fired, _ = await self._race(
                self.llm.stream(self.history, TOOL_SPECS, part,
                                on_text=lambda t: self._emit("text", t)), *cut)
            calls = part.complete_calls() if fired is None else []
            if part.text or calls:
                msg: dict = {"role": "assistant", "content": part.text}
                if calls:
                    msg["tool_calls"] = [{"id": c["id"], "type": "function",
                                          "function": {"name": c["name"], "arguments": c["args"]}}
                                         for c in calls]
                self.history.append(msg)
            self._emit("assistant_done", {"text": part.text, "cut": fired is not None})
            if part.timings:
                self._emit("timings", part.timings)

            if fired is self._interrupt:
                self._interrupt.clear()
                self._emit("interrupted", "model")
                if self.steers:
                    continue
                return
            if fired is self._steer:      # preempted by a steer: replay with the steer appended
                continue

            # ---- tools
            if calls:
                self.state = "tools"
                interrupted = await self._run_calls(calls)
                if interrupted:
                    self._emit("interrupted", "tool")
                    if self.steers:
                        continue
                    return
                continue                  # tool results go back to the model
            if self.steers:               # model finished, but the user said something meanwhile
                continue
            return

    async def _run_calls(self, calls: list[dict]) -> bool:
        """Run tool calls one at a time. Returns True if the user interrupted."""
        interrupted = False
        for c in calls:
            if interrupted:
                self._tool_msg(c, "Not run: the user interrupted the task.")
                continue
            if self.steers:
                self._tool_msg(c, "Not run: the user sent a new message before this call started. "
                                  "Re-issue it if it is still needed.")
                self._emit("tool_skipped", c["name"])
                continue
            self._emit("tool_start", {"name": c["name"], "args": c["args"]})
            progress = Progress()
            try:
                args = json.loads(c["args"] or "{}")
                fired, value = await self._race(self.tools.run(c["name"], args, progress),
                                                self._interrupt)
                if fired is None:
                    result = value
                else:
                    interrupted = True
                    self._interrupt.clear()
                    result = ("Cancelled by the user while running."
                              + (f" Output so far:\n{progress.text}" if progress.text else ""))
            except Exception as exc:      # bad JSON, unknown tool, path outside root, ...
                result = f"Error: {type(exc).__name__}: {exc}"
            self._tool_msg(c, result)
            self._emit("tool_result", {"name": c["name"], "result": result})
        return interrupted

    # ------------------------------------------------------------------ helpers
    def _tool_msg(self, call: dict, content: str) -> None:
        self.history.append({"role": "tool", "tool_call_id": call["id"], "content": content})

    def _add_user(self, texts: list[str], first: bool) -> None:
        body = "\n\n".join(texts)
        if not first:
            body = ("[The user sent this while you were working. It overrides earlier plans "
                    "where they conflict.]\n" + body)
        self.history.append({"role": "user", "content": body})
        self._emit("user", {"texts": texts, "first": first})

    async def _race(self, coro, *events: asyncio.Event):
        """Run coro until it finishes or one of the events is set.

        Returns (None, result) on completion, or (event, None) after cancelling coro.
        Cancelling closes the HTTP stream, or kills the subprocess.
        """
        work = asyncio.ensure_future(coro)
        waiters = [asyncio.ensure_future(e.wait()) for e in events]
        try:
            await asyncio.wait([work, *waiters], return_when=asyncio.FIRST_COMPLETED)
            if work.done():
                return None, work.result()    # re-raises errors from the work
            work.cancel()
            try:
                await work
            except asyncio.CancelledError:
                pass
            return next(e for e, w in zip(events, waiters) if w.done()), None
        finally:
            for w in waiters:
                w.cancel()
            if not work.done():               # we were cancelled ourselves
                work.cancel()
