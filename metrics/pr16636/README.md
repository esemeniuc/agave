# Measurements for anza-xyz/agave#16636

`write_accounts_to_cache` reuses one `SlotCacheWriter` per call instead of looking up the destination bank's slot cache for every account. This directory holds the scripts, raw results and summaries behind the PR description. Everything compares a master build before and after the PR.

| Directory | What | Code compared |
| --- | --- | --- |
| [bench-agave-master](bench-agave-master/README.md) | Store-path microbenchmark: time, instructions, loads, stores, atomics and forwarding stalls per stored account | agave `06ec460d7d` vs PR head `0958ffbac0` |
| [testnet-replay-agave-master](testnet-replay-agave-master/README.md) | Fixed replay of 9,000 testnet slots with `perf record` | agave `06ec460d7d` vs PR head `0958ffbac0` |
| [bench-jito-master](bench-jito-master/README.md) | The microbenchmark on jito-solana master | jito-solana `4e8603638f` vs that plus the PR (`bench-jito-master/pr16636.patch`) |
| [mainnet-jito-master](mainnet-jito-master/README.md) | Live mainnet validator, alternating restarts, `perf record` and store datapoints | jito-solana `4e8603638f` vs that plus the PR |

These runs measured the PR's earlier version, which created the writer at the first stored account: `0958ffbac0` on agave master, and its port on jito-solana master. The PR now creates the writer once before the loop (`c1e1145e88`), and this branch's tip carries that version.

The bench is `accounts-db/benches/bench_write_cache.rs`. On this branch, the parent of the tip commit is master `06ec460d7d` plus the bench, and the tip adds the PR's change. To reproduce on agave master:

```
git checkout HEAD~1 && cargo bench -p solana-accounts-db --bench bench_write_cache --no-run
git checkout -      && cargo bench -p solana-accounts-db --bench bench_write_cache --no-run
# run each binary: bench_write_cache <rewards|commit|none> <batch> <threads> <slots> [accounts_per_slot] [warmup]
```

`bench-agave-master/run-bench.sh` runs both arms interleaved, with timing and `perf stat` counter passes. `summarize.py` prints the tables.
