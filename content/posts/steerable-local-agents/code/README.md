# steer: a steerable terminal agent for a local llama-server

A small prototype that goes with the post `steerable-local-agents.md`.
It is a Textual TUI plus an agent loop that talks to any OpenAI-compatible server
(tested with llama-server). The input box stays live while the agent works.

| Gesture | Effect |
|---|---|
| Enter while idle | start a task |
| Enter while working | steer: the text lands at the next safe point (the stream is cut, or the running tool finishes first) |
| Esc | interrupt: stop the stream and kill the running tool; pending steers go out as the next step |
| `/now text` | interrupt and redirect in one gesture |
| `/queue text` | follow-up: starts only after the current turn ends |

## Run it

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt

# a real model
llama-server -m your-model.gguf --jinja -c 8192 -np 1 --port 8080
python -m steer.tui --url http://127.0.0.1:8080/v1 --workdir ~/some/sandbox

# or no model at all: a scripted stub that mimics streaming, tool calls, timings and a prompt cache
python stub_server.py --port 8081 --tps 12 --sleep 8 &
python -m steer.tui --url http://127.0.0.1:8081/v1 --workdir /tmp/sandbox
```

The shell tool is not sandboxed. Point `--workdir` at a directory you can afford to lose.

## Test it

```bash
python -m pytest            # 12 agent tests and 2 TUI tests, against the stub server
python probe_llama.py http://127.0.0.1:8082   # cache and cancel measurements against a real llama-server
python demo_headless.py --url http://127.0.0.1:8082/v1 --workdir /tmp/demo_proj \
  --task "List the files, then read README.txt." --steer "Also read todo.txt."
```

`results/` holds the raw output of the real-server runs that the post quotes.

## Layout

- `steer/agent.py`  the loop, steering queue, interrupt and race helper
- `steer/llm.py`    streaming client (SSE, tool-call deltas, `cache_prompt`, `id_slot`)
- `steer/tools.py`  list_dir, read_file, shell (process-group kill on cancel)
- `steer/tui.py`    Textual app
- `stub_server.py`  scripted OpenAI-compatible server
- `tests/`          pytest-asyncio tests
