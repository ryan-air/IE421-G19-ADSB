#!/usr/bin/env bash
# compare-positions.sh: position-by-position comparison of the new decoder
# with readsb on the same synthetic frames (see compare_positions.py).
#
#   bench/legacy/compare-positions.sh [AIRCRAFT] [SECONDS] [SEED]    # default 300 90 5
#   FIX=1 bench/legacy/compare-positions.sh ...   # new decoder with --fix (single-bit repair)
#   REC=x.adsbrec RECEIVER=LAT,LON bench/legacy/compare-positions.sh   # an existing recording
#       (real traffic, e.g. from adsb-beast-import); fed at 1x, so it takes as long as
#       the recording; results in bench/legacy/out/positions-<name>[-fix]/
#
# Runs in the benchmark image (readsb v3.16.21): the recording is fed to
# readsb in real time (SBS output tapped, as in the baseline benchmark) and
# replayed through adsb-replay --out. Results in bench/legacy/out/positions-nN/.
set -euo pipefail
FIX="${FIX:-0}"
N="${1:-300}"; DUR="${2:-90}"; SEED="${3:-5}"
REC="${REC:-}"; RECEIVER="${RECEIVER:-40.0392,-88.2781}"  # default: the generator's receiver (Willard Airport)
HERE="$(cd "$(dirname "$0")" && pwd)"

if [[ "${IN_BENCH_IMAGE:-0}" != 1 ]]; then
  ROOT="$(cd "$HERE/../.." && pwd)"
  OUT="$HERE/out/positions-n$N"
  recmount=()
  if [[ -n "$REC" ]]; then
    [[ -f "$REC" ]] || { echo "no such recording: $REC" >&2; exit 1; }
    OUT="$HERE/out/positions-$(basename "$REC" .adsbrec)"
    REC="$(cd "$(dirname "$REC")" && pwd)/$(basename "$REC")"
    recmount=(-v "$REC":/rec.adsbrec:ro)
  fi
  [[ "$FIX" == 1 ]] && OUT="$OUT-fix"
  # The output directory is deleted and recreated: never when it holds the
  # input (e.g. REC=out/positions-eve/eve.adsbrec), by path or through a
  # symlink on either side.
  if [[ -n "$REC" ]]; then
    real() { python3 -c 'import os, sys; print(os.path.realpath(sys.argv[1]))' "$1"; }
    for r in "$REC" "$(real "$REC")"; do
      for o in "$OUT" "$(real "$OUT")"; do
        if [[ "$r" == "$o" || "$r" == "$o"/* ]]; then
          echo "the recording $REC is inside the output directory $OUT, which this script deletes: move it first" >&2
          exit 1
        fi
      done
    done
    REC="$(real "$REC")"
    recmount=(-v "$REC":/rec.adsbrec:ro)
  fi
  rm -rf "$OUT" && mkdir -p "$OUT"
  "$HERE/extract-fall2025.sh" "${FALL2025_REF:-fall2025-final}" >/dev/null  # the image build needs it
  (cd "$HERE" && docker compose build --quiet bench)
  image="$(cd "$HERE" && docker compose config --images | grep -E -- "-bench$" | head -1)"  # (lists every service)
  docker run --rm -e IN_BENCH_IMAGE=1 -e FIX="$FIX" -e REC="${REC:+/rec.adsbrec}" -e RECEIVER="$RECEIVER" \
    -v "$ROOT":/repo:ro -v "$OUT":/w ${recmount[@]+"${recmount[@]}"} --entrypoint bash "$image" \
    /repo/bench/legacy/compare-positions.sh "$N" "$DUR" "$SEED"
  [[ -n "$REC" ]] && ln -sf "$REC" "$OUT/t.adsbrec"   # not copied: real recordings are large
  python3 "$HERE/compare_positions.py" "$OUT" | tee "$OUT/summary.txt"
  exit 0
fi

# --- inside the image --------------------------------------------------------
cmake -S /repo/core -B /tmp/core-build -G Ninja -DCMAKE_BUILD_TYPE=Release \
      -DADSB_BUILD_TESTS=OFF -DADSB_BUILD_BENCH=OFF >/dev/null
cmake --build /tmp/core-build --target adsb-synth adsb-replay >/dev/null
T=/tmp/core-build/tools
if [[ -n "$REC" ]]; then
  cp "$REC" /tmp/t.adsbrec
else
  "$T/adsb-synth" -o /tmp/t.adsbrec --aircraft "$N" --duration "$DUR" --seed "$SEED" --truth /w/truth.csv
  cp /tmp/t.adsbrec /w/t.adsbrec
fi
fix=(); [[ "$FIX" == 1 ]] && fix=(--fix)
"$T/adsb-replay" /tmp/t.adsbrec ${fix[@]+"${fix[@]}"} --out /w/new.bin --hash-only >/dev/null

readsb --net-only --net-bi-port 30004 --net-sbs-port 30003 --lat "${RECEIVER%%,*}" --lon "${RECEIVER#*,}" --quiet >/w/readsb.log 2>&1 &
RSB=$!
for _ in $(seq 1 100); do nc -z 127.0.0.1 30003 2>/dev/null && break; sleep 0.1; done
python3 /repo/bench/legacy/probe.py sbs --out /w/sbs.csv &
PROBE=$!
sleep 0.5
python3 /repo/bench/legacy/feeder.py /tmp/t.adsbrec --meta /w/feed.json
sleep 3   # readsb flushes its output every 50 ms; let the last positions arrive
kill "$PROBE" "$RSB" 2>/dev/null || true
wait 2>/dev/null || true
