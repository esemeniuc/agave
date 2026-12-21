#!/bin/bash
# Runs the write-cache bench for both arms, interleaved, then counter passes under perf stat.
# usage: run-bench.sh <bin dir> <out dir>
# env:
#   CONFIGS    newline-separated "shape batch threads accounts_per_slot" (default below)
#   CPUS_1, CPUS_4, CPUS_8   taskset lists for 1, 4 and 8 threads
#   REPS (timing runs per arm and config), CTR_REPS (counter runs per arm, config and event set)
#   SLOTS, WARMUP, NICE
#   EVENT_SETS newline-separated perf event lists; empty skips counters
set -euo pipefail
bin=$1 out=$2
mkdir -p "$out"
REPS=${REPS:-10} CTR_REPS=${CTR_REPS:-3} SLOTS=${SLOTS:-10000} WARMUP=${WARMUP:-500} NICE=${NICE:-0}
CONFIGS=${CONFIGS:-$'rewards 1206 1 1206\ncommit 2 1 1200\ncommit 2 4 1200'}
EVENT_SETS=${EVENT_SETS:-}
arms=(baseline pr16636)
cpus_for() { local v="CPUS_$1"; echo "${!v}"; }
mapfile -t configs <<< "$CONFIGS"
mapfile -t event_sets <<< "$EVENT_SETS"

run() { # arm shape batch threads aps -> json line
    local arm=$1 shape=$2 batch=$3 threads=$4 aps=$5
    nice -n "$NICE" taskset -c "$(cpus_for "$threads")" "$bin/bench-$arm" "$shape" "$batch" "$threads" "$SLOTS" "$aps" "$WARMUP"
}

{ date -u +%FT%TZ; uname -r; lscpu | grep -E "Model name"; sha256sum "$bin"/bench-*; env | grep -E '^(CONFIGS|CPUS_|REPS|CTR_REPS|SLOTS|WARMUP|NICE|EVENT_SETS)=' | sort; } > "$out/environment.txt" 2>&1 || true

# Timing: alternate which arm runs first on each rep, so drift hits both arms alike.
: > "$out/timing.jsonl"
for rep in $(seq 1 "$REPS"); do
    for cfg in "${configs[@]}"; do
        read -r shape batch threads aps <<< "$cfg"
        order=("${arms[@]}"); (( rep % 2 == 0 )) && order=(pr16636 baseline)
        for arm in "${order[@]}"; do
            r=$(run "$arm" "$shape" "$batch" "$threads" "$aps")
            echo "{\"arm\":\"$arm\",\"rep\":$rep,\"run\":$r}" >> "$out/timing.jsonl"
        done
        if (( rep <= 3 )); then
            r=$(run baseline none "$batch" "$threads" "$aps")
            echo "{\"arm\":\"none\",\"rep\":$rep,\"run\":$r,\"for\":\"$shape\"}" >> "$out/timing.jsonl"
        fi
    done
done

# Counters, enabled only while a slot's stores run.
[[ -z ${EVENT_SETS} ]] && { echo complete > "$out/complete"; exit 0; }
ctl_fifo=$out/.perf-ctl ack_fifo=$out/.perf-ack
rm -f "$ctl_fifo" "$ack_fifo"; mkfifo "$ctl_fifo" "$ack_fifo"
exec {ctl}<>"$ctl_fifo" {ack}<>"$ack_fifo"
mkdir -p "$out/counters"
for rep in $(seq 1 "$CTR_REPS"); do
    for cfg in "${configs[@]}"; do
        read -r shape batch threads aps <<< "$cfg"
        for arm in baseline pr16636 none; do
            s=$shape bin_arm=$arm
            [[ $arm == none ]] && { s=none; bin_arm=baseline; (( rep > 1 )) && continue; }
            for i in "${!event_sets[@]}"; do
                f="$out/counters/$shape-$batch-$threads-$arm-set$i-rep$rep.csv"
                PERF_CTL_FD=$ctl PERF_ACK_FD=$ack perf stat -D -1 --control "fd:$ctl,$ack" -x, -o "$f" \
                    -e "${event_sets[$i]}" -- nice -n "$NICE" taskset -c "$(cpus_for "$threads")" \
                    "$bin/bench-$bin_arm" "$s" "$batch" "$threads" "$SLOTS" "$aps" "$WARMUP" > "$f.json" \
                    2> >(grep -v '^Events \(en\|dis\)abled$' >&2)
            done
        done
    done
done
rm -f "$ctl_fifo" "$ack_fifo"
echo complete > "$out/complete"
