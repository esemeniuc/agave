# PR 16636 on agave master: testnet replay and perf

Measured December 20, 2026, on a testnet validator host (AMD EPYC 9354P, 32 cores). The live Jito validator (v5.0.0-alpha.2, `solana-validator.service`) kept running throughout and was not touched: its ledger was opened read-only to copy shreds and roots, and its journal was read for bank hashes.

## Compared code and build

| Variant | Commit |
| --- | --- |
| Baseline | `06ec460d7df9a9be29fb91768e1f98a935e1e61b` (upstream master at rebase) |
| PR 16636 | `0958ffbac0d75a3e0a99bb594ccda63d1fd31389` (rebased head) |

Both `agave-ledger-tool` binaries were built locally in an Ubuntu 24.04 container ([Dockerfile](Dockerfile), [build.sh](build.sh)) to match the host's glibc 2.39: Rust 1.100.1, release ThinLTO, `-Ctarget-cpu=x86-64-v2 -Cforce-frame-pointers=yes`, debug=1, split-debuginfo off. The PR arm is the baseline tree plus `git diff` of the rebased branch. Hashes are in [binary-hashes.txt](binary-hashes.txt). The ledger tool's global allocator is jemalloc.

Host: AMD EPYC 9354P, 32 cores (no SMT), one NUMA node, 377 GiB, Ubuntu 24.04, kernel 6.8.0-151. The validator's affinity is CPUs 0,2–31 (XDP on 1); it used about 2.6 cores, with 5–10% load per core. Replay runs on CPUs 16–31 with 8 unified-scheduler handlers (the 32-core default). CPU affinity does not reserve those CPUs from the validator.

## Fixture

- Full snapshot `snapshot-478710162-…` copied from the live ledger before rotation would purge it.
- Data shreds for slots 478710162–478719378 copied with `agave-ledger-tool blockstore copy` (source opened `ReadOnly`, no `--force-update-to-open`).
- All 9,001 root markers copied by [copy_replay_roots.rs](copy_replay_roots.rs) (built as a ledger-tool example). The live blockstore has no `BankHash` entries, so reference hashes come from the validator's own `bank frozen` journal lines instead.

Each run restores the snapshot into fresh accounts storage and replays 9,000 slots to 478719378. Every run's 9,000 recorded bank hashes matched both the first baseline run and the live validator's logged hashes. The final bank hash is `4u76auRv79h2MfBRQoFRbRSyYTyJeioppsg8YzEb5VX3`.

Workload caveat: this testnet slice has 14,075 transactions across 9,001 slots (median 0 per slot), but about 433 updated accounts per slot (3.9 M stores, ~15.8 GB of account data, ~4 KB each). In the `perf-0-baseline` profile, callers of `store_accounts_unfrozen` split by cycles as: 89% `Bank::store_accounts` from `block_component_processor::vote_reward` (one batch of ~433 vote accounts per slot), 7% single-account `Bank::store_account`, and 3.8% transaction commits from the unified scheduler. This is the PR's most favorable case (one writer per large batch). The single-store and small-batch regressions seen in the November microbenchmark are barely exercised and were not re-measured on the rebased code. Mainnet commit batches are smaller and far more numerous, so these numbers do not transfer directly.

## Replay timing

Six rotated pairs (order alternates each trial) after one warm-up per variant. Time is `process_blockstore_from_root.total_time_us`, excluding snapshot restore.

| Variant | Median s | Min s | Max s |
| --- | ---: | ---: | ---: |
| Baseline | 61.002 | 60.775 | 61.204 |
| PR 16636 | 61.123 | 60.944 | 62.019 |

+0.20% median; ranges overlap, so there is no measurable replay change. `write_accounts_to_cache` is about 0.57% of process cycles here (see below), so even a large component gain is below replay noise.

`accounts_db_store_accounts_unfrozen.write_to_cache_us` per stored account: baseline median 176.5 ns (163.9–190.6), PR 168.3 ns (163.5–178.7), −4.6%; 4 of 6 pairs improved. The timer truncates each call to whole microseconds and drops the tail after the last 1 s report, so treat it as directional only.

## perf cycle attribution

Five separate profiled runs per variant (`perf record -F 999 -g --call-graph fp`, attached from replay start to the `process_blockstore_from_root` datapoint), alternating order. These runs are excluded from the timing table. [analyze-perf.py](analyze-perf.py) counts a sample's cycles toward a bucket when any frame matches it, so buckets are inclusive and overlap. perf 6.8 leaves Rust v0 symbols mangled, so buckets match mangled identifiers.

| Inclusive Gcycles (mean of 5) | Baseline [range] | PR 16636 [range] | Change |
| --- | ---: | ---: | ---: |
| `AccountsDb::store_accounts_unfrozen` | 2.312 [2.255–2.394] | 2.099 [2.003–2.227] | −9.2% |
| `AccountsDb::write_accounts_to_cache` | 2.105 [2.054–2.198] | 1.947 [1.819–2.050] | −7.5% |
| Cache store frames¹ | 1.819 [1.761–1.868] | 1.395 [1.309–1.456] | −23.3% |
| Whole process | 363.7 [363.4–364.0] | 364.5 [363.6–365.6] | +0.2% |

¹ Baseline `AccountsCache::store`; PR `SlotCacheWriter::store` + `AccountsCache::slot_cache_writer`. Inlining boundaries differ between the arms, so `write_accounts_to_cache`, which contains both, is the fairer comparison: about 539 → 499 cycles per stored account.

The cache store frames and `store_accounts_unfrozen` separate cleanly (5 vs 5 disjoint; a two-sided rank test gives p ≈ 0.008). `write_accounts_to_cache` only just separates (PR max 2.050 vs baseline min 2.054, about one sample apart, with ~570 samples per run), so treat its −7.5% as an estimate with roughly ±4% per-run noise. The saving is about 0.16 Gcycles over 3.9 M stores, about 40 cycles per store, consistent with removing a per-store outer-map lookup and `Arc` clone/drop. It is about 0.04% of process cycles.

## Files

- [replay-results.json](replay-results.json): per-run results (warm-ups, trials, profiled runs).
- [perf-analysis.json](perf-analysis.json): per-profile buckets and top leaves.
- Scripts: [run-replay.py](run-replay.py), [run-suite.py](run-suite.py), [analyze-perf.py](analyze-perf.py), [fixture.json](fixture.json).
- The work directory on the replay host (`ROOT` in the scripts) kept the fixture ledger, snapshot copy, binaries, logs and `perf.data` files.
- The first profiled run (`failed-profile-0-baseline`) was marked failed because `sudo` exits −2 on the SIGINT meant for perf; its capture was valid but it is excluded from the tables.
