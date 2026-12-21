#!/usr/bin/env python3
"""Warm-ups, then rotated timed trials, then separate profiled runs. Stops on the first failure."""
import json, statistics, subprocess, sys, time
from pathlib import Path

ROOT = Path('/srv/pr16636-20261220')  # work directory on the replay host
TRIALS = int(sys.argv[1]) if len(sys.argv) > 1 else 6
PROFILES = int(sys.argv[2]) if len(sys.argv) > 2 else 2
variants = ['baseline', 'pr16636']

def run(variant, label, profile=False):
    print(f'START {label} {time.strftime("%H:%M:%S")}', flush=True)
    cmd = ['python3', str(ROOT / 'run-replay.py'), variant, label] + (['--profile'] if profile else [])
    subprocess.run(cmd, check=True)

for variant in variants:
    run(variant, f'warmup-{variant}')
for trial in range(TRIALS):
    for variant in (variants if trial % 2 == 0 else variants[::-1]):
        run(variant, f'trial-{trial}-{variant}')
for i in range(PROFILES):
    for variant in (variants if i % 2 == 0 else variants[::-1]):
        run(variant, f'profile-{i}-{variant}', profile=True)
rows = [json.loads((ROOT / 'results' / f'trial-{t}-{v}' / 'result.json').read_text())
        for t in range(TRIALS) for v in variants]
assert len({row['canonical_slots_sha256'] for row in rows}) == 1
summary = {}
for v in variants:
    mine = [r for r in rows if r['variant'] == v]
    us = [r['replay_us'] for r in mine]
    w = [r['store_accounts_unfrozen']['write_to_cache_us'] for r in mine]
    n = [r['store_accounts_unfrozen']['num_accounts_stored'] for r in mine]
    summary[v] = dict(replay_us=us, median_replay_us=statistics.median(us),
                      write_to_cache_us=w, num_accounts_stored=n,
                      median_write_to_cache_us=statistics.median(w),
                      write_to_cache_ns_per_stored=[1000 * a / b for a, b in zip(w, n)])
b, p = summary['baseline'], summary['pr16636']
p['replay_change_percent'] = 100 * (p['median_replay_us'] - b['median_replay_us']) / b['median_replay_us']
p['write_to_cache_change_percent'] = 100 * (p['median_write_to_cache_us'] - b['median_write_to_cache_us']) / b['median_write_to_cache_us']
p['paired_replay_change_percent'] = [100 * (pp - bb) / bb for bb, pp in zip(b['replay_us'], p['replay_us'])]
(ROOT / 'replay-summary.json').write_text(json.dumps(summary, indent=2) + '\n')
print(json.dumps(summary), flush=True)
