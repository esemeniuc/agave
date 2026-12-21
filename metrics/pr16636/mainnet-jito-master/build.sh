#!/usr/bin/env bash
# Build jito-solana master (baseline) and master + the #16636 port with identical tooling and profile.
set -euo pipefail
W=/srv/pr16636-jito-master
BASE=4e8603638f03cc80ffb2ffbc56d44a75e9149d8e
cd /srv/jito-solana
echo "start $(date -u +%FT%TZ)" > "$W/build.status"
./f --debug-symbols --checkout "$BASE" > "$W/build-baseline.log" 2>&1
rm -rf "$W/bin-baseline"; cp -a docker-output "$W/bin-baseline"
echo "baseline done $(date -u +%FT%TZ)" >> "$W/build.status"
./f --debug-symbols --checkout eric/master-reuse-commit-slot-cache > "$W/build-pr16636.log" 2>&1
rm -rf "$W/bin-pr16636"; cp -a docker-output "$W/bin-pr16636"
for v in baseline pr16636; do
  echo "$v: $("$W/bin-$v/agave-validator" --version)"
  sha256sum "$W/bin-$v/agave-validator"
  echo "$v SlotCacheWriter strings: $(grep -c SlotCacheWriter <(strings "$W/bin-$v/agave-validator") || true)"
done >> "$W/build.status"
grep -c "Compiling solana-accounts-db" "$W/build-baseline.log" "$W/build-pr16636.log" >> "$W/build.status" || true
echo "all done $(date -u +%FT%TZ)" >> "$W/build.status"
