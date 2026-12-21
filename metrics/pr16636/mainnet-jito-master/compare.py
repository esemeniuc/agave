#!/usr/bin/env python3
"""Compare baseline and patched arms from analyze-mainnet.py outputs.

usage: compare.py <run_dir>...   (each holds analysis.json; meta.variant is baseline|pr16636)

Metrics, per capture:
  handler  : write_accounts_to_cache (wac) and store_accounts_unfrozen (sau) cycles on the
             unified-scheduler handler threads, relative to a baseline fit of cycles on
             replayed transactions (cycles = a + b * tx), so load differences between windows
             cancel. 1.00 = what the baseline would spend at that transaction count.
  replay   : wac cycles on solReplayStage per replayed slot (one vote-reward batch per slot; that
             path inlines store_accounts_unfrozen, so sau has no frame there).
  combined : handler + replay-stage wac cycles per stored account (all stores).
"""
import itertools, json, random, statistics as st, sys
from pathlib import Path

HANDLER, REPLAY = 'solScHandleV', 'solReplayStage'


def load(run_dir):
    d = json.loads((Path(run_dir) / 'analysis.json').read_text())
    run = d['meta'].get('run', d['meta']['variant'])
    rows = []
    for c in d['captures']:
        ci = c.get('comm_inclusive')
        if ci is None:  # first baseline run: handler threads only, no per-comm split
            ci = {HANDLER: c['inclusive']}
        h, r = ci.get(HANDLER, {}), ci.get(REPLAY)
        rows.append(dict(run=run, variant=d['meta']['variant'], i=c['i'], tx=c['transactions'], slots=c['slots'],
                         accounts=c['accounts_stored'], wtc_us=c['write_to_cache_us'],
                         h_wac=h.get('write_accounts_to_cache', 0), h_sau=h.get('store_accounts_unfrozen', 0),
                         r_wac=None if r is None else r.get('write_accounts_to_cache', 0),
                         r_sau=None if r is None else r.get('store_accounts_unfrozen', 0)))
    return run, d, rows


def fit(xs, ys):
    mx, my = st.mean(xs), st.mean(ys)
    b = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sum((x - mx) ** 2 for x in xs)
    return my - b * mx, b


def perm_p(a, b, n=20000, seed=1):
    # Two-sided permutation test on the difference of means.
    rng = random.Random(seed)
    obs = abs(st.mean(a) - st.mean(b))
    pool = a + b
    hits = 0
    for _ in range(n):
        rng.shuffle(pool)
        if abs(st.mean(pool[:len(a)]) - st.mean(pool[len(a):])) >= obs - 1e-12:
            hits += 1
    return hits / n


def summarize(name, rows, key):
    out = {}
    for run, grp in itertools.groupby(rows, key=lambda r: r['run']):
        vals = [key(r) for r in grp]
        vals = [v for v in vals if v is not None]
        if vals:
            out[run] = dict(n=len(vals), median=st.median(vals), mean=st.mean(vals), min=min(vals), max=max(vals))
    by_variant = {}
    for v in ('baseline', 'pr16636'):
        vals = [key(r) for r in rows if r['variant'] == v and key(r) is not None]
        if vals:
            by_variant[v] = vals
    res = dict(metric=name, runs=out)
    if len(by_variant) == 2:
        b, p = by_variant['baseline'], by_variant['pr16636']
        res.update(baseline_mean=st.mean(b), pr_mean=st.mean(p), change_pct=100 * (st.mean(p) / st.mean(b) - 1),
                   baseline_median=st.median(b), pr_median=st.median(p),
                   change_pct_median=100 * (st.median(p) / st.median(b) - 1), perm_p=perm_p(b, p))
    return res


def main(dirs):
    rows, steady = [], {}
    for d in dirs:
        run, data, rs = load(d)
        rows += rs
        steady[run] = dict(variant=data['meta']['variant'], **data['steady'])
    base = [r for r in rows if r['variant'] == 'baseline']
    a_w, b_w = fit([r['tx'] for r in base], [r['h_wac'] for r in base])
    a_s, b_s = fit([r['tx'] for r in base], [r['h_sau'] for r in base])
    results = dict(
        baseline_fit=dict(wac=dict(a=a_w, b=b_w), sau=dict(a=a_s, b=b_s)),
        metrics=[
            summarize('handler wac / baseline fit', rows, lambda r: r['h_wac'] / (a_w + b_w * r['tx'])),
            summarize('handler sau / baseline fit', rows, lambda r: r['h_sau'] / (a_s + b_s * r['tx'])),
            summarize('handler wac cycles per tx', rows, lambda r: r['h_wac'] / r['tx']),
            summarize('replay-stage wac cycles per slot', rows,
                      lambda r: None if r['r_wac'] is None else r['r_wac'] / r['slots']),
            summarize('combined wac cycles per stored account', rows,
                      lambda r: None if r['r_wac'] is None else (r['h_wac'] + r['r_wac']) / r['accounts']),
            summarize('write_to_cache ns per stored account (datapoint)', rows,
                      lambda r: 1000 * r['wtc_us'] / r['accounts']),
        ],
        steady=steady,
        captures=rows,
    )
    print(json.dumps(results, indent=1))


if __name__ == '__main__':
    main(sys.argv[1:])
