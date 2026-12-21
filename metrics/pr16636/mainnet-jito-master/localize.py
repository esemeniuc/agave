#!/usr/bin/env python3
"""Where write_accounts_to_cache cycles go: bucket each sample under the innermost
write_accounts_to_cache frame by its direct callee (or 'self' when that frame is the leaf),
per thread group, summed over a run's captures. usage: localize.py <run_dir>  (SYMFS env ok)"""
import json, os, re, subprocess, sys
from collections import Counter, defaultdict
from pathlib import Path

WAC = re.compile(r'10AccountsDb23write_accounts_to_cache')
IDENT = re.compile(r'(\d+)([A-Za-z_][A-Za-z0-9_]*)')


def short(sym):
    # Last two length-prefixed identifiers of a v0 symbol, e.g. AccountsCache::store.
    out, i = [], 0
    while True:
        m = IDENT.search(sym, i)
        if not m:
            break
        n = int(m[1]); name = m[2][:n]
        if len(m[2]) >= n and n > 0:
            out.append(name)
            i = m.start(2) + n
        else:
            i = m.end()
    out = [o for o in out if not re.fullmatch(r'(?:std|core|alloc|solana_\w+|agave_\w+)', o)]
    return '::'.join(out[-2:]) if out else sym[:60]


def run(path):
    symfs = [f'--symfs={os.environ["SYMFS"]}'] if os.environ.get('SYMFS') else []
    p = subprocess.Popen(['sudo', '-n', 'perf', 'script', *symfs, '-i', str(path), '-F', 'comm,period,ip,sym', '--no-inline'],
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, errors='replace')
    out = defaultdict(Counter)
    comm, period, frames = None, None, []

    def flush():
        if period is None:
            return
        idx = next((i for i, f in enumerate(frames) if WAC.search(f)), None)
        if idx is None:
            return
        g = re.sub(r'\d+$', '', comm or '?')
        key = 'self' if idx == 0 else short(frames[idx - 1])
        out[g][key] += period
        out[g]['_total'] += period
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
    return out


d = Path(sys.argv[1])
tot = defaultdict(Counter)
per = {}
for line in (d / 'captures.txt').read_text().splitlines():
    i = line.split()[0]
    r = run(d / f'perf-{i}.data')
    per[i] = {g: dict(c) for g, c in r.items()}
print(json.dumps(per))
