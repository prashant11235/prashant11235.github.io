Raw output from real runs on the author's box (CPU only, 8 cores, shared with other jobs, so timings are noisy).
llama.cpp build b12904 (llama-server, prebuilt ubuntu-x64 CPU), Qwen2.5-1.5B-Instruct Q4_K_M, -c 8192 -np 1 --jinja.
probe_llama_default_batch.txt : default batch size (-b 2048 -ub 512)
probe_llama_batch512.txt      : -b 512 -ub 512
agent_qwen1.5b_*.txt          : demo_headless.py against that server (single runs, not statistics).
  wrong_paths: first run, before the system prompt said paths are relative. The model invented /path/to/project.
probe_llama_first_two_runs.txt : the first two runs, made before the probe used a unique prefix per run. The post table takes its token counts from run 1.
