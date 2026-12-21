#!/bin/bash
# Runs inside agave-build-u2404:1.100.1. Builds the write-cache bench at baseline, then with the PR patch.
set -euo pipefail
export CARGO_HOME=/cargo-home CARGO_TARGET_DIR=/build/target CARGO_BUILD_JOBS=${JOBS:-16}
export CARGO_PROFILE_RELEASE_DEBUG=1 CARGO_PROFILE_RELEASE_SPLIT_DEBUGINFO=off
export CARGO_PROFILE_BENCH_DEBUG=1 CARGO_PROFILE_BENCH_SPLIT_DEBUGINFO=off
export RUSTUP_TOOLCHAIN=1.100.1 CARGO_TARGET_X86_64_UNKNOWN_LINUX_GNU_RUSTFLAGS=-Cforce-frame-pointers=yes
cd /build/source
python3 -c "import tomllib; assert tomllib.load(open('accounts-db/Cargo.toml','rb'))['package']['name']=='solana-accounts-db'"
{ rustc --version; ldd --version | sed -n 1p; env | grep -E '^(CARGO_|RUSTFLAGS)' | sort; } > /build/build-environment.txt
for variant in baseline pr16636; do
    if [[ $variant != baseline ]]; then git apply /build/$variant.patch; fi
    cargo bench --locked --no-run -p solana-accounts-db --bench bench_write_cache --message-format=json-render-diagnostics \
        > /build/build-$variant.json 2> /build/build-$variant.log
    exe=$(python3 -c "import json,sys; print([m['executable'] for m in map(json.loads, open('/build/build-$variant.json')) if m.get('reason')=='compiler-artifact' and m.get('executable') and m['target']['name']=='bench_write_cache'][-1])")
    cp "$exe" /build/bin/bench-$variant
    if [[ $variant != baseline ]]; then git apply -R /build/$variant.patch; fi
done
sha256sum /build/bin/bench-* > /build/binary-hashes.txt
echo complete > /build/build.complete
