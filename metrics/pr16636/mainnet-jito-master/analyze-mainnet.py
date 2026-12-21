#!/usr/bin/env python3
"""Per-capture store-path cost on the live validator.

Cycles come from `perf script` frame-pointer stacks of the unified-scheduler handler threads.
A sample counts toward a bucket when any frame in its stack matches, so buckets are inclusive
and may overlap; never add them together. Stored accounts come from the per-second
`accounts_db_store_accounts_unfrozen` datapoints inside the same wall-clock window.
"""
import json, os, re, statistics, subprocess, sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path


def ident(demangled, v0):
    # Demangled names need a word boundary; Rust v0 names are length-prefixed already.
    return f'(?:{v0}|{demangled}(?![A-Za-z0-9_]))'


BUCKETS = {
    'store_accounts_unfrozen': ident(r'AccountsDb::store_accounts_unfrozen', r'10AccountsDb23store_accounts_unfrozen'),
    'write_accounts_to_cache': ident(r'AccountsDb::write_accounts_to_cache', r'10AccountsDb23write_accounts_to_cache'),
    'cache_store_path': '|'.join([
        ident(r'AccountsCache::store', r'13AccountsCache5store'),
        ident(r'AccountsCache::slot_cache_writer', r'13AccountsCache17slot_cache_writer'),
        ident(r'SlotCacheWriter(?:<[^>]*>)?::store', r'15SlotCacheWriter5store'),
    ]),
    'SlotCache::insert': ident(r'SlotCache::insert', r'9SlotCache6insert'),
    'AccountsCacheIndex::insert': ident(r'AccountsCacheIndex::insert', r'18AccountsCacheIndex6insert'),
    'commit_transactions': ident(r'Bank::commit_transactions', r'4Bank19commit_transactions'),
}
PATTERNS = {k: re.compile(v) for k, v in BUCKETS.items()}
DP = re.compile(r'^\[(\S+) .*datapoint: (\S+) (.*)$')


def parse_ts(s):
    # 2026-12-21T02:03:13.568100359Z -> epoch seconds (float); trim to microseconds.
    head, frac = s.rstrip('Z').split('.')
    return datetime.fromisoformat(f'{head}.{frac[:6]}+00:00').timestamp()


def load_datapoints(path):
    out = defaultdict(list)
    for line in path.read_text(errors='replace').splitlines():
        m = DP.match(line)
        if not m:
            continue
        fields = {}
        for kv in m[3].split(' '):
            k, _, v = kv.partition('=')
            if v.endswith('i'):
                try:
                    fields[k] = int(v[:-1])
                except ValueError:
                    pass
        out[m[2]].append((parse_ts(m[1]), fields))
    return out


def perf_buckets(perf_data, by_comm=False):
    # SYMFS: root of a tree holding the binary at its recorded path, for captures whose binary
    # has since been replaced on disk.
    symfs = [f'--symfs={os.environ["SYMFS"]}'] if os.environ.get('SYMFS') else []
    proc = subprocess.Popen(['sudo', '-n', 'perf', 'script', *symfs, '-i', str(perf_data), '-F', 'comm,period,ip,sym',
                             '--no-inline'], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                            errors='replace')
    total = samples = 0
    inclusive = Counter()
    leaf = Counter()
    comm_total = Counter()
    comm_inclusive = defaultdict(Counter)
    state = {'period': None, 'comm': None, 'frames': []}

    def flush():
        nonlocal total, samples
        period = state['period']
        if period is None:
            return
        frames = state['frames']
        total += period
        samples += 1
        for k, p in PATTERNS.items():
            if any(p.search(f) for f in frames):
                inclusive[k] += period
        if frames:
            leaf[frames[0]] += period
        comm = re.sub(r'\d+$', '', state['comm'] or '?')
        comm_total[comm] += period
        for k, p in PATTERNS.items():
            if any(p.search(f) for f in frames):
                comm_inclusive[comm][k] += period

    for line in proc.stdout:
        if not line.strip():
            flush()
            state.update(period=None, comm=None, frames=[])
        elif line.startswith('\t'):
            parts = line.strip().split(None, 1)
            state['frames'].append(parts[1] if len(parts) > 1 else parts[0])
        else:
            flush()
            m = re.match(r'^\s*(.*?)\s+(\d+)\s*$', line.rstrip().rstrip(':'))
            state.update(period=int(m[2]) if m else 1, comm=m[1].strip() if m else None, frames=[])
    flush()
    proc.wait()
    res = dict(samples=samples, total_period=total, inclusive={k: inclusive[k] for k in BUCKETS},
               top_leaf=[(s, round(100 * c / total, 3)) for s, c in leaf.most_common(15)] if total else [])
    res['comm_total'] = dict(comm_total.most_common(25))
    res['comm_inclusive'] = {c: dict(v) for c, v in comm_inclusive.items()}
    if by_comm:
        res['comm_write_accounts_to_cache'] = {c: v.get('write_accounts_to_cache', 0)
                                               for c, v in comm_inclusive.items() if v.get('write_accounts_to_cache')}
    return res


def window_sum(points, t0, t1, field):
    # A datapoint at time t covers roughly (t - 1s, t].
    return sum(f.get(field, 0) for t, f in points if t0 + 0.5 < t <= t1 + 0.5)


def main(run_dir):
    run = Path(run_dir)
    meta = json.loads((run / 'meta.json').read_text())
    dps = load_datapoints(run / 'datapoints.log')
    store = dps['accounts_db_store_accounts_unfrozen']
    replay = dps['replay-slot-stats']
    captures = []
    for line in (run / 'captures.txt').read_text().splitlines():
        i, t0, t1, lag0, lag1, nthreads = line.split()
        t0, t1 = float(t0), float(t1)
        b = perf_buckets(run / f'perf-{i}.data')
        stored = window_sum(store, t0, t1, 'num_accounts_stored')
        wtc_us = window_sum(store, t0, t1, 'write_to_cache_us')
        slots = [f for t, f in replay if t0 < t <= t1]
        captures.append(dict(
            i=int(i), t0=t0, t1=t1, lag=[int(lag0), int(lag1)], threads=int(nthreads), **b,
            accounts_stored=stored, write_to_cache_us=wtc_us,
            slots=len(slots), transactions=sum(f.get('total_transactions', 0) for f in slots),
            cycles_per_account={k: (v / stored if stored else None) for k, v in b['inclusive'].items()},
            write_to_cache_ns_per_account=(1000 * wtc_us / stored if stored else None),
        ))
    first, last = captures[0]['t0'], captures[-1]['t1']
    steady_store = [(t, f) for t, f in store if first < t <= last + 0.5]
    steady_replay = [f for t, f in replay if first < t <= last]
    acc = sum(f.get('num_accounts_stored', 0) for _, f in steady_store)
    wtc = sum(f.get('write_to_cache_us', 0) for _, f in steady_store)

    def med(key):
        vals = [f[key] for f in steady_replay if key in f]
        return statistics.median(vals) if vals else None

    txs = sum(f.get('total_transactions', 0) for f in steady_replay)
    steady = dict(
        seconds=last - first, accounts_stored=acc, write_to_cache_us=wtc,
        write_to_cache_ns_per_account=1000 * wtc / acc if acc else None,
        slots=len(steady_replay), transactions=txs,
        store_us_per_tx=sum(f.get('store_us', 0) for f in steady_replay) / txs if txs else None,
        median={k: med(k) for k in ('replay_time', 'execute_us', 'store_us', 'load_us', 'total_transactions',
                                    'replay_total_elapsed', 'confirmation_time_us')},
    )
    whole = None
    if (run / 'perf-all.data').exists():
        whole = perf_buckets(run / 'perf-all.data', by_comm=True)
    print(json.dumps(dict(meta=meta, captures=captures, steady=steady, whole_process=whole), indent=1))


if __name__ == '__main__':
    main(sys.argv[1])
