# PR 16636 on jito-solana master: live mainnet A/B (2026-12-21)

A live mainnet validator on an AMD EPYC 9474F (Zen 4, 48 cores), replaying only (no leader slots). It ran jito-solana master `4e8603638f` with and without the PR, restarting between instances in the order baseline, PR, baseline, PR (12:22–16:55 UTC). jito-solana master is agave master as of `b9b952e8cf` (Dec 7) plus the Jito patch. It predates #17411, #17489 and #17527, so its outer slot-cache map still uses a no-op hasher and it still has `CachedAccount`. The PR port is `pr16636.patch` (commit `f691ae6528`, conflict resolved for `Arc<CachedAccount>`).

## Result

Per-instance means. Changes compare each PR instance with the baseline before it. Captures within one instance are not independent, so with two instances per side the evidence is the agreement between the pairs, not a capture-level p-value. Restart-to-restart spread was 3-5% on the v4.5 run.

| Metric | Baseline a / b | PR a / b | Change, pair a / pair b |
| --- | ---: | ---: | ---: |
| Lookup (`AccountsCache::bank_cache`) cycles per slot, replay stage | 175,123 / 172,954 | 675 / 466 | -99.6% / -99.7% |
| Lookup cycles per transaction, handler threads | 730 / 695 | 282 / 248 | -61% / -64% |
| `write_accounts_to_cache` cycles per slot, replay stage | 880,711 / 884,054 | 938,790 / 928,328 | +6.6% / +5.0% |
| `write_accounts_to_cache` cycles per stored account, both thread groups | 1,368 / 1,361 | 1,440 / 1,415 | +5.2% / +4.0% |
| `write_accounts_to_cache` cycles per transaction, handler threads | 4,903 / 4,566 | 5,540 / 4,468 | +13.0% / -2.2% |
| `write_to_cache_us` per stored account (datapoint, wall time) | 416 / 408 ns | 430 / 406 ns | +3.3% / -0.5% |

Replay stage per slot, by direct callee of `write_accounts_to_cache` (`localize.py`, `mechanism.py`):

| Per slot | Baseline a / b | PR a / b |
| --- | ---: | ---: |
| Cache store call (`AccountsCache::store` / `SlotCacheWriter::store`) | 674 K / 665 K | 550 K / 547 K |
| of which the lookup | 175 K / 173 K | 0.7 K / 0.5 K |
| `slot_cache_writer` (includes creating the bank's slot cache) | | 53 K / 51 K |
| `write_accounts_to_cache`'s own instructions | 118 K / 124 K | 283 K / 280 K |

- The vote-reward store on the replay stage (about 1,206 accounts per slot) does not depend on traffic. The two baselines differ by 0.4%, and both PR instances are 5–6% higher.
- The lookup is gone (-174 K per slot), but the loop's own instructions add 160 K and `slot_cache_writer` adds 52 K, so the total rises by about 51 K. As on v4.5, the loop's own samples rise by about as much as the lookup cost.
- Wall time in the `write_to_cache_us` datapoint moved +3.3% in pair a and -0.5% in pair b, so no consistent change.
- Traffic rose through the day: the instances stored 18.3 M, 20.2 M, 21.4 M and 23.1 M accounts during their captures. Per-account and per-slot rates do not follow it: baseline b handled the most traffic of the two baselines, yet has the lower per-account cost.
- The microbenchmark on the same code base (`../bench-jito-master/`) does not reproduce the replay-stage rise. On an EPYC 9354P its vote-reward batch is flat (324 to 326 cycles per account, +0.9% time, n.s.); only a single committer storing 2 accounts per call is slower (+3.5%). What makes the live loop's own cycles grow is not identified.

## Setup

- `build.sh` built both arms on the validator host with `./f --debug-symbols --checkout <ref>` (release-with-debug, `-Cforce-frame-pointers=yes`, Rust 1.99.1). Only the PR binary contains `SlotCacheWriter` (28 occurrences); both build logs compile `solana-accounts-db`. Hashes: `build.status`.
- `sequence.sh` runs `arm.sh` for each instance. `arm.sh` waits for a restart window and swaps the binaries. It then waits for health and lag < 8 slots, warms up for 20 minutes and takes one 20 s whole-process capture. After that come 10 captures of `perf record -F 3999 -g --call-graph fp` on the 23 unified-scheduler handler threads and the replay-stage thread: 90 s each, 150 s apart. Last, it exports the `accounts_db_store_accounts_unfrozen` and `replay-slot-stats` datapoints from the journal.
- `analyze-mainnet.py` buckets inclusive cycles per thread group and joins datapoints to each capture window. `compare.py` writes `compare.json`. `mechanism.py` and `localize.py` split `write_accounts_to_cache` by named callee and by direct callee. Captures of a replaced binary are symbolized through a `--symfs` tree that maps the install path to that arm's binary.
- `runs/*/datapoints.log.xz`: decompress before rerunning `analyze-mainnet.py`. The `perf.data` files stay on the validator host.
