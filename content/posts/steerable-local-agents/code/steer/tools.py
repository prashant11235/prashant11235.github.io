"""A few tools. Each tool writes progress into a caller-owned object so a cancelled run still reports what it did."""
from __future__ import annotations

import asyncio
import os
import signal
from dataclasses import dataclass
from pathlib import Path

MAX_OUT = 4000  # characters returned to the model per tool call

TOOL_SPECS = [
    {"type": "function", "function": {
        "name": "list_dir", "description": "List the files in a directory of the project.",
        "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "read_file", "description": "Read a text file from the project.",
        "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "shell", "description": "Run a shell command in the project directory and return its output.",
        "parameters": {"type": "object", "properties": {"command": {"type": "string"}}, "required": ["command"]}}},
]


@dataclass
class Progress:
    text: str = ""


def clip(s: str) -> str:
    if len(s) <= MAX_OUT:
        return s
    return s[:MAX_OUT] + f"\n[... {len(s) - MAX_OUT} more characters cut]"


class Toolbox:
    def __init__(self, root: str | Path):
        self.root = Path(root).resolve()

    def _path(self, p: str) -> Path:
        full = (self.root / p).resolve()
        if self.root not in (full, *full.parents):
            raise ValueError(f"path {p!r} is outside the project directory")
        return full

    async def run(self, name: str, args: dict, progress: Progress) -> str:
        if name == "list_dir":
            names = sorted(x.name + ("/" if x.is_dir() else "") for x in self._path(args["path"]).iterdir())
            return "\n".join(names) or "(empty)"
        if name == "read_file":
            return clip(self._path(args["path"]).read_text(errors="replace"))
        if name == "shell":
            return await self._shell(args["command"], progress)
        raise KeyError(f"unknown tool {name!r}")

    async def _shell(self, command: str, progress: Progress) -> str:
        # Not a sandbox. Run this only in a directory you are happy to lose.
        proc = await asyncio.create_subprocess_shell(
            command, cwd=self.root, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT, start_new_session=True)
        try:
            while chunk := await proc.stdout.read(4096):
                progress.text += chunk.decode(errors="replace")
            code = await proc.wait()
            return clip(f"{progress.text}\n[exit code {code}]")
        except asyncio.CancelledError:
            os.killpg(proc.pid, signal.SIGKILL)  # kill the whole process group, not just the shell
            await proc.wait()
            raise
