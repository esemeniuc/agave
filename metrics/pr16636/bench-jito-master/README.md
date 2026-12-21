# PR 16636 on jito-solana master: write-cache store microbenchmark (2026-12-21)

The same bench as `../bench-agave-master/`, run on jito-solana master `4e8603638f` (agave master as of `b9b952e8cf`, Dec 7, plus the Jito patch) against that commit plus the PR port (`f691ae6528`, `pr16636.patch`). This is the code the live mainnet A/B in `../mainnet-jito-master/` runs.

jito master lacks three agave changes that touch the store path: #17411 (the outer map hashes `BankId` with ahash), #17489 (removes `CachedAccount`) and #17527. Its outer-map lookup therefore uses a no-op hasher, as v4.5's does.

## Result

Median of 10 runs per side, arms interleaved, harness cost subtracted. With several threads the figure is wall time per stored account.

| Shape | CPU | Before (ns) | After (ns) | Change | p |
| --- | --- | ---: | ---: | ---: | ---: |
| Rewards batch: 1,206 accounts per call, 1 thread | EPYC 9354P | 84.9 | 85.6 | +0.9% | 0.63 |
| Rewards batch: 1,206 accounts per call, 1 thread | Core Ultra 7 155H | 105.2 | 93.1 | -11.6% | <0.001 |
| Commits: 2 accounts per call, 1 thread | EPYC 9354P | 162.5 | 168.2 | +3.5% | <0.001 |
| Commits: 2 accounts per call, 1 thread | Core Ultra 7 155H | 163.9 | 166.0 | +1.3% | 0.17 |
| Commits: 2 per call, 4 threads, same bank | EPYC 9354P | 344.4 | 317.3 | -7.9% | <0.001 |
| Commits: 2 per call, 4 threads, same bank | Core Ultra 7 155H | 340.3 | 293.8 | -13.7% | <0.001 |
| Commits: 2 per call, 8 threads, same bank | EPYC 9354P | 289.3 | 244.5 | -15.5% | <0.001 |

Per stored account, rewards batch, 1 thread:

| Per stored account | agave master before | after | jito master before | after |
| --- | ---: | ---: | ---: | ---: |
| Instructions (Core Ultra, exact) | 808.8 | 718.2 | 766.2 | 723.3 |
| Loads retired (Core Ultra) | 232.7 | 210.6 | 217.6 | 212.7 |
| Stores retired (Core Ultra) | 144.2 | 132.7 | 136.7 | 139.7 |
| Locked (atomic) instructions (Core Ultra) | 16.04 | 12.05 | 16.04 | 12.05 |
| Non-forwardable store-to-load conflicts (EPYC 9354P) | 25.3 | 13.5 | 26.8 | 14.8 |
| Cycles (EPYC 9354P) | 360 | 328 | 324 | 326 |

- Both code bases drop the same 4 atomics per account. On agave master the removed lookup also saves about 48 more instructions per account; #17411 switched the outer map from the no-op hasher to ahash.
- jito master's cheaper lookup saves 43 instructions per account. The PR adds 3 stores per account (the by-value account copy before `SlotCacheWriter::store`). On Zen 4 the two cancel, and the rewards batch is unchanged; at 2 accounts per call it is 3.5% slower. On the Intel core the rewards batch is still 11.6% faster.
- With concurrent committers storing into the same bank, the PR is 8-16% faster on both code bases and both vendors.
- The store closure in these benches is instruction-for-instruction identical to the one in the jito master validators deployed for the live A/B: 110/110 instructions in the baseline and 141/141 in the PR. Those validators were built by `./f --debug-symbols` (Rust 1.99.1, `-Cforce-frame-pointers=yes`, no `target-cpu`); this bench uses Rust 1.100.1 with the same flags. It also matches agave master's closure except for the offset of `accounts_cache` inside `AccountsDb`.

## Setup

As in `../bench-agave-master/`, except the build: `build.sh` sets `RUSTUP_TOOLCHAIN=1.100.1` (the container has no 1.99.1) and `CARGO_TARGET_X86_64_UNKNOWN_LINUX_GNU_RUSTFLAGS=-Cforce-frame-pointers=yes`, which is what `./f --debug-symbols` sets. CPU lists and events are in `machine-settings.txt`. A first Core Ultra run was discarded because something else loaded the laptop (load average 58; some runs took 3× longer). `results/core-ultra-7-155h` is the rerun on an idle machine.
