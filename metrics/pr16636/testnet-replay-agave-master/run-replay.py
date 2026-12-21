#!/usr/bin/env python3
"""Replay the isolated fixture ledger with one ledger-tool variant; never touches the live ledger."""
import argparse, hashlib, json, os, re, shutil, signal, subprocess, time
from pathlib import Path

ROOT = Path('/srv/pr16636-20261220')  # work directory on the replay host
CFG = json.loads((ROOT / 'fixture.json').read_text())
START, END = CFG['start'], CFG['end']
CPUS, HANDLERS = CFG['cpus'], str(CFG['handlers'])
parser = argparse.ArgumentParser()
parser.add_argument('variant', choices=['baseline', 'pr16636'])
parser.add_argument('label')
parser.add_argument('--profile', action='store_true')
args = parser.parse_args()
assert re.fullmatch(r'[a-zA-Z0-9_-]+', args.label)
result = ROOT / 'results' / args.label
result.mkdir(parents=True, exist_ok=False)
accounts, snapshots = result / 'accounts', result / 'snapshots'
snapshots.mkdir()
ledger = ROOT / 'ledger'
assert ledger.resolve() != Path('/solana/ledger').resolve()
command = [
    'taskset', '-c', CPUS, str(ROOT / 'bin' / f'ledger-{args.variant}'),
    '--ledger', str(ledger), '--ignore-ulimit-nofile-error', '--force-update-to-open',
    '--unified-scheduler-handler-threads', HANDLERS,
    'verify', '--halt-at-slot', str(END), '--abort-on-invalid-block',
    '--accounts', str(accounts), '--accounts-index-path', str(result / 'accounts-index'),
    '--snapshots', str(snapshots), '--full-snapshot-archive-path', str(ledger),
    '--incremental-snapshot-archive-path', str(snapshots),
    '--use-snapshot-archives-at-startup', 'always',
    '--record-slots', str(result / 'slots.json'), '--print-bank-hash', '--output', 'json',
]
env = os.environ.copy()
for key in ['SOLANA_METRICS_CONFIG', 'MALLOC_CONF', '_RJEM_MALLOC_CONF']:
    env.pop(key, None)
env['RUST_LOG'] = 'info'
(result / 'command.json').write_text(json.dumps(command, indent=2) + '\n')
start = time.monotonic()
profiler = replay_start = replay_end = None
with (result / 'stdout.log').open('w') as output, (result / 'stderr.log').open('w') as log:
    child = subprocess.Popen(command, env=env, stdout=output, stderr=subprocess.PIPE, text=True, bufsize=1)
    for line in child.stderr:
        log.write(line)
        if f'Processing ledger from slot {START}...' in line:
            replay_start = time.monotonic()
            if args.profile:
                profiler = subprocess.Popen(
                    ['sudo', '-n', 'perf', 'record', '-F', '999', '-g', '--call-graph', 'fp',
                     '-p', str(child.pid), '-o', str(result / 'perf.data')],
                    stdout=(result / 'perf-record.log').open('w'), stderr=subprocess.STDOUT,
                    start_new_session=True)
        if 'datapoint: process_blockstore_from_root ' in line:
            replay_end = time.monotonic()
            if profiler is not None and profiler.poll() is None:
                # perf runs in its own session; interrupt its whole process group.
                subprocess.run(['sudo', '-n', 'kill', '-INT', '--', f'-{profiler.pid}'], check=False)
    code = child.wait()
profile_code = profiler.wait(timeout=300) if profiler is not None else None
text = (result / 'stderr.log').read_text()
meta = dict(variant=args.variant, label=args.label, exit_code=code, profiled=args.profile,
            profile_exit_code=profile_code, wall_seconds=time.monotonic() - start,
            replay_observed_seconds=None if replay_start is None or replay_end is None else replay_end - replay_start)
m = re.search(r'datapoint: process_blockstore_from_root total_time_us=(\d+)i.*?num_slots_processed=(\d+)i', text)
if m:
    meta.update(replay_us=int(m[1]), slots=int(m[2]))
fields = ['write_to_cache_us', 'num_initial_accounts_to_store', 'num_accounts_stored',
          'num_duplicate_accounts_skipped', 'num_ephemeral_accounts_skipped',
          'num_ancestors_zero_lamport_skipped', 'account_data_bytes_stored']
store = dict.fromkeys(fields, 0)
store['reports'] = 0
for line in text.splitlines():
    if 'datapoint: accounts_db_store_accounts_unfrozen ' in line:
        store['reports'] += 1
        for k, v in re.findall(r'\b(\w+)=(-?\d+)i', line):
            if k in store:
                store[k] += int(v)
meta['store_accounts_unfrozen'] = store
t = re.search(r'ledger processing timing: (.*)', text)
if t:
    meta['execute_timings_raw'] = t[1][:4000]
try:
    meta['bank'] = json.loads((result / 'stdout.log').read_text())
except json.JSONDecodeError:
    pass
try:
    assert code == 0, f'exit code {code}'
    if args.profile:
        # sudo itself dies from the group SIGINT (exit -2); perf's own log shows a clean write.
        assert 'Captured and wrote' in (result / 'perf-record.log').read_text(), 'profiler failed'
        assert (result / 'perf.data').stat().st_size > 0, 'empty perf.data'
    assert meta.get('replay_us', 0) > 0 and meta.get('slots', 0) > 0, 'missing replay timing'
    assert meta['bank']['slot'] == END, 'replay did not reach target slot'
    rows = json.loads((result / 'slots.json').read_text())['bank_hash_details']
    canonical = sorted((row['slot'], row['bank_hash']) for row in rows)
    assert len(canonical) == meta['slots'], 'recorded/processed slot count mismatch'
    assert canonical[-1][0] == END, 'target bank was not recorded'
    # Bank hashes the live validator logged ("bank frozen") for every root in the range.
    live = {slot: h for slot, h in json.loads((ROOT / 'live-root-hashes.json').read_text())}
    recorded = dict(canonical)
    missing = [s for s in recorded if s not in live]
    assert not missing, f'no live bank hash for {missing[:5]}'
    mismatched = [s for s in recorded if recorded[s] != live[s]]
    assert not mismatched, f'bank hash differs from live validator at {mismatched[:5]}'
    meta['live_hashes_checked'] = len(recorded)
    canonical_text = json.dumps(canonical, separators=(',', ':')) + '\n'
    (result / 'canonical-slot-hashes.json').write_text(canonical_text)
    meta['canonical_slots_sha256'] = hashlib.sha256(canonical_text.encode()).hexdigest()
    reference = ROOT / 'reference-slot-hashes.json'
    if reference.exists():
        assert reference.read_text() == canonical_text, 'bank hashes differ from first baseline'
    else:
        assert args.variant == 'baseline', 'first successful run must be baseline'
        reference.write_text(canonical_text)
    meta['correctness'] = 'all recorded slot hashes match the first baseline and the live validator'
except (AssertionError, KeyError, ValueError, OSError) as error:
    meta['correctness_error'] = str(error)
    code = 1
    meta['exit_code'] = code
(result / 'result.json').write_text(json.dumps(meta, indent=2) + '\n')
print(json.dumps({k: v for k, v in meta.items() if k != 'execute_timings_raw'}), flush=True)
if code == 0:
    for directory in [accounts, snapshots, result / 'accounts-index']:
        shutil.rmtree(directory, ignore_errors=True)
raise SystemExit(code)
