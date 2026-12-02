---
title: "Steering a Local Coding Agent While It Works"
subtitle: "A local model behind llama-server will happily spend four minutes on the wrong approach."
description: "How to steer a locally running coding agent mid-task, the way Codex does, with a terminal UI, a steering queue, and llama-server."
date: 2026-05-22
tags: [local-ai, agents, llama-cpp, python]
popular: true
---

A local model behind llama-server will happily spend four minutes on the wrong approach. You see it editing the wrong module after the second tool call, and the only controls you have are Ctrl-C and a restart. Ctrl-C throws away the plan, and the restart makes the model read the same files again. Codex and Claude Code let you type while the agent runs, and the agent changes course at the next sensible moment without losing its place. This post works out how that behaviour is built, and then builds it on top of a llama.cpp server with a terminal UI.

The prototype is about 500 lines of Python with Textual. It lives in the `tech-blogs` folder alongside this post and has a test suite that runs against a scripted stub server. I also ran its pieces against a real llama-server with a 1.5B model on a CPU, and I report those measurements where they matter. The model is too small to judge steering quality, but llama-server's streaming, cancellation and cache behaviour are the same whatever the model.

## What Codex and Claude Code do with a message typed mid-task

Codex CLI has three gestures. Enter while a turn is running submits a steer. Tab queues a message that is sent after the turn finishes. Esc interrupts the turn and sends the pending steers immediately. The queue and the steer are separate pieces of state in the TUI. A pull request that reworked this (openai/codex #12868) describes the reason: Enter used to put text into the queue of drafts, which only drains after the turn ends, so an ordinary steer behaved like a queued draft. After the change, an Enter during a turn is submitted at once, and the TUI shows it in a footer as a pending steer until the core records it as a user message. If the turn is interrupted, pending steers go back into the composer.

The core side is a loop. I read `codex-rs/core/src/session/turn.rs` at commit `624fdee` from 1 December 2026. Each iteration of the turn loop starts by fetching pending input from the session's input queue, when the turn is in a state that accepts it, and recording it in the history as user input. Then the model is sampled and its tool calls run. After sampling, the loop computes `needs_follow_up = model_needs_follow_up || has_pending_input`. A model reply that contains no tool calls therefore does not end the turn if the user typed something in the meantime. A comment above the fetch says the pending input is "something like a message the user submitted through the UI while the model was running", and adds that the UI may support this while the model might not. A steer is just another user message that arrives at a particular point in the loop.

A third-party comparison of steering across agents (harnessnotes.com) describes the observable behaviour of Codex in more detail. According to it, a steer lands before the next model call, running tools are allowed to finish, and tool calls that have not started may be skipped. I take these as reported behaviour, not as something I verified. An experimental setting in the app server cuts the current model response short when input arrives. A bug report quoted on OpenAI's forum (issue 15842 in the Codex repository) describes a race at the end of a turn. A steer accepted in the narrow window after the final sampling iteration, but before teardown, could sit in the pending state with nothing left to deliver it. The proposed fix in that report turns such a message into a normal queued follow-up. Any implementation has to decide what happens at that last boundary, and the prototype below makes the check and the transition to idle a single step with no await between them.

The Claude Agent SDK documents the same idea at the API level. In TypeScript you pass an async generator of user messages as the prompt and yield from it as messages arrive. In Python you send each message with `client.query()`. The documentation states that a message sent during tool calls reaches the model after those tool calls finish, and that the model then answers it together with the earlier message in one response. If the turn ends first, the message starts a new turn. Interrupting is a separate call. In Python, `interrupt()` stops the response but does not clear the buffer, so the interrupted turn's result message is still waiting in the stream and has to be drained before the reply to the next query can be read. That detail matters for any design with a single output stream: an interrupt is an event in the stream, and the UI has to consume it.

Across these tools the semantics agree. A steer is queued and delivered at a boundary, usually after the current tool call. An interrupt stops work now. A follow-up waits for the turn to end. Everything else is detail about where exactly the boundary is.

## What llama-server provides

llama-server speaks the OpenAI chat completions protocol, including `stream: true` and `tools` when the model's chat template supports them. Recent builds enable the Jinja template engine by default, and `--jinja` is still accepted. A model with a native tool-call format, such as Qwen 2.5 or Llama 3.x, gets that format parsed into OpenAI-style `tool_calls`. Other models fall back to a generic handler. The log line `Chat format: Generic` tells you which one you have.

Three server features carry the weight of steering.

The first is cancellation by disconnect. When a streaming client closes its connection, the server cancels the task and frees the slot. The server log shows `srv stop: cancel task`. In my measurements, the slot was idle 0.03 to 0.05 seconds after the client disconnected during token generation. During prompt processing the behaviour is different, and I come back to it below.

The second is prompt caching. The `cache_prompt` request field defaults to true. The server compares the new prompt with the tokens already held in the slot and evaluates only the part after the first difference. The `id_slot` field pins a request to a slot. With several slots, the server otherwise picks one by prompt similarity, and an agent that wants its cache back should always ask for the same slot. The final streamed chunk carries a `timings` object. Two of its fields are the ones that matter here: `cache_n`, the number of prompt tokens reused from the cache, and `prompt_n`, the number evaluated. The agent surfaces both in its status line.

The third is slot persistence. With `--slot-save-path` set, `POST /slots/{id}?action=save` writes a slot's KV cache to a file and `action=restore` loads it back. A llama.cpp tutorial discussion repeats a warning from the server documentation that this endpoint may change and carries a security risk outside trusted setups. Saving and restoring helps when you resume a session after a restart. Steering a live session does not need it, because the slot already holds the cache.

## The agent loop and the rule that keeps the history valid

An agent turn alternates between two activities. Sampling sends the message history to the model and reads a streamed reply. Tool execution runs whatever calls the reply contained and appends their results. The loop ends when a reply contains no tool calls.

```mermaid
stateDiagram-v2
    [*] --> Idle
    Idle --> Sampling: submit(task)
    Sampling --> RunningTools: stream ended with tool calls
    RunningTools --> Sampling: every call finished, skipped or cancelled
    Sampling --> Sampling: steer cuts the stream, or the reply ended with a steer pending
    Sampling --> Idle: reply ended or interrupted, nothing pending
    RunningTools --> Idle: interrupted, nothing pending
```

The diagram has one transition for each way a user message can enter. Steers join when the loop goes from RunningTools back to Sampling, which is the usual case. They can also cut the stream while Sampling, and they can arrive during the last reply, in which case the loop refuses to go idle and samples again.

The history has a structural rule that limits where a steer can land. When the model's reply contains tool calls, the assistant message holds all of them, and the very next messages must be one tool message for each call, in order. Chat templates and OpenAI-compatible servers expect this pairing. A user message between an assistant message with tool calls and its results produces an invalid conversation. So a steer cannot be appended when it arrives. It has to wait until every call from the current reply has a result, even if that result is a note saying the call was not run. The prototype keeps the steers in a `deque` and drains it at the top of each step:

```python
async def _run_steps(self) -> None:
    while True:
        if self.steers:                                   # drain at the top of the step
            self._add_user(list(self.steers), first=False)
            self.steers.clear(); self._steer.clear()

        self.state = "sampling"
        part = Partial()                                  # owned by us, survives cancellation
        cut = [self._interrupt] + ([self._steer] if self.preempt else [])
        fired, _ = await self._race(self.llm.stream(self.history, TOOL_SPECS, part, ...), *cut)

        calls = part.complete_calls() if fired is None else []   # a cut reply has no usable calls
        if part.text or calls:
            self.history.append(assistant_message(part.text, calls))

        if fired is self._interrupt:                      # stop now
            self._interrupt.clear()
            if self.steers: continue
            return
        if fired is self._steer:                          # preempted: replay with the steer
            continue

        if calls:
            self.state = "tools"
            if await self._run_calls(calls):              # True when the user interrupted
                if self.steers: continue
                return
            continue                                      # results go back to the model
        if self.steers:                                   # reply finished, user spoke meanwhile
            continue
        return                                            # nothing pending: the turn is over
```

The listing is trimmed from `steer/agent.py`. The first three lines of the loop body are the whole delivery mechanism. The last four lines are the end-of-turn check. Nothing between the `if self.steers` test and the return awaits anything, and everything runs on one asyncio event loop. Since `submit()` is synchronous, it cannot run in the gap, so there is no lock and no race of the kind described in the Codex bug report. If you port this to threads, the check and the state change need a lock.

The `_race` helper runs a coroutine until it finishes or one of several events is set. In the second case it cancels the coroutine and reports which event fired. Cancelling a streaming request closes the HTTP connection, which is what makes llama-server stop generating. Cancelling a tool coroutine kills the subprocess. The `Partial` object is created by the caller and filled in as chunks arrive, so the text generated before a cut is still there afterwards.

When a reply is cut, its tool calls are discarded. A half-received JSON argument string cannot be executed, and the partial text alone is recorded as an assistant message. If the reply had produced no text yet, nothing is recorded and the history simply continues with the steer.

## An event bus between the TUI and the loop

The TUI and the agent share an event loop but not state. Input flows in through two synchronous methods. Output flows back through an `asyncio.Queue` of small event objects.

```mermaid
flowchart TB
    subgraph TUI["TUI process (Textual)"]
        direction TB
        Input["Input box<br/>always focused"]
        Pane["Streaming pane<br/>and transcript"]
        Pending["Pending steers<br/>and queued drafts"]
    end
    subgraph Agent["Agent (one asyncio task per turn)"]
        direction TB
        Submit["submit() and interrupt()<br/>synchronous, never block"]
        Steers[("steer queue<br/>follow-up queue")]
        Loop["Agent loop<br/>sample, run tools, repeat"]
        Bus[["event bus<br/>asyncio.Queue"]]
    end
    subgraph Server["llama-server"]
        Slot["Slot 0<br/>KV cache of the conversation"]
    end
    Tools["Toolbox<br/>files, shell subprocesses"]

    Input -->|"Enter, Esc, /now, /queue"| Submit
    Submit --> Steers
    Steers -->|"drained at the top of each step"| Loop
    Loop -->|"POST /v1/chat/completions, stream, cache_prompt"| Slot
    Slot -->|"SSE deltas, tool calls, timings"| Loop
    Loop -->|"run, cancel"| Tools
    Loop --> Bus
    Bus -->|"text, tool, steer events"| Pane
    Bus --> Pending
```

The input box never waits on the agent. `submit()` checks the agent state. If the agent is idle it starts a turn. If a turn is running, it appends the text to the steer queue, raises the `_steer` event and puts a `steer_pending` event on the bus. None of this awaits, so the Enter key handler returns immediately and the box is ready for the next line.

```python
def submit(self, text: str, mode: str = "steer") -> None:
    if self.state == "idle":
        self.state = "sampling"        # claim the agent before the new task has run its first line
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
```

The comment on the first branch records a bug the tests caught. My first version set the state inside the new task. Two `submit()` calls in the same tick both saw "idle" and started two workers. Claiming the state in `submit()` removed it, and `test_two_quick_submits_start_one_turn` guards it.

On the output side, the TUI reads events from the bus in a worker. Streaming text goes into a `Static` widget below the transcript and moves into the transcript when the reply completes. Pending steers are shown in a separate area, because they are not in the history yet. When the agent records them, a `user` event with `first=False` arrives, the transcript prints them as a steer and the pending line disappears. The two screenshots below come from the Textual test harness, which drives the real app with simulated key presses against the stub server.

![The TUI while a steer is pending: the shell tool is still running and the message waits in the footer](media/steerable-local-agents/tui-pending-steer.png)

Figure: The TUI while a steer is pending: the shell tool is still running and the message waits in the footer

![The same session after the tool finished: the second call was skipped and the steer was delivered](media/steerable-local-agents/tui-steer-landed.png)

Figure: The same session after the tool finished: the second call was skipped and the steer was delivered

The first screenshot shows the moment after Enter. The shell tool is running, the status line reads `tools`, and the typed message sits in the pending area. The second shows the result. The tool finished and printed its output, `read_file` was skipped, the steer appears in the transcript, and the model's next reply follows it. The text of that reply comes from the stub's script and says nothing about model quality.

The sequence below follows the same steer through every component.

```mermaid
sequenceDiagram
    actor U as User
    participant T as TUI
    participant A as Agent loop
    participant S as llama-server
    participant X as shell tool
    U->>T: "Run the build"
    T->>A: submit(task)
    A->>S: messages [system, user]
    S-->>A: stream: text + tool_calls [shell, read_file]
    A->>X: run shell
    U->>T: types "Use the staging config", Enter
    T->>A: submit(text, steer)
    Note over A: steer queued, event: steer_pending
    X-->>A: output, exit code 0
    Note over A: read_file not started, record "Not run" result
    A->>A: append steer as user message after the tool results
    A->>S: messages [..., assistant calls, tool results, steer]
    Note over S: common prefix is in the KV cache, only the new tail is evaluated
    S-->>A: stream: reply that follows the steer
    A-->>T: events: user (steer), text, turn_end
```

The model produced two tool calls in one reply. The steer arrived while the first ran. When the first finished, the loop saw a pending steer and recorded the second call as not run. It then appended the steer after both tool messages and sampled again.

## Steer, interrupt and redirect

Four user gestures map onto three loop behaviours and one queue.

| Gesture | Key in the prototype | Model stream | Running tool | Message lands |
|---|---|---|---|---|
| Steer | Enter | cut at once (default), or allowed to finish with `--no-preempt` | finishes, later calls in the same reply are skipped | before the next model call |
| Interrupt | Esc | cut | killed, partial output returned to the model | nothing is sent unless steers are pending |
| Redirect | `/now text` | cut | killed | immediately, as the next message |
| Follow-up | `/queue text` | finishes | finishes | after the turn ends, as a new turn |

The timeline below plays the four gestures against one task. The model has emitted two tool calls, the shell tool is running, and the message arrives at the same moment in every case.

```embed
type: iframe
src: embeds/steer-timeline/index.html
height: 560
title: One task, four ways to interrupt it
```

A steer adds information and keeps the work going. The agent loses nothing it has already done. An interrupt only stops work, and it is the right gesture when the agent is about to do something destructive and the user has not decided what to say yet. A redirect combines the two for the case where the user knows the current approach is wrong and also knows what to do instead. It stops the stream and the tool and delivers the new message in the same step. Codex has the same combination behind Esc: it interrupts the turn and then merges all pending steers into one new turn.

The interrupt returns pending steers to the loop instead of dropping them, so the typical sequence is to type a correction, then press Esc to make it land now. That mirrors the Codex footer hint "press esc to interrupt and send immediately".

There is a fourth variant that I did not implement. A redirect can also rewind the history to the point before the aborted turn and discard its work. That makes sense when the work was wrong and its context would mislead the model. It costs more because the prefix after the rewind point is no longer in the cache, which the next section explains.

Preempting the stream on a steer is a policy choice, and the prototype exposes it as a flag. With preemption on, a steer typed during a long answer cuts it within one token and the model sees the correction almost at once. With it off, the steer waits for the stream to finish. Waiting is gentler, and it keeps a half-built tool call intact. For a model writing a long explanation, preemption saves the rest of the explanation. For a reply that is mostly tool arguments, the stream is short and the two policies differ little (an assumption I did not measure). Codex ships a comparable option under the name `instant_interrupt` and, per the comparison cited earlier, it lets already started tools finish and loses tool calls the model had not yet emitted.

## What a steer costs

Appending a message to the history changes the prompt. Without a cache, the next request evaluates every token from the beginning, and long agent sessions have prompts of many thousands of tokens. With llama-server's prompt cache, the server keeps the tokens of the last request in the slot, finds the longest common prefix with the new prompt, and evaluates only what follows. The latency of a steer is roughly

$$L_{\text{steer}} \approx t_{\text{wait}} + \frac{\Delta}{r_p}$$

where $t_{\text{wait}}$ is the time until the steer is delivered (zero when the stream is cut, the remaining tool time when the steer waits for a tool), $\Delta = n_{\text{total}} - n_{\text{shared}}$ is the number of tokens after the first difference, and $r_p$ is the prefill rate in tokens per second. Decoding the first token of the reply adds a small constant. Without the cache, $\Delta = n_{\text{total}}$.

The three ways of inserting a message differ in how large $\Delta$ is.

![Token sequences for three ways of changing a conversation, with the reused part in green and the evaluated part in red](media/steerable-local-agents/cache-reuse.svg)

Figure: Token sequences for three ways of changing a conversation, with the reused part in green and the evaluated part in red

Appending at a tool boundary evaluates the tool result and the steer, and the tool result would have had to be evaluated anyway. Cutting a stream and replaying the partial reply keeps the partial reply in the history. It is part of the cached prefix, because the slot generated it. The replay differs from what the server holds only at the end of the assistant message, where the chat template adds an end-of-turn token that the model never produced. Editing something earlier in the history invalidates everything after the edit point, even though the text after it is unchanged. Compacting old tool output, trimming a long file listing and rewriting the original task are all edits of this kind.

I measured the first two cases against a real llama-server. The setup was build b12904, the prebuilt CPU binary, with Qwen2.5-1.5B-Instruct at Q4_K_M and a 2,700-token conversation. The numbers come from `probe_llama.py`, and the raw output is in the `results/` folder alongside this post in `tech-blogs`. The CPU is shared with other jobs, so absolute times are noisy.

| Request (token counts from the first run) | `cache_n` | `prompt_n` | `prompt_ms` |
|---|---|---|---|
| Same conversation with a steer appended, `cache_prompt: true` | 2,698 | 16 | 134 in the first run, 1,020 to 3,039 in three later runs |
| The same request with `cache_prompt: false` | 0 | 2,714 | 6,751 in the first run, 6,670 to 7,174 later |
| Replay after cutting a stream at 25 chunks, partial reply plus a steer | 2,701 | 18 | 136 to 162 across four runs |

The cache works as described. A steer that adds 16 tokens evaluates 16 tokens, and an uncached request of the same conversation evaluates 2,714 at a prefill rate of about 400 tokens per second on this machine. By the formula, 16 tokens should take about 0.04 seconds. The replay measurements are consistent with that, since they stay between 0.14 and 0.16 seconds in all four runs. The steer-appended case varied from 0.13 to 3 seconds across runs, always well below the uncached 6.7 seconds. I did not find out why it varied. Other processes were using the CPU during these runs, and I did not control for that.

In the three runs where the first request had a fresh prefix, it took 23 to 25 seconds, much more than the 6.7 seconds of the later uncached request of the same length. I have no explanation for that either, and I leave it out of the comparison.

The formula and the screenshots also explain a practical rule. The agent should treat the history as append-only while a session runs. Pin the slot with `id_slot`, so the next request finds its cache. Do not rewrite earlier messages to tidy them. If the context gets so full that something has to be dropped, do it once, at a boundary, and expect one slow request afterwards.

## Cancelling tools

A model stream can be cancelled safely at any token. A tool can have side effects, and cancellation has to say what happened. The prototype's shell tool starts the command in its own session and kills the whole process group on cancel. Killing only the shell would leave a `sleep` or a compiler running after the agent has moved on. The test `test_toolbox_shell_cancel_kills_the_process_group` starts `echo started; sleep 31.337`, cancels it and then checks with `pgrep` that no `sleep 31.337` remains.

```python
except asyncio.CancelledError:
    os.killpg(proc.pid, signal.SIGKILL)   # the shell and everything it started
    await proc.wait()
    raise
```

Each tool writes its output into a `Progress` object owned by the caller. When a tool is cancelled, the loop builds the tool message from that object: "Cancelled by the user while running. Output so far:" followed by whatever was captured. This tells the model that the command did not finish. Without it, the model sees nothing, or a plain error, and tends to assume the command ran to completion.

The calls that were never started also need messages. The pairing rule from earlier applies to every call in the reply, so each skipped call gets a result. For an interrupt the text is "Not run: the user interrupted the task." For a steer it is "Not run: the user sent a new message before this call started. Re-issue it if it is still needed." Whether a skipped call should have been skipped depends on the calls. Skipping is the conservative choice for a steer, since the user's new instruction may make the call pointless or harmful. For read-only calls, running them would have been free.

The prototype runs the calls of one reply one after another. Parallel execution would need one cancellation scope per call, and the skip logic would have to decide among calls already in flight.

## Where steering goes wrong

**A steer in the middle of a tool call.** The tool finishes, and its result enters the history before the steer. The model reads the result and then the steer, and the result may describe a state the steer was meant to prevent. If the build was about to deploy and the user said "use staging", the deploy ran with production settings. Letting the tool finish is safe for reads and risky for writes. A stricter design would classify tools as safe to finish or not, and cancel the second kind when a steer arrives. The prototype does not make that distinction, and Esc is the escape hatch.

**Conflicting instructions.** A steer often contradicts the plan that the model has already announced in its own earlier messages. The model then has two instructions in its history and has to choose. The prototype does two things to help. The system prompt says that the latest user message overrides earlier plans. And a steer is wrapped in a short framing line: "The user sent this while you were working. It overrides earlier plans where they conflict." I chose the framing text myself and did not test whether it helps. What the stub tests prove is delivery: the message arrives in the right place, with the right pairing. Whether the model obeys is a property of the model.

**Small models.** The real-model runs show this directly. They are single runs with a 1.5B model, so they show what can happen, not how often. In the first run the system prompt did not say that paths are relative, and the model called `list_dir` with `/path/to/project`, an invented path. It repeated that after the steer. I added a sentence about paths to the system prompt and the next run went through. The steer was delivered at the boundary, and the second request reused 391 of its 482 prompt tokens. The first reply had asked for two calls, `list_dir` and `read_file` on the README. The steer arrived during `list_dir`, so the README read was skipped. The model read `todo.txt` as the steer asked, and then answered "The project is a software development project" without ever having read the README. It ignored the "Re-issue it if it is still needed" note. In a third run I sent a steer after the first streamed token of a long essay. The steer said to stop and answer in one sentence, and the model replied "I apologize, but I cannot generate an essay about photo renaming tools as instructed." The cut left the history with an assistant message that consisted of the single word "I", and the model took the steer as a conflict.

The skipped-call problem has a design response. Instead of telling the model to re-issue the call, the loop could carry skipped calls over and run them after the steer unless the next reply cancels them. That moves the decision from the model to the loop, which suits small models. It also means executing calls the user's steer may have made pointless. I did not build it.

**Context growth.** Each steer adds a framing line, the text, and often another round of tool calls. Tool outputs are the larger share. The prototype clips each tool result to 4,000 characters and leaves the rest alone. A real agent needs compaction, and compaction is an edit of earlier history, which loses the cache after the edit point as shown above. The costs add up in a particular way with steering. A user who steers often produces many short assistant turns, each of which adds a few hundred tokens. If the context limit of the slot is reached during a replay, the server has to make room, and the cache benefit is gone for that request. The sensible policy is to compact at a boundary, when no steer is pending, and to tell the user about it.

**Cancelling during prompt processing.** A client disconnect stops generation almost at once, but a long prompt evaluation behaves differently. With the default batch settings, the log showed `srv stop: cancel task` immediately, but the slot was released only after the batch in flight had finished. The release lines read `n_tokens = 2053` in two runs and `4101` in one, a little over one and two 2,048-token batches. The slot was idle 4.6, 6.9 and 9.7 seconds after the cancel, and other jobs were loading the CPU, which stretches those times. With `-b 512 -ub 512` the one run I did showed release at `n_tokens = 1029` and an idle slot 1.8 seconds after the cancel. The server finishes the batch it is working on, and sometimes the next one. Smaller batches make cancellation finer. They may slow prefill, and I did not measure that carefully. This matters for steering because a cut that arrives during prefill, for example right after a large tool result, does not take effect for several seconds on slow hardware. The agent state is correct during that time, but the server is still busy, and the next request queues behind it.

## Running the prototype

The code lives alongside this post in the `tech-blogs` folder. The layout is `steer/agent.py` for the loop, `steer/llm.py` for the streaming client, `steer/tools.py`, `steer/tui.py`, and `stub_server.py` for the scripted server.

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt

llama-server -m your-model.gguf --jinja -c 8192 -np 1 --port 8080
python -m steer.tui --url http://127.0.0.1:8080/v1 --workdir ~/some/sandbox
```

The shell tool is not sandboxed, so give it a directory you can afford to lose. With no model at hand, `python stub_server.py --tps 12 --sleep 8` starts a stub that streams a fixed script. A "model" built from a fixed policy is enough to see the input box staying live, the pending line, the skipped call and the steer landing.

What I tested:

- 12 agent tests and 2 TUI tests, all against the stub server, passing on repeated runs. They cover the baseline loop, a steer during a tool call, a steer during streaming with cache reuse, a steer with preemption off, a steer during the final answer, interrupt, redirect, queue, two submits in one tick, cancellation during simulated prefill, tool error handling and process-group kill. The TUI tests use Textual's pilot to type into the input box while the agent works, and press Esc.
- The stub simulates a prompt cache with one slot and reports `cache_n` and `prompt_n`. Its token counts are word counts, so it checks the logic and says nothing about real cache sizes.
- `probe_llama.py` and `demo_headless.py` against a real llama-server (build b12904, Qwen2.5-1.5B-Instruct Q4_K_M, CPU only). The numbers above come from these.

What I did not test: any GPU, including a 3070. A model that is good at tool calling. The TUI against a real server, since only the headless driver ran against one. Parallel tool calls. Sessions long enough to reach the context limit. Windows.
