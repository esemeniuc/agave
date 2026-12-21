#!/usr/bin/env python3
"""Cycles inside write_accounts_to_cache spent in the per-store slot-cache lookup.

For each capture, sums periods of samples whose stack has write_accounts_to_cache and also one of:
  bank_cache   : AccountsCache::bank_cache (outer map lookup + Arc clone)
  cache_store  : AccountsCache::store / slot_cache_writer / SlotCacheWriter::store (whole cache store)
split by thread group. usage: mechanism.py <run_dir> [SYMFS env for replaced binaries]
"""
import json, os, re, subprocess, sys
from collections import Counter, defaultdict
from pathlib import Path

WAC = re.compile(r'10AccountsDb23write_accounts_to_cache')
SUB = {
    'bank_cache': re.compile(r'13AccountsCache10bank_cache'),
    'slot_cache_writer': re.compile(r'13AccountsCache17slot_cache_writer'),
    'AccountsCache::store': re.compile(r'13AccountsCache5store'),
    'SlotCacheWriter::store': re.compile(r'15SlotCacheWriter5store'),
}


def one(path):
    symfs = [f'--symfs={os.environ["SYMFS"]}'] if os.environ.get('SYMFS') else []
    p = subprocess.Popen(['sudo', '-n', 'perf', 'script', *symfs, '-i', str(path), '-F', 'comm,period,ip,sym', '--no-inline'],
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, errors='replace')
    out = defaultdict(Counter)
    comm, period, frames = None, None, []

    def flush():
        if period is None or not any(WAC.search(f) for f in frames):
            return
        g = re.sub(r'\d+$', '', comm or '?')
        out[g]['wac'] += period
        # Only frames below (callees of) the innermost write_accounts_to_cache frame.
        idx = next(i for i, f in enumerate(frames) if WAC.search(f))
        below = frames[:idx]
        for k, rx in SUB.items():
            if any(rx.search(f) for f in below):
                out[g][k] += period
    for line in p.stdout:
        if not line.strip():
            flush(); comm, period, frames = None, None, []
        elif line.startswith('\t'):
            parts = line.strip().split(None, 1)
            frames.append(parts[1] if len(parts) > 1 else parts[0])
        else:
            flush(); frames = []
            m = re.match(r'^\s*(.*?)\s+(\d+)\s*$', line.rstrip())
            comm, period = (m[1].strip(), int(m[2])) if m else (None, 1)
    flush(); p.wait()
    return {g: dict(c) for g, c in out.items()}


run = Path(sys.argv[1])
res = {}
for line in (run / 'captures.txt').read_text().splitlines():
    i = line.split()[0]
    res[i] = one(run / f'perf-{i}.data')
print(json.dumps(res))
