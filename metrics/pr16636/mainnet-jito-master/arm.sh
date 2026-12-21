#!/usr/bin/env bash
# One measurement arm on the live validator:
#   deploy bin-<variant> (if not already running), wait for catch-up, warm up,
#   record N perf captures of the unified-scheduler handler threads, export the
#   store/replay datapoints from the journal, and analyze.
# usage: arm.sh <variant>      env: RUN N DUR GAP WARM FREQ THREADS
set -euo pipefail
V=$1
N=${N:-12}
DUR=${DUR:-90}
GAP=${GAP:-210}
WARM=${WARM:-1200}
FREQ=${FREQ:-3999}
THREADS=${THREADS:-^(solScHandle|solReplayStage)}
W=/srv/pr16636-jito-master
RUN=${RUN:-$V}
R=$W/runs/$RUN
[[ ! -e $R/captures.txt ]] || { echo "$R already has captures" >&2; exit 1; }
mkdir -p "$R"

log() { echo "$(date -u +%FT%TZ) $*" | tee -a "$R/arm.log"; }
rpc() {
  local params=${3:+,\"params\":$3}
  curl -s -m5 -H 'Content-Type: application/json' \
    -d "{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"$2\"$params}" "$1" || true
}
slot() {
  rpc "$1" getSlot '[{"commitment":"processed"}]' |
    python3 -c 'import sys,json;print(json.load(sys.stdin)["result"])' 2>/dev/null || echo -1
}
lag() {
  local ours theirs
  ours=$(slot http://127.0.0.1:8899)
  theirs=$(slot https://api.mainnet-beta.solana.com)
  if ((ours < 0 || theirs < 0)); then echo 9999; else echo $((theirs - ours)); fi
}
healthy() { rpc http://127.0.0.1:8899 getHealth | grep -q '"result":"ok"'; }

[[ -x "$W/bin-$V/agave-validator" ]]
want_sha=$(sha256sum "$W/bin-$V/agave-validator" | cut -d' ' -f1)
D=$(dirname "$(systemctl show -P ExecStop solana-validator | sed 's/.*path=\([^ ;]*\).*/\1/')")
BK=/opt/validator.backup
if [[ ! -e $BK ]]; then
  sudo cp -a /opt/validator "$BK"
  log "backed up the install dir to $BK"
fi

cur_sha=$(sha256sum "$D/agave-validator" | cut -d' ' -f1)
if [[ $cur_sha != "$want_sha" ]]; then
  log "waiting for restart window (installing $V into $D)"
  agave-validator -l /solana/ledger wait-for-restart-window --min-idle-time 5 >> "$R/restart-window.log" 2>&1
  log "stopping validator"
  sudo systemctl stop solana-validator
  sudo cp "$W/bin-$V"/* "$D"/
  sudo systemctl start solana-validator
  log "started; $D/agave-validator sha256 $(sha256sum "$D/agave-validator" | cut -d' ' -f1)"
fi
date +%s > "$R/restart.epoch"

sleep 60
until healthy && (($(lag) < 8)); do sleep 30; done
log "caught up (lag $(lag)); warming up ${WARM}s"
date +%s > "$R/caughtup.epoch"
sleep "$WARM"

pid=$(systemctl show -P MainPID solana-validator)
exe=$(readlink -f "/proc/$pid/exe")
cat > "$R/meta.json" <<JSON
{"variant": "$V", "run": "$RUN", "pid": $pid, "exe": "$exe", "version": "$("$exe" --version)",
 "sha256": "$(sha256sum "$exe" | cut -d' ' -f1)", "freq": $FREQ, "dur": $DUR, "gap": $GAP,
 "warm": $WARM, "n": $N, "threads": "$THREADS", "host": "$(hostname)"}
JSON
[[ $(sha256sum "$exe" | cut -d' ' -f1) == "$want_sha" ]] || { log "running binary is not $V"; exit 1; }

# One whole-process capture to see which threads store accounts.
t0=$(date +%s.%N)
sudo -n perf record -q -F 499 -g --call-graph fp -p "$pid" -o "$R/perf-all.data" -- sleep 20 > "$R/perf-all.log" 2>&1 || true
t1=$(date +%s.%N)
echo "all $t0 $t1" > "$R/capture-all.txt"
sleep 60

: > "$R/captures.txt"
for i in $(seq 1 "$N"); do
  l0=$(lag)
  tids=$(ps -L -o tid=,comm= -p "$pid" | awk -v re="$THREADS" '$2 ~ re {print $1}' | paste -sd,)
  t0=$(date +%s.%N)
  sudo -n perf record -q -F "$FREQ" -g --call-graph fp -t "$tids" -o "$R/perf-$i.data" -- sleep "$DUR" > "$R/perf-$i.log" 2>&1 || log "perf $i failed"
  t1=$(date +%s.%N)
  l1=$(lag)
  echo "$i $t0 $t1 $l0 $l1 $(tr , '\n' <<< "$tids" | wc -l)" >> "$R/captures.txt"
  log "capture $i done (lag $l0 -> $l1)"
  if ((i < N)); then sleep "$GAP"; fi
done
date +%s > "$R/end.epoch"

sudo journalctl -u solana-validator --since "@$(cat "$R/restart.epoch")" --until "@$(cat "$R/end.epoch")" -o cat |
  grep -E 'datapoint: (accounts_db_store_accounts_unfrozen|replay-slot-stats) ' > "$R/datapoints.log" || true
log "exported $(wc -l < "$R/datapoints.log") datapoints"
nice -n 19 python3 "$W/analyze-mainnet.py" "$R" > "$R/analysis.json" 2> "$R/analysis.err" || log "analysis failed"
log "done"
