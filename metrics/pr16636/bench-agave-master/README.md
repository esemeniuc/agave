# PR 16636 on master: write-cache store microbenchmark (2026-12-21)

Time and memory accesses per stored account for `write_accounts_to_cache`, master `06ec460d7d` against the PR head `0958ffbac0`, using the public store path replay uses (`Accounts::store_accounts`).

## Result

Median of 10 runs per side, arms interleaved, each run 10,000 measured slots after 500 warm-up slots. The time to run the same loop without storing is subtracted (`harness`, at most 31 ns). With several threads the figure is wall time per stored account, that is inverse throughput. `p` is a two-sided permutation test on the 10 runs per side.

| Shape | CPU | Before (ns) | After (ns) | Change | p |
| --- | --- | ---: | ---: | ---: | ---: |
| Rewards batch: 1,206 accounts per call, 1 thread | EPYC 9354P | 92.6 | 84.7 | -8.5% | <0.001 |
| Rewards batch: 1,206 accounts per call, 1 thread | EPYC 9474F | 85.5 | 78.4 | -8.3% | <0.001 |
| Rewards batch: 1,206 accounts per call, 1 thread | Core Ultra 7 155H | 110.5 | 97.8 | -11.6% | <0.001 |
| Commits: 2 accounts per call, 1 thread | EPYC 9354P | 168.7 | 167.6 | -0.7% | 0.49 |
| Commits: 2 accounts per call, 1 thread | EPYC 9474F | 156.0 | 155.0 | -0.6% | 0.93 |
| Commits: 2 accounts per call, 1 thread | Core Ultra 7 155H | 167.8 | 162.0 | -3.5% | 0.13 |
| Commits: 2 per call, 4 threads, same bank | EPYC 9354P | 348.7 | 321.7 | -7.7% | <0.001 |
| Commits: 2 per call, 4 threads, same bank | EPYC 9474F | 302.6 | 274.5 | -9.3% | 0.14 |
| Commits: 2 per call, 4 threads, same bank | Core Ultra 7 155H | 326.4 | 283.6 | -13.1% | <0.001 |
| Commits: 2 per call, 8 threads, same bank | EPYC 9354P | 283.5 | 243.8 | -14.0% | <0.001 |
| Commits: 2 per call, 8 threads, same bank | EPYC 9474F | 211.9 | 170.8 | -19.4% | 0.01 |

The EPYC 9474F runs shared the machine with a live mainnet validator (on other cores), which is why its multi-threaded rows are noisier.

Per stored account, rewards batch, 1 thread. Counters run only while stores run (`perf stat -D -1 --control`), user space only, no multiplexing, mean of 3 runs per side, harness subtracted.

| Per stored account | Core Ultra 7 155H before | after | EPYC 9474F before | after |
| --- | ---: | ---: | ---: | ---: |
| Outer-map lookups (from the code) | 1 | 1/1,206 | 1 | 1/1,206 |
| Locked (atomic) instructions, `mem_inst_retired.lock_loads` | 16.04 | 12.05 | | |
| Instructions | 808.8 | 718.2 | 808.8 | 718.2 |
| Loads (Intel retired; AMD dispatched) | 232.7 | 210.6 | 234.8 | 220.4 |
| Stores (Intel retired; AMD dispatched) | 144.2 | 132.7 | 137.0 | 133.4 |
| Loads blocked by store forwarding (`ld_blocks.store_forward`; AMD `ls_bad_status2.stli_other`) | 9.49 | 2.88 | 24.9 | 13.2 |
| L1D misses (`mem_load_retired.l1_miss`; AMD `ls_mab_alloc.load_store_allocations`) | 2.55 | 2.50 | 6.92 | 6.51 |
| Cycles | 499 | 437 | 361 | 326 |

- Each removed lookup is exactly 4 atomic instructions: the outer map shard's read-lock `cmpxchg`, the `Arc<SlotCache>` clone and drop, and the read-unlock. Intel measures -4.00 per account in the 1,206-account batch and -2.00 at 2 accounts per call. AMD Zen 4 exposes no event for ordinary locked instructions: `ls_locks.bus_lock` reads 0.
- With one committer at 2 accounts per call, the PR removes half a lookup per account. That is 23 instructions and 2 atomics, but the change in time is within noise.
- With 4 or 8 committers storing into the same bank, the lookup's shard lock word and the `SlotCache` reference count are shared cache lines. With the PR, L1D misses fall by 8-10 per account and fills from L2 or beyond by 5-8, consistent with less cache-line sharing.
- The PR copies the 64-byte account once more on the stack before `SlotCacheWriter::store`. It does not add forwarding stalls: blocked loads fall on both vendors.

Full per-configuration counter tables are in `results/*/summary.json` (fields `counters`), and `python3 summarize.py results/<cpu>` prints them.

## Setup

- `bench_write_cache.rs` is a `harness = false` bench added to `accounts-db/benches` (on this branch, with its `[[bench]]` entry in `accounts-db/Cargo.toml`). It stores through `Accounts::store_accounts`. The rewards shape uses `(Slot, &[(Pubkey, AccountSharedData)])`, as the vote-reward path (`calc_vote_rewards_update_vote_states`) does. The commit shape uses `(Slot, &[(&Pubkey, &AccountSharedData)])`, as transaction commits do. Each slot is a new bank, and the bank 32 slots back is removed after each slot, outside the measured region. Accounts are 3,762 bytes (rewards) or 165 bytes (commits); the same pubkeys are stored every slot. jemalloc is the global allocator.
- `build.sh` builds both arms in the `agave-build-u2404:1.100.1` container (Ubuntu 24.04, glibc 2.39): `cargo bench --no-run`, bench profile (release, thin LTO), `-Ctarget-cpu=x86-64-v2 -Cforce-frame-pointers=yes`. These are the same flags as the testnet-replay ledger-tool builds.
- Same code as production: both store-type instantiations fold into one closure. That closure is instruction-for-instruction identical to the one in those ledger-tool builds: 110/110 instructions in the baseline and 141/141 in the PR, after normalizing addresses. Only the PR binary contains `SlotCacheWriter`.
- `run-bench.sh` alternates which arm runs first on each repetition. It pins with `taskset`, then runs counter passes under `perf stat`. Event sets and CPU lists per machine are in `machine-settings.txt`. `binary-hashes.txt` and `results/*/environment.txt` identify the binaries.

## Files

- The bench itself is `accounts-db/benches/bench_write_cache.rs` on this branch.
- `build.sh`, `build-environment.txt`, `binary-hashes.txt`, `commits.txt`: build.
- `run-bench.sh`, `machine-settings.txt`, `summarize.py`: runs and summary.
- `results/<cpu>/`: `timing.jsonl` (every run), `counters/` (raw `perf stat -x,` output), `summary.json`.
