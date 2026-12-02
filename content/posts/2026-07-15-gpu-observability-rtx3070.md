---
title: "Observing a Single RTX 3070: What to Measure, How to Collect It, and How to Read the Dashboard"
subtitle: "A llama-server instance on an RTX 3070 can generate 55 tokens per second in the morning and 38 in the afternoon, while nvidia-smi shows 99% utilization both times."
description: "What to measure on a single GeForce GPU, how to collect it, and how to design a dashboard that shows each reading against its ceiling."
date: 2026-09-22
tags: [observability, gpu, monitoring, local-ai]
---

Suppose a llama-server instance running a 4-bit 8B model on an RTX 3070 generates 55 tokens per second in the morning and 38 in the afternoon. `nvidia-smi` shows 99% utilization both times. Nothing crashed, no log line complains, and the GPU looks busy. The slowdown could come from heat, a lower power limit, a longer context, memory spilling out of VRAM, a PCIe link that trained at a lower speed, or another process that started using the card. Each of these leaves a different trace, and most of the traces are only visible if something recorded them.

A single consumer GPU on a desk is a smaller monitoring problem than a fleet, and a stranger one. No scheduler tells you who owns the card. The desktop shares VRAM with your workload. Several sensors that datacenter cards expose are missing, and some of the best tooling refuses to run. The setup described here aims to answer the afternoon question in under a minute. It does that by putting every reading next to the ceiling that bounds it, and an application-level speed next to all of them.

## What the card can report and what it hides

The RTX 3070 is a GA104 chip with 46 enabled streaming multiprocessors (SMs), 5,888 CUDA cores, and 8 GB of GDDR6 on a 256-bit bus. The rated board power is 220 W and the interface is PCIe 4.0 x16. It has one seventh-generation NVENC encoder and one fifth-generation NVDEC decoder. Several of the ceilings on the dashboard come from these figures.

The memory bandwidth ceiling follows from the bus width and the data rate:

$$B_{\text{peak}} = \frac{256\ \text{bits}}{8} \times 14\ \text{Gbit/s per pin} = 448\ \text{GB/s}$$

The card also has gaps, and it helps to know them before building anything.

- **ECC is absent.** `nvidia-smi -q` on Ampere GeForce cards prints `N/A` for ECC mode and every ECC counter. There is no stream of corrected memory errors to watch.
- **Memory temperature is not exposed.** The same output prints `Memory Current Temp : N/A`. Community tools such as `gddr6` read an undocumented register to recover the GDDR6 junction temperature on Linux. One of them lists the 3070 as supported and another lists it as not working, and both warn that they are experimental and need `/dev/mem` access. On Windows, HWiNFO shows a memory junction value, and NVIDIA staff have described such readings as coming from an unofficial method.
- **The DCGM profiling metrics are unavailable.** DCGM is NVIDIA's datacenter monitoring stack. Its `DCGM_FI_PROF_*` family includes SM activity, SM occupancy, tensor pipe activity and DRAM activity. NVIDIA's maintainers have answered several GitHub issues by saying these need datacenter-grade hardware, and one reporter on an RTX 3090 saw the profiling module fail to load. The 3070 shares the architecture, so I expect the same result. This is an inference, since I had no 3070 to test.
- **NVML's own SM occupancy metric needs Hopper.** The NVML GPM interface, which has `SM_OCCUPANCY` and `DRAM_BW_UTIL`, is documented for Hopper and newer GPUs.

The consequence is that two numbers people often want, true SM occupancy and true DRAM bandwidth, cannot be sampled continuously on this card. Both can be measured during a profiling session, which comes up in the last section. The dashboard uses proxies for them the rest of the time.

## GPU busy is a time fraction

The field everyone looks at first is `utilization.gpu`. NVML defines it as the percentage of the last sample period during which one or more kernels was executing. The sample period is somewhere between a sixth of a second and one second depending on the product. The definition says nothing about how many SMs were running.

![Two workloads on a 46-SM GPU. A small kernel on 2 SMs for the whole period reads 100%. Kernels on all SMs for half the period read 50%.](media/gpu-observability-rtx3070/gpu-busy-vs-sm-activity.svg)

Figure: Two workloads on a 46-SM GPU. A small kernel on 2 SMs for the whole period reads 100%. Kernels on all SMs for half the period read 50%.

In the figure, workload A keeps two SMs busy for the whole period and reports 100. Workload B spreads kernels over all 46 SMs for half the period and reports 50. If $t_i$ is the time SM $i$ had work and $T$ is the period, the quantity that tracks throughput is closer to

$$A_{\text{SM}} = \frac{1}{46\,T}\sum_{i=1}^{46} t_i$$

which gives 4.3% for A and 50% for B. The figures are constructed to show the definition and do not come from a measurement.

`utilization.memory` has a similar blind spot. It reports the share of time during which device memory was being read or written. It says nothing about the bandwidth in use or the capacity allocated. A decode loop that saturates the memory bus and a loop that touches memory briefly in every millisecond can show similar numbers.

Occupancy is a third quantity. It is the ratio of resident warps to the maximum the SMs can hold, which is 48 warps per SM on the compute capability 8.6 of this chip. A kernel can occupy all SMs and still run at low occupancy because of register or shared memory pressure. Only a profiler reports it on a GeForce card.

For monitoring, `utilization.gpu` is useful as a presence signal. It tells you whether work is flowing at all. Whether the work is efficient has to come from the other signals: power draw relative to the limit, clocks, and above all an application-level rate such as tokens per second.

## Memory capacity, bandwidth and the bus

Three different things share the word memory, and each fails differently.

**Capacity.** NVML reports total, used and free bytes for the whole device, plus a reserved amount the driver keeps for itself. Used memory includes the desktop compositor and browser. On a machine where the 3070 also drives a display, a few hundred megabytes belong to other clients before the model loads. The per-process breakdown from NVML covers compute and graphics contexts. On Windows, WDDM does not give NVML per-process memory, and the exporter documents that these series are absent there.

On Linux, a regular CUDA allocation fails when VRAM runs out, and llama.cpp decides at launch how many layers go to the GPU (`-ngl`). Windows behaves differently. Since driver 536.40, NVIDIA's driver can place CUDA allocations in shared system memory when VRAM runs short, and NVIDIA publishes a control panel setting called *CUDA - Sysmem Fallback Policy* to turn this off for an application. The fallback keeps the program running and makes it slow. The visible evidence is a throughput drop with VRAM pinned near 100% and PCIe traffic that was absent before.

Because allocation tends to grow in steps (a KV cache that expands with context, a second model loaded alongside), the trend is more useful than the level. A linear extrapolation over the last quarter hour catches most slow leaks:

```promql
predict_linear(nvidia_smi_memory_used_bytes[15m], 900) > nvidia_smi_memory_total_bytes
```

**Bandwidth.** Token generation reads the model weights once per token. At a batch size of one, the arithmetic per byte is low, so the memory bus sets the speed limit. If $S$ is the number of bytes read for each generated token, the ceiling is

$$r_{\max} = \frac{B_{\text{peak}}}{S}$$

An 8B-parameter model at 4-bit quantization occupies roughly 4.9 GB (an assumption, so check your GGUF file size). That gives $448 / 4.9 \approx 91$ tokens per second as a hard upper bound at empty context. Real servers land below it. How far below is what the dashboard should show, and since tokens per second is available from the server, the weight traffic can be computed from it:

$$f = \frac{r \cdot S}{B_{\text{peak}}}$$

At 55 tokens per second and $S = 4.9$ GB, $f = 0.60$. The value is a floor on bandwidth use, because it counts weights only.

The cache reads add to $S$ as the conversation grows. For a model shaped like Llama 3 8B (32 layers, 8 key-value heads, head dimension 128, fp16 cache, which I am assuming for this example), each token of context stores $2 \times 32 \times 8 \times 128 \times 2 = 131{,}072$ bytes. At 8,192 tokens of context the cache is 1.07 GB, each generated token reads about 6.0 GB, and the ceiling falls to $448/6.0 \approx 75$ tokens per second. A model can lose nearly a fifth of its speed this way with nothing wrong in the hardware, so the dashboard needs a context-length signal next to tokens per second. llama-server reports the high-water mark of context (`llamacpp:n_tokens_max`) when started with `--metrics`.

One more bandwidth effect has no sensor. Ampere GPUs added Error Detection and Replay to the memory subsystem. When a transfer fails its CRC check, the controller retries it. Tom's Hardware describes this for GA10x, and the GA102 whitepaper covers it in the context of GDDR6X. I am assuming it applies to the 3070's GDDR6 as well. If so, an unstable memory overclock does not crash. It lowers throughput, and the retries never show up as an error counter. If you tune the memory clock, tokens per second at a fixed workload is the only instrument you have, and a rise in memory clock that produces a fall in tokens per second means the retries have started.

**The bus.** PCIe 4.0 runs at 16 GT/s per lane with 128b/130b encoding:

$$16 \times 16 \times \tfrac{128}{130} \div 8 \approx 31.5\ \text{GB/s per direction}$$

PCIe 3.0 x16 gives half of that, and so does PCIe 4.0 x8. With the model resident in VRAM, decode generates little bus traffic and a narrow link costs only load time. Traffic during decode means something crosses the bus every token, as in the Windows fallback case above. NVML reads PCIe throughput from a byte counter over a 20 ms window, so each reading is a short sample, which has consequences for scrape intervals discussed below.

Link generation and width are separate readings that deserve their own alert. Cards drop to a lower generation at idle to save power, so a low reading at idle is normal. A low reading under load points to a poorly seated card, a riser, or a slot that shares lanes with an M.2 drive.

## Clocks, power and the throttle reasons

GPU Boost raises clocks until something stops it. On a card doing sustained compute that something is usually the power limit, and sometimes the temperature. NVML reports which limiter is active as a bitmask, and this is the most useful single reading for explaining a throughput change.

| Bit | Reason | What it means on a 3070 |
|---|---|---|
| `0x001` | GPU idle | Nothing is running. Not a problem. |
| `0x002` | Applications clocks setting | Clocks were pinned by a user setting. |
| `0x004` | SW power cap | Clocks were reduced to stay under the power limit. Expected under load. |
| `0x008` | HW slowdown | Hardware cut core clocks by half or more. Causes include temperature, an external power brake or fast-trigger power protection. The header also notes it may appear during P-state transitions. |
| `0x020` | SW thermal slowdown | Driver is holding clocks down to stay under the GPU or memory maximum operating temperature. |
| `0x040` | HW thermal slowdown | Hardware thermal protection engaged. |
| `0x080` | HW power brake | An external power brake signal was asserted, for example by the power supply. |
| `0x100` | Display clock setting | Clocks limited by the display configuration. |
| `0x200` / `0x400` | Board limit / reliability | Newer policy bits in the NVML header. |

The values are from `nvml.h`. A power cap lane that is lit during a long generation is normal and tells you the card is converting every allowed watt into clocks. The two lanes that deserve attention are the thermal ones and the power brake, because they indicate a cooling or power delivery problem. The power cap is the driver working as designed.

Reading the bitmask only tells you the state at the instant of the sample. Recent drivers also export cumulative counters for several reasons (`clocks_event_reasons_counters.sw_power_cap` and the thermal and brake equivalents), which count seconds spent throttled. These are better for dashboards, because `rate()` over them gives the fraction of wall-clock time spent under each limiter, regardless of how often you scrape.

Names changed in driver 535. Older drivers call the same fields `clocks_throttle_reasons`. Run `nvidia-smi --help-query-gpu` on your machine to see which spelling you have, and expect the exporter metric names to follow it.

**Power.** On Ampere chips other than GA100, NVML's power reading is an average over the last second and covers the board, including memory. The enforced limit is separate and can be changed with `nvidia-smi -pl <watts>`. Putting the limit on the same panel as the draw makes a changed limit obvious, which is the first thing to check when clocks are lower but temperatures are fine.

Power also converts directly into running cost. If the board draws 180 W while generating 55 tokens per second, each token costs

$$E_{\text{tok}} = \frac{P}{r} = \frac{180}{55} \approx 3.3\ \text{J} \quad\Rightarrow\quad \frac{3.3 \times 10^{6}\ \text{J}}{3.6 \times 10^{6}\ \text{J/kWh}} \approx 0.9\ \text{kWh per million tokens}$$

The numbers here are illustrative, since I did not run a 3070. The dashboard's joules-per-token panel is how you would find your real value, and how you would test whether a lower power limit changes it.

**Temperature and fan.** NVML reports a core temperature, plus thresholds for slowdown, shutdown and the maximum operating temperature. NVIDIA lists 93 °C as the maximum GPU temperature for the Founders Edition. A published `nvidia-smi -q` from a 3070 Ti laptop GPU shows the T.Limit margin and both memory temperature fields as `N/A`. A hotspot reading (`NVML_TEMPERATURE_GPU_MAX`) exists in the API, and the `nvidia-smi` manual says it is not supported on all devices. I could not confirm whether the 3070 provides it. The practical consequence is that the core temperature can look comfortable while the memory runs hot, and the throttle lanes become the more honest indicator. The driver does take memory temperature into account in the software thermal slowdown, as the `nvml.h` description states.

The fan reading is the percentage the driver intends the fan to run at, and a blocked fan still reports its target. The exporter documents an RPM series as well, which a card may or may not populate.

## Video engines, processes and errors

The encoder and decoder have their own utilization readings. They matter when the 3070 also serves a game stream or a transcode alongside inference, because NVENC and NVDEC are separate silicon from the SMs and rarely compete with them directly. A busy encoder with a stalled model points to contention for memory bandwidth or power.

Per-process attribution answers the question "who is on my GPU". NVML lists compute and graphics processes with their VRAM use, and `nvidia-smi pmon` adds per-process SM, memory, encoder and decoder utilization. The NVIDIA documentation lists `pmon` and `dmon` as supported on limited GeForce products under bare-metal 64-bit Linux, so treat their absence on Windows as expected.

The driver also reports hardware and software faults as numbered Xid events. They go to the kernel log (`journalctl -k | grep -i xid`) and, on Linux, to NVML event subscribers. The exporter's documentation separates the codes into those that call for action, such as 79 (the GPU fell off the bus), and application faults such as 13, 31 and 43 that rarely need an operator. Alerting on every code produces noise. On a GeForce card, Xid events and PCIe replay counters are the nearest thing to an error stream, since there is no ECC. The exporter's PCIe replay metric counts link-level retransmissions, and a steadily climbing value can point to a signal integrity problem in the slot or riser.

## Collecting the numbers

Four tools cover almost everything, in increasing order of setup cost.

**nvidia-smi** is the baseline. Its query mode prints chosen fields as CSV:

```bash
nvidia-smi \
  --query-gpu=timestamp,utilization.gpu,utilization.memory,clocks.sm,clocks.mem,\
power.draw,power.limit,temperature.gpu,fan.speed,memory.used,memory.total,\
pcie.link.gen.current,pcie.link.width.current,clocks_event_reasons.active \
  --format=csv -l 1
```

`dmon` gives a compact rolling table, with metric groups selected by letter: `p` for power and temperature, `u` for utilization, `c` for clocks, `v` for power and thermal violations, `m` for framebuffer memory and `t` for PCIe throughput.

```bash
nvidia-smi dmon -s pucvmt -d 1 -o T
nvidia-smi pmon -s um -d 1
```

**NVML directly** is what every other tool is built on. The Python bindings (`pip install nvidia-ml-py`) make a one-second sampler about eighty lines long. `gpu_probe.py`, kept in the `tech-blogs` folder alongside this post, prints one row per second containing utilization, clocks, power, temperature, fan, VRAM, link state, PCIe throughput, encoder and decoder load, and the decoded throttle reasons. The decoding itself is a dictionary of bit values:

```python
REASONS = {
    0x001: "idle", 0x002: "app_clocks", 0x004: "sw_power_cap",
    0x008: "hw_slowdown", 0x010: "sync_boost", 0x020: "sw_thermal",
    0x040: "hw_thermal", 0x080: "hw_power_brake", 0x100: "display_clk",
    0x200: "board_limit", 0x400: "reliability",
}

def decode(mask):
    names = [n for bit, n in REASONS.items() if mask & bit]
    return "+".join(names) if names else "none"
```

Keep the probe open in a terminal while reproducing a slowdown. Its cost is negligible, and it shows the correlation between a throttle bit and a change in clocks directly.

**DCGM and dcgm-exporter** are the standard answer for NVIDIA GPUs in Kubernetes. On a GeForce card the device-level fields work and the profiling family does not. A report from an RTX 3090 shows `dcgmi modules -l` listing the Profiling module as "Failed to load" while other metrics appeared normally. The exporter would add a container and a daemon to deliver a subset of what NVML already gives, so I did not use it here.

**nvidia_gpu_exporter** by Utku Özdemir is a Prometheus exporter that reads NVML in-process (version 2.0.0, released on 19 November 2026) or falls back to parsing `nvidia-smi`. It exports `nvidia_smi_*` series covering everything above that the card supports, including per-process memory and utilization, PCIe throughput, throttle reasons with their cumulative counters, and Xid events. Its documentation describes consumer GeForce cards and gaming rigs as an intended use. Its capture of an RTX 2080 SUPER under load contains the memory, power, clock, throttle, PCIe link and encoder series and has no memory temperature, which matches the gaps listed earlier.

### Sampling rates and what they cost

Different readings have different natural time scales, and a scrape interval that suits one will distort another.

- Power is a one-second average, so scraping faster than once per second adds no information.
- Utilization is computed over a sample period between a sixth of a second and a second.
- PCIe throughput is a 20 ms window. A scrape every 5 seconds sees 0.4% of the traffic, and a burst of weight transfers between scrapes is invisible. The exporter adds roughly 40 ms per collection per GPU for this reading, because it samples transmit and receive in separate windows, so it is switched off by default on this class of GPU and enabled with `--collect.pcie-throughput`. Running collection in the background (`--collect.interval`) keeps that cost off the scrape path.

The more important distinction is between gauges and cumulative counters. A gauge such as temperature or instantaneous power is a sample, and everything that happened between samples is lost. A counter such as the throttle seconds, total energy (where the driver provides it), `llamacpp:tokens_predicted_total` or the PCIe replay count accumulates. `rate()` over a counter is exact over the window no matter how coarse the scrape interval is. When a signal is available in both forms, the dashboard should be built on the counter and the gauge used only for display. The recording rules in this post use throttle seconds and token counters for that reason.

A five-second scrape interval for the GPU is a reasonable default. At that rate a 90-day retention takes a few hundred megabytes for the hundred or so series this exporter produces for one card. That figure is an estimate from typical Prometheus storage of about one to two bytes per sample, not a measurement.

### How the pieces connect

```mermaid
flowchart LR
  subgraph host["Host machine"]
    gpu["RTX 3070 and driver"]
    llama["llama-server with metrics on :8080"]
  end
  subgraph stack["Docker Compose"]
    exp["nvidia_gpu_exporter :9835"]
    node["node_exporter :9100"]
    prom["Prometheus: scrape, rules, alerts"]
    graf["Grafana: dashboard"]
  end
  gpu -->|NVML| exp
  exp -->|"scrape every 5 s"| prom
  llama -->|"scrape every 5 s"| prom
  node -->|"scrape every 15 s"| prom
  prom -->|PromQL| graf
```

The GPU exporter, the inference server and the host exporter are three scrape targets with no knowledge of each other. Prometheus is where they meet, and the recording rules are where a tokens-per-second figure gets divided by a power figure.

## A minimal setup

The files below live in the `setup/` folder alongside this post in `tech-blogs`. The compose file starts the exporter, node_exporter, Prometheus and Grafana, and provisions the datasource and dashboard.

```yaml
services:
  gpu-exporter:
    image: utkuozdemir/nvidia_gpu_exporter:2.0.0
    restart: unless-stopped
    pid: host
    environment:
      NVIDIA_DRIVER_CAPABILITIES: utility
    deploy:
      resources:
        reservations:
          devices:
            - driver: nvidia
              count: all
              capabilities: [gpu, utility]
    command:
      - --collect.interval=5s
      - --collect.compute-apps
      - --collect.pcie-throughput
    ports: ["127.0.0.1:9835:9835"]

  node-exporter:
    image: prom/node-exporter:v1.13.1
    pid: host
    command: ["--path.rootfs=/host"]
    volumes: ["/:/host:ro,rslave"]

  prometheus:
    image: prom/prometheus:v3.16.0
    extra_hosts: ["host.docker.internal:host-gateway"]
    volumes:
      - ./prometheus.yml:/etc/prometheus/prometheus.yml:ro
      - ./gpu-rules.yml:/etc/prometheus/gpu-rules.yml:ro
      - prom-data:/prometheus
    ports: ["127.0.0.1:9090:9090"]

  grafana:
    image: grafana/grafana:13.3.2
    volumes:
      - ./grafana-datasource.yml:/etc/grafana/provisioning/datasources/prometheus.yml:ro
      - ./grafana-dashboards.yml:/etc/grafana/provisioning/dashboards/dashboards.yml:ro
      - ./rtx3070-dashboard.json:/etc/grafana/dashboards/rtx3070.json:ro
      - grafana-data:/var/lib/grafana
    ports: ["127.0.0.1:3000:3000"]

volumes: {prom-data: {}, grafana-data: {}}
```

This excerpt drops some options, and the full file is `docker-compose.yml` in that same `setup/` folder. The scrape configuration gives the GPU and the inference server a five-second interval:

```yaml
scrape_configs:
  - job_name: gpu
    scrape_interval: 5s
    static_configs: [{targets: ["gpu-exporter:9835"]}]
  - job_name: host
    static_configs: [{targets: ["node-exporter:9100"]}]
  - job_name: llama
    scrape_interval: 5s
    static_configs: [{targets: ["host.docker.internal:8080"]}]
```

llama-server needs `--metrics` to expose its Prometheus endpoint, and it has to listen on an address the container can reach. The default is loopback only, so bind it to the Docker bridge address or to all interfaces behind a firewall rule:

```bash
llama-server -m model.gguf -ngl 99 -c 8192 --metrics --host 0.0.0.0 --port 8080
```

The server's metrics include `llamacpp:tokens_predicted_total`, `llamacpp:tokens_predicted_seconds_total`, `llamacpp:prompt_tokens_total`, `llamacpp:prompt_seconds_total`, `llamacpp:requests_processing`, `llamacpp:requests_deferred` and `llamacpp:n_tokens_max`. Its built-in `predicted_tokens_seconds` gauge is an average, so the recording rules compute a windowed rate from the two counters instead. Dividing tokens by generation seconds keeps idle gaps from diluting the figure:

```yaml
- record: llm:decode_tokens_per_second
  expr: |
    rate(llamacpp:tokens_predicted_total[1m])
    / rate(llamacpp:tokens_predicted_seconds_total[1m])

# EDIT: weight size of the model you serve; 4.9e9 is a placeholder.
- record: llm:model_weight_bytes
  expr: vector(4.9e9)

- record: llm:decode_bandwidth_fraction
  expr: llm:decode_tokens_per_second * on() llm:model_weight_bytes / 448e9

- record: llm:joules_per_token
  expr: nvidia_smi_power_draw_watts / on() llm:decode_tokens_per_second
```

### What was tested

I had no GPU on the machine that produced this post, so none of this ran against a real 3070. What I did run: the exporter's built-in demo backend (replaying a recorded RTX 4080 SUPER capture, since a 3070 capture was not available), a stand-in server publishing llama-server metric names with synthetic counters, node_exporter, Prometheus 3.16.0 and Grafana 13.3.2. `promtool` accepted the configuration and the rules, every recording rule evaluated, every query in the dashboard returned data, and Grafana provisioned the dashboard without errors. The compose file was not run, because Docker was not available either, and the NVIDIA runtime stanza follows the documented syntax. Metric names are from the exporter's documentation and its captures. A real 3070 may omit some of them, depending on driver version.

## Designing the dashboard

### Start from the questions

A dashboard that lists every available metric answers none of the questions that made you open it. A short list of questions works better, and each question gets a row:

1. Is the GPU working, and is the work getting done at the expected speed?
2. If it is slow, which limiter is responsible?
3. Is memory or the bus the constraint?
4. Is the host or the server the constraint?
5. Is the hardware healthy, and what does the work cost?

![Wireframe of the dashboard rows, from the status strip at the top to health and cost at the bottom.](media/gpu-observability-rtx3070/dashboard-layout.svg)

Figure: Wireframe of the dashboard rows, from the status strip at the top to health and cost at the bottom.

The rows run from the cheapest glance to the deepest investigation. A status strip of six tiles (generation speed, GPU busy, power against limit, core temperature, VRAM allocated and hardware slowdown) answers the first question without scrolling. If all six look ordinary, you can close the tab. Everything below the strip is for the days when they do not.

### Golden signals for one GPU

The four golden signals from site reliability practice (latency, traffic, errors, saturation) translate to a GPU with some effort, and Brendan Gregg's USE method (utilization, saturation, errors) maps almost the same way.

| Signal | On this card | Source |
|---|---|---|
| Traffic | Tokens per second, or frames per second for a game | llama-server counters, or a frame-time tool such as PresentMon or MangoHud |
| Latency | Time to first token and time per token | The server's own metrics and logs |
| Saturation | Power at the limit, a lit throttle lane, VRAM near full, memory bandwidth floor near 1 | NVML and the derived rules |
| Errors | Xid events, PCIe replays, hardware slowdown, allocation failures | NVML events, kernel log, server logs |
| Utilization | GPU busy and clocks relative to maximum | NVML |

Traffic and latency come from the application and are the signals the user feels, so they sit at the top. Everything NVML provides is explanatory. A GPU metric with no application signal beside it can say that something changed and gives no way to tell whether the change mattered.

### Show every reading against its ceiling

A temperature without the slowdown threshold is a number. A power draw without the limit is a number. Each panel in the layout draws the limit beside the reading as a dashed line: power against the enforced limit, SM clock against the maximum clock, temperature against the slowdown threshold, VRAM against the total. A changed limit then shows up as a moving dashed line, and the distance to a ceiling can be read at a glance. Most ceilings come from the exporter's own metrics, so they follow the card. The 448 GB/s figure in the bandwidth rule is typed in by hand.

The throttle reasons get a state timeline, one lane per reason, so that a thermal lane lighting up at 15:20 can be compared with a clock drop at 15:20 on the panel next to it. The panel definition is short:

```json
{
  "type": "state-timeline",
  "title": "What is limiting the clocks",
  "targets": [
    {"refId": "A", "expr": "nvidia_smi_clocks_event_reasons_sw_power_cap", "legendFormat": "power cap (sw)"},
    {"refId": "B", "expr": "nvidia_smi_clocks_event_reasons_sw_thermal_slowdown", "legendFormat": "thermal (sw)"},
    {"refId": "C", "expr": "nvidia_smi_clocks_event_reasons_hw_thermal_slowdown", "legendFormat": "thermal (hw)"},
    {"refId": "D", "expr": "nvidia_smi_clocks_event_reasons_hw_power_brake_slowdown", "legendFormat": "power brake (hw)"}
  ],
  "fieldConfig": {"defaults": {"mappings": [{"type": "value", "options": {
    "0": {"text": "off", "color": "green"},
    "1": {"text": "on",  "color": "red"}}}]}},
  "options": {"mergeValues": true, "showValue": "never", "rowHeight": 0.8}
}
```

The full dashboard has six rows and 22 panels. The screenshot below shows it with synthetic data: the exporter's demo mode, a stand-in llama-server, and the CPU and RAM of the machine I tested on. The values are not from a 3070.

![The provisioned dashboard rendered by Grafana 13.3.2 with synthetic data.](media/gpu-observability-rtx3070/dashboard-demo.png)

Figure: The provisioned dashboard rendered by Grafana 13.3.2 with synthetic data.

### Correlating with the host and the application

The GPU can be fast and the model slow when the CPU thread that launches kernels is saturated. The CPU panel plots the average and the busiest core, because one pinned core can limit a single-stream decode while the average stays low. RAM and swap appear because a model that is partly mapped from disk or a swapping desktop produces the same symptom as a GPU limiter. The server's queue length (`requests_processing` and `requests_deferred`) separates a slow card from a busy one: deferred requests with a healthy GPU point at server configuration.

### A triage order for the slow afternoon

The panels support a fixed order of checks. Each step looks at one row of the dashboard and either explains the change or hands over to the next.

```mermaid
flowchart TD
  start["Tokens per second below baseline"] --> a{"Hardware slowdown or thermal lane lit?"}
  a -->|yes| a1["Cooling or power delivery: check fan, airflow, PSU"]
  a -->|no| b{"Enforced power limit changed, or SM clock below max with temperature fine?"}
  b -->|yes| b1["Power cap policy: check nvidia-smi -pl and driver resets"]
  b -->|no| c{"VRAM near total, or PCIe traffic during decode?"}
  c -->|yes| c1["Memory spill: shrink context or model, disable sysmem fallback"]
  c -->|no| d{"Link width or generation low under load?"}
  d -->|yes| d1["Reseat the card, check slot sharing and riser"]
  d -->|no| e{"Another process using the GPU, or CPU core pinned?"}
  e -->|yes| e1["Contention: identify the process"]
  e -->|no| f["Workload changed: context length raises bytes read per token"]
```

The same causes can be written as expected signatures. These come from the mechanisms described above and I have not observed them on a 3070, so read them as predictions to check against your own card:

| Cause | SM clock | Power | Throttle lanes | Temperature | VRAM / PCIe | Tokens/s vs busy |
|---|---|---|---|---|---|---|
| Heat | Falls over minutes | Below limit | Thermal lit | At or near slowdown threshold | Unchanged | Falls, busy flat |
| Lower power limit | Lower, steady | Flat at the new limit | Power cap lit continuously | Normal | Unchanged | Falls, busy flat |
| Spill past VRAM | Normal | Lower than usual | None | Normal | VRAM near full, PCIe active | Falls sharply, busy high |
| Long context | Normal | Normal | Normal | Normal | VRAM up, no PCIe | Falls gradually |
| PCIe link degraded | Normal | Normal | None | Normal | Link width or generation low | Slower loads, decode mostly unchanged |
| Other process | Normal | Normal | None | Normal | Second entry in process list | Falls, busy high |

## Alerts for a workstation

A workstation has no on-call rota, so the aim is to be told about the few conditions that cause damage or invalidate a measurement and to leave the rest to the dashboard. The rules in `gpu-rules.yml`, in that same `setup/` folder, are:

| Alert | Condition | For | Reason |
|---|---|---|---|
| Exporter down | `up == 0` or last collection failed | 2 m | Every other panel is blind |
| Hardware slowdown | HW thermal or power brake lane lit | 1 m | The one-minute wait filters brief state transitions |
| Temperature near slowdown | Core temperature above the slowdown threshold minus 5 °C | 5 m | Threshold read from the card, margin is my assumption |
| VRAM nearly full | More than 95% allocated | 5 m | Assumption: leaves no room for cache growth |
| VRAM exhaustion predicted | `predict_linear` over 15 m crosses total, and above 80% | 5 m | Catches slow growth |
| PCIe link degraded under load | Width or generation below maximum while busy above 50% | 5 m | Idle downshift is normal |
| Xid | Reset-class codes in the last 5 minutes | none | Allowlist from the exporter's documentation |
| Throughput below baseline | Tokens/s under 70% of the 6 h median while busy | 10 m | Heuristic, assumes similar requests |

The thresholds marked as assumptions come from my reasoning and are not tuned to any machine. Run the dashboard for a week before trusting them, and look at the idle and loaded baselines of your own card. Prometheus evaluates the rules and Grafana can show their state, but neither sends a message. A notification path (Alertmanager, or Grafana's own alerting) is a separate step that this setup leaves out.

## Going deeper with Nsight

When the dashboard says the GPU is busy and the speed is poor, the next question concerns what the kernels do. Nsight Systems shows a timeline of kernel launches, memory copies and gaps on the CPU side. Nsight Compute profiles individual kernels, including achieved occupancy and DRAM throughput, the two quantities the continuous tools cannot report on this card.

```bash
nsys profile -o llama-decode --trace=cuda,nvtx ./llama-bench -m model.gguf -p 0 -n 64
ncu --set full --launch-count 20 ./llama-bench -m model.gguf -p 0 -n 32
```

On Linux, `ncu` reads GPU performance counters and the driver restricts them to administrators by default. The usual symptom is the error `ERR_NVGPUCTRPERM`. NVIDIA documents the fix as a driver module option, `NVreg_RestrictProfilingToAdminUsers=0`, set in a file under `/etc/modprobe.d/` followed by a reboot. Profiling slows the workload considerably, so it belongs to a reproduction run and not to the always-on setup.

A decode kernel profiled this way should show DRAM throughput close to the peak, which would confirm the bandwidth model above. I have not run it on this card, and the expectation comes from the arithmetic and not from a measurement.

## Sources

- NVML header `nvml.h` (clock event reasons, utilization, power, PCIe throughput, temperature and GPM definitions): <https://github.com/NVIDIA/go-nvml/blob/main/gen/nvml/nvml.h>
- `nvidia-smi` manual: <https://docs.nvidia.com/deploy/nvidia-smi/>
- nvidia_gpu_exporter README, METRICS.md, CONFIGURE.md and its recorded captures: <https://github.com/utkuozdemir/nvidia_gpu_exporter>
- DCGM profiling metrics on GeForce: <https://github.com/NVIDIA/dcgm-exporter/issues/152>, <https://github.com/NVIDIA/DCGM/issues/193>
- llama.cpp server README (`--metrics` and metric names): <https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md>
- NVIDIA on CUDA sysmem fallback: <https://nvidia.custhelp.com/app/answers/detail/a_id/5490>
- RTX 3070 specifications: <https://www.nvidia.com/en-us/geforce/graphics-cards/30-series/rtx-3070/> and <https://www.techpowerup.com/gpu-specs/geforce-rtx-3070.c3674>
- Error Detection and Replay on Ampere: <https://www.tomshardware.com/features/nvidia-ampere-architecture-deep-dive> and the GA102 whitepaper, appendix B
- GDDR6 temperature readers: <https://github.com/olealgoritme/gddr6>, <https://github.com/ThomasBaruzier/gddr6-core-junction-vram-temps>
- `ERR_NVGPUCTRPERM`: <https://developer.nvidia.com/nvidia-development-tools-solutions-err_nvgpuctrperm-permission-issue-performance-counters>
