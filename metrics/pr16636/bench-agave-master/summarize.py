#!/usr/bin/env python3
"""Summarize run-bench.sh output. usage: summarize.py <out dir>... (prints JSON and a text table)"""
import json, random, statistics as st, sys
from collections import defaultdict
from pathlib import Path

def perm_p(a, b, n=20000, seed=1):
    """Two-sided permutation p for the difference in means."""
    obs = abs(st.mean(a) - st.mean(b)); pool = a + b; k = len(a); hits = 0
    rng = random.Random(seed)
    for _ in range(n):
        rng.shuffle(pool)
        hits += abs(st.mean(pool[:k]) - st.mean(pool[k:])) >= obs - 1e-12
    return hits / n

def parse_csv(f):
    out = {}
    for line in Path(f).read_text().splitlines():
        if not line or line.startswith('#'):
            continue
        parts = line.split(',')
        val, ev, pct = parts[0], parts[2], parts[4] if len(parts) > 4 else '100.00'
        if val.startswith('<'):
            continue
        out[ev] = (float(val), float(pct or 100))
    return out

for d in map(Path, sys.argv[1:]):
    runs = [json.loads(l) for l in (d / 'timing.jsonl').read_text().splitlines() if l.strip()]
    by = defaultdict(list); paired = defaultdict(dict); none = defaultdict(list)
    for r in runs:
        x = r['run']; key = (x['shape'] if r['arm'] != 'none' else r['for'], x['batch'], x['threads'])
        if r['arm'] == 'none':
            none[key].append(x['ns_per_account'])
        else:
            by[key + (r['arm'],)].append(x['ns_per_account'])
            paired[key].setdefault(r['rep'], {})[r['arm']] = x['ns_per_account']
    summary = {'dir': str(d), 'timing': [], 'counters': []}
    print(f'== {d}')
    print(f'{"config":22s} {"harness":>8s} {"baseline ns/acct":>18s} {"pr16636 ns/acct":>18s} {"change":>8s} {"paired med":>10s} {"p":>6s}')
    for key in sorted({k[:3] for k in by}):
        h = st.median(none[key]) if none[key] else 0.0
        a, b = by[key + ('baseline',)], by[key + ('pr16636',)]
        am, bm = st.median(a) - h, st.median(b) - h
        diffs = [v['pr16636'] - v['baseline'] for v in paired[key].values() if len(v) == 2]
        p = perm_p(a, b)
        row = dict(config=key, harness_ns=h, baseline=a, pr16636=b, baseline_med_net=am, pr_med_net=bm,
                   change_pct=100 * (bm - am) / am, paired_median_diff=st.median(diffs), p=p)
        summary['timing'].append(row)
        name = f'{key[0]} b{key[1]} t{key[2]}'
        print(f'{name:22s} {h:8.1f} {am:8.1f} [{min(a)-h:5.0f}-{max(a)-h:5.0f}] {bm:8.1f} [{min(b)-h:5.0f}-{max(b)-h:5.0f}] '
              f'{row["change_pct"]:+7.1f}% {st.median(diffs):+10.1f} {p:6.3f}')
    cdir = d / 'counters'
    if cdir.exists():
        agg = defaultdict(lambda: defaultdict(list)); mux = []
        accounts = {}
        for f in sorted(cdir.glob('*.csv')):
            shape, batch, threads, arm, _set, _rep = f.stem.split('-')
            meta = json.loads(Path(str(f) + '.json').read_text())
            accounts[(shape, batch, threads)] = meta['accounts']
            for ev, (v, pct) in parse_csv(f).items():
                agg[(shape, batch, threads, arm)][ev].append(v)
                if pct < 99.9:
                    mux.append((f.name, ev, pct))
        if mux:
            print('  multiplexed:', mux[:5])
        for key in sorted(accounts):
            n = accounts[key]
            base, pr, hn = agg[key + ('baseline',)], agg[key + ('pr16636',)], agg[key + ('none',)]
            print(f'  counters per stored account, {key[0]} b{key[1]} t{key[2]} (harness subtracted)')
            for ev in sorted(base):
                h = st.mean(hn[ev]) if hn.get(ev) else 0.0
                bv, pv = (st.mean(base[ev]) - h) / n, (st.mean(pr[ev]) - h) / n
                spread = max((max(x) - min(x)) / n for x in (base[ev], pr[ev]))
                summary['counters'].append(dict(config=key, event=ev, baseline=bv, pr16636=pv, harness=h / n, rep_spread=spread))
                print(f'    {ev:45s} {bv:9.2f} {pv:9.2f} {pv-bv:+8.2f}  (rep spread {spread:.2f}, harness {h/n:.2f})')
    (d / 'summary.json').write_text(json.dumps(summary, indent=1))
