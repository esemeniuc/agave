#!/usr/bin/env python3
"""Inclusive cycle attribution from `perf script` stacks (frame-pointer call graphs).

A sample counts toward a bucket when any frame in its stack matches the bucket's pattern, so
buckets are inclusive and may overlap; never add them together.
"""
import json, re, subprocess, sys
from collections import Counter
from pathlib import Path

# perf 6.8 leaves Rust v0 symbols mangled; v0 keeps identifiers as length-prefixed runs.
BUCKETS = {
    'store_accounts_unfrozen': r'10AccountsDb23store_accounts_unfrozen',
    'write_accounts_to_cache': r'10AccountsDb23write_accounts_to_cache',
    'cache_store_path': r'13AccountsCache5store|13AccountsCache17slot_cache_writer|15SlotCacheWriter5store',
    'AccountsCache::store': r'13AccountsCache5store',
    'AccountsCache::slot_cache_writer': r'13AccountsCache17slot_cache_writer',
    'SlotCacheWriter::store': r'15SlotCacheWriter5store',
    'SlotCache::insert': r'9SlotCache6insert',
    'is_ancestor_zero_lamport': r'24is_ancestor_zero_lamport',
    'flush_accounts_cache': r'10AccountsDb20flush_accounts_cache',
    'AccountsDb::load': r'10AccountsDb4load',
}
patterns = {k: re.compile(v) for k, v in BUCKETS.items()}

def analyze(result_dir: Path):
    perf_data = result_dir / 'perf.data'
    proc = subprocess.Popen(['sudo', '-n', 'perf', 'script', '-i', str(perf_data), '-F', 'comm,period,ip,sym',
                             '--no-inline'], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                            errors='replace')
    total = 0
    samples = 0
    inclusive = Counter()
    leaf = Counter()
    period, frames = None, []

    def flush():
        nonlocal total, samples
        if period is None:
            return
        total += period
        samples += 1
        hit = {k for k, p in patterns.items() if any(p.search(f) for f in frames)}
        for k in hit:
            inclusive[k] += period
        if frames:
            leaf[frames[0]] += period

    for line in proc.stdout:
        if not line.strip():
            flush(); period, frames = None, []
        elif line.startswith('\t'):
            parts = line.strip().split(None, 1)
            frames.append(parts[1] if len(parts) > 1 else parts[0])
        else:
            flush(); frames = []
            m = re.search(r'(\d+)\s*$', line.rstrip().rstrip(':'))
            period = int(m[1]) if m else 1
    flush()
    proc.wait()
    meta = json.loads((result_dir / 'result.json').read_text())
    stored = meta['store_accounts_unfrozen']['num_accounts_stored']
    return dict(label=result_dir.name, variant=meta['variant'], samples=samples, total_period=total,
                replay_us=meta.get('replay_us'),
                inclusive={k: inclusive[k] for k in BUCKETS},
                inclusive_percent={k: 100 * inclusive[k] / total for k in BUCKETS},
                top_leaf=[(s, 100 * c / total) for s, c in leaf.most_common(25)],
                reported_accounts_stored=stored)

if __name__ == '__main__':
    out = [analyze(Path(p)) for p in sys.argv[1:]]
    print(json.dumps(out, indent=1))
