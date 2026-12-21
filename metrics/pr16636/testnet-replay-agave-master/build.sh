#!/bin/bash
# Runs inside agave-build-u2404:1.100.1. Builds baseline, then applies the PR patch and rebuilds.
set -euo pipefail
export CARGO_HOME=/cargo-home CARGO_TARGET_DIR=/build/target CARGO_BUILD_JOBS=${JOBS:-14}
export CARGO_PROFILE_RELEASE_DEBUG=1 CARGO_PROFILE_RELEASE_SPLIT_DEBUGINFO=off
export RUSTFLAGS='-Ctarget-cpu=x86-64-v2 -Cforce-frame-pointers=yes'
cd /build/source
python3 -c "import tomllib; assert tomllib.load(open('ledger-tool/Cargo.toml','rb'))['package']['name']=='agave-ledger-tool'"
{ rustc --version; ldd --version | head -1; env | grep -E '^(CARGO_|RUSTFLAGS)' | sort; } > /build/build-environment.txt
for variant in baseline pr16636; do
    if [[ $variant != baseline ]]; then git apply /build/$variant.patch; fi
    cargo build --locked --release --manifest-path dev-bins/Cargo.toml -p agave-ledger-tool > /build/build-$variant.log 2>&1
    cp $CARGO_TARGET_DIR/release/agave-ledger-tool /build/bin/ledger-$variant
    if [[ $variant != baseline ]]; then git apply -R /build/$variant.patch; fi
done
sha256sum /build/bin/ledger-* > /build/binary-hashes.txt
echo complete > /build/build.complete
