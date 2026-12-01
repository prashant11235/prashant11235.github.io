"""Textual front end. The input box is always focused and always accepts text."""
from __future__ import annotations

import argparse
import asyncio

from rich.text import Text
from textual.app import App, ComposeResult
from textual.widgets import Input, RichLog, Static

from .agent import Agent, Ev
from .llm import LLM
from .tools import Toolbox

HELP = ("Enter steers the running task (or starts one). Esc interrupts. "
        "/now <text> interrupts and redirects. /queue <text> waits for the turn to end.")


class SteerApp(App):
    CSS = """
    #log { height: 1fr; border: round $primary-darken-2; padding: 0 1; }
    #live { height: auto; max-height: 8; padding: 0 2; color: $text; }
    #pending { height: auto; padding: 0 2; color: $warning; }
    #status { height: 1; padding: 0 2; background: $boost; color: $text-muted; }
    """
    BINDINGS = [("escape", "interrupt", "Interrupt"), ("ctrl+q", "quit", "Quit")]

    def __init__(self, agent: Agent, bus: "asyncio.Queue[Ev]"):
        super().__init__()
        self.agent, self.bus = agent, bus
        self.live = ""
        self.pending: list[str] = []
        self.queued: list[str] = []
        self.last_timings = ""

    def compose(self) -> ComposeResult:
        yield RichLog(id="log", wrap=True, markup=False)
        yield Static("", id="live")
        yield Static("", id="pending")
        yield Static("idle", id="status")
        yield Input(placeholder="Describe a task. " + HELP, id="box")

    def on_mount(self) -> None:
        self.query_one("#log", RichLog).write(Text(HELP, style="dim"))
        self.query_one(Input).focus()
        self.run_worker(self._pump(), exclusive=True)

    # ---- input: never disabled, never blocked by the agent's state
    def on_input_submitted(self, event: Input.Submitted) -> None:
        text = event.value.strip()
        event.input.value = ""
        if not text:
            return
        if text.startswith("/now "):
            self.agent.submit(text[5:].strip(), "now")
        elif text.startswith("/queue "):
            self.agent.submit(text[7:].strip(), "queue")
        else:
            self.agent.submit(text, "steer")
        self._refresh_status()

    def action_interrupt(self) -> None:
        self.agent.interrupt()

    # ---- events from the agent loop
    async def _pump(self) -> None:
        while True:
            self._handle(await self.bus.get())

    def _handle(self, ev: Ev) -> None:
        log = self.query_one("#log", RichLog)
        d = ev.data
        if ev.kind == "text":
            self.live += d
            self.query_one("#live", Static).update(Text(self.live, style="cyan"))
        elif ev.kind == "assistant_done":
            if d["text"]:
                log.write(Text(d["text"] + ("  [cut]" if d["cut"] else ""), style="cyan"))
            self.live = ""
            self.query_one("#live", Static).update("")
        elif ev.kind == "user":
            label = "you" if d["first"] else "you (steer)"
            for t in d["texts"]:
                log.write(Text(f"{label}: {t}", style="bold green"))
            if not d["first"]:
                self.pending = self.pending[len(d["texts"]):]
            elif d["texts"][0] in self.queued:
                self.queued.remove(d["texts"][0])
        elif ev.kind == "steer_pending":
            self.pending.append(d)
        elif ev.kind == "queued":
            self.queued.append(d)
        elif ev.kind == "tool_start":
            log.write(Text(f"  > {d['name']}({d['args']})", style="yellow"))
        elif ev.kind == "tool_result":
            log.write(Text("    " + d["result"].strip()[:300].replace("\n", "\n    "), style="dim"))
        elif ev.kind == "tool_skipped":
            log.write(Text(f"  > {d} skipped: a steer arrived first", style="dim yellow"))
        elif ev.kind == "interrupted":
            log.write(Text(f"  [interrupted while {d}]", style="bold red"))
        elif ev.kind == "timings":
            self.last_timings = (f"cache {d.get('cache_n', '?')} tok reused, "
                                 f"{d.get('prompt_n', '?')} tok evaluated")
        elif ev.kind == "error":
            log.write(Text(f"error: {d}", style="bold red"))
        self.query_one("#pending", Static).update(
            Text("\n".join(f"pending steer (lands after the current step): {t}" for t in self.pending)
                 + "".join(f"\nqueued for next turn: {t}" for t in self.queued)))
        self._refresh_status()

    def _refresh_status(self) -> None:
        self.query_one("#status", Static).update(f"{self.agent.state}   {self.last_timings}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8080/v1")
    ap.add_argument("--model", default="local")
    ap.add_argument("--workdir", default=".")
    ap.add_argument("--no-preempt", action="store_true",
                    help="let the current model call finish before a steer lands")
    a = ap.parse_args()
    bus: asyncio.Queue[Ev] = asyncio.Queue()
    agent = Agent(LLM(a.url, a.model), Toolbox(a.workdir), bus, preempt=not a.no_preempt)
    SteerApp(agent, bus).run()


if __name__ == "__main__":
    main()
