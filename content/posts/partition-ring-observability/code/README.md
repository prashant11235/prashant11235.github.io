# Code behind the numbers in the partition ring post

All results in the post that say "I measured" come from these files. Each run uses fixed seeds. They show the shape of the behaviour and are not benchmarks of a production system.

| File | What it does |
|---|---|
| `dskit_experiment_main.go.txt` | Uses the real `dskit` `PartitionRing` (commit `30ab744`, 1 Dec 2026). Balance of spread-minimizing tokens, keys moved when partition 5 is added, keys moved when a partition goes INACTIVE, shuffle-shard overlap for 50 partitions and shard size 4. Also contains a small random-token model of a classic ring to measure replica-set changes on join. |
| `dskit_experiment_inactive_test.go.txt` | Where the keys of an INACTIVE partition go, for partition 4 of 5, partition 0 of 5, partition 15 of 16 and partition 7 of 16. |
| `random_token_balance.py` | Share of the hash space per instance for random tokens, 20 seeds, 128 and 512 tokens. |
| `toy.py`, `toy_run.py` | The worked example with a 0 to 99 token space. The hash is the real Mimir series hash (multiply, then XOR). |

## Running the dskit experiments

The files are stored with a `.txt` suffix so they are not picked up as Go sources. To run them:

```bash
git clone https://github.com/grafana/dskit && cd dskit
git checkout 30ab744
mkdir zz_exp
cp /path/to/dskit_experiment_main.go.txt zz_exp/main.go
cp /path/to/dskit_experiment_inactive_test.go.txt zz_exp/extra_test.go
go run ./zz_exp
go test ./zz_exp -run TestInactiveDest -v
```

Run the toy example with `python3 toy_run.py`.
