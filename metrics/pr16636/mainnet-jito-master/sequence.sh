#!/usr/bin/env bash
# jito master: baseline -> patched -> baseline -> patched; ends on patched.
set -euo pipefail
cd /srv/pr16636-jito-master
echo "start $(date -u +%FT%TZ)" > sequence.status
RUN=baseline-a N=10 GAP=150 bash arm.sh baseline; echo "baseline-a $(date -u +%FT%TZ)" >> sequence.status
RUN=pr16636-a N=10 GAP=150 bash arm.sh pr16636; echo "pr16636-a $(date -u +%FT%TZ)" >> sequence.status
RUN=baseline-b N=10 GAP=150 bash arm.sh baseline; echo "baseline-b $(date -u +%FT%TZ)" >> sequence.status
RUN=pr16636-b N=10 GAP=150 bash arm.sh pr16636; echo "pr16636-b $(date -u +%FT%TZ)" >> sequence.status
echo "all done $(date -u +%FT%TZ)" >> sequence.status
