#!/usr/bin/env bash
# check-sic.sh: end-to-end checks of adsb-sic (offline successive
# interference cancellation) on an adsb-iqsynth scene whose transmissions
# are known.
#
#   scripts/check-sic.sh BUILD_DIR
#
# BUILD_DIR holds tools/adsb-iqsynth, tools/adsb-demod, tools/adsb-sic and
# tools/adsb-replay.
#   * control (--no-cancel), cs16 and cu8: pass 1 is byte for byte
#     adsb-demod's output and pass 2 adds nothing
#   * cancellation adds >= 4% matched messages, at most 3 more false
#     decodes than adsb-demod and no false DF17
#   * --erasures adds no false DF17 and loses nothing, also at 6 MS/s
#   * --recording: the --beast frames as an .adsbrec v2, erasure frames
#     flagged repaired, and adsb-replay treats every flagged frame as
#     changed upstream; with --no-cancel the frames are adsb-demod's
#   * cf32 at +-1000 is refused, and with --clip-level 990 gives the same
#     frames as the file at +-1
#   * replies planted 6 dB under decoded DF17s (sic-plant.py): adsb-demod
#     finds almost none, adsb-sic >= 60%
#   * --modeac runs and cancels Mode A/C donors
#   * out-of-range options are refused
set -euo pipefail

BUILD="${1:?usage: check-sic.sh BUILD_DIR}"
SYNTH="$BUILD/tools/adsb-iqsynth"
DEMOD="$BUILD/tools/adsb-demod"
SIC="$BUILD/tools/adsb-sic"
REPLAY="$BUILD/tools/adsb-replay"
HERE="$(cd "$(dirname "$0")" && pwd)"
for t in "$SYNTH" "$DEMOD" "$SIC" "$REPLAY"; do
  [[ -x "$t" ]] || { echo "missing $t (build with ADSB_BUILD_TOOLS=ON)" >&2; exit 2; }
done

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
PASS=0
FAIL=0
ok() { echo "PASS $*"; PASS=$((PASS + 1)); }
bad() { echo "FAIL $*"; FAIL=$((FAIL + 1)); }

# score FILE KEY: matched, false or false17 of a Beast file against the truth.
score() {
  python3 "$HERE/iq-score.py" "$WORK/s.sigmf-meta" "$1" --json | python3 -c '
import json, sys
d = json.load(sys.stdin)
k = sys.argv[1]
print(d["timing"]["matched"] if k == "matched" else d["false"] if k == "false" else d["false_by_df"].get("DF17", 0))' "$2"
}

"$SYNTH" -o "$WORK/s" --format cs16 --aircraft 300 --duration 6 --tail 1 --seed 11 > /dev/null 2>&1
"$DEMOD" "$WORK/s.sigmf-meta" --beast "$WORK/base.beast" 2> /dev/null

"$SIC" "$WORK/s.sigmf-meta" --no-cancel --primary "$WORK/c.primary" --additions "$WORK/c.add" 2> "$WORK/c.log"
if cmp -s "$WORK/base.beast" "$WORK/c.primary" && [[ ! -s "$WORK/c.add" ]]; then
  ok "control: pass 1 == adsb-demod, no additions"
else
  bad "control differs (see $(tail -2 "$WORK/c.log"))"
fi

# Pass 2 must read pass 1's own magnitudes where nothing was subtracted:
# with cu8 (scale 1/127.5) any other route differs in the last bit.
"$SYNTH" -o "$WORK/u" --format cu8 --aircraft 300 --duration 6 --tail 1 --seed 11 > /dev/null 2>&1
"$DEMOD" "$WORK/u.sigmf-meta" --beast "$WORK/u.base" 2> /dev/null
"$SIC" "$WORK/u.sigmf-meta" --no-cancel --primary "$WORK/u.primary" --additions "$WORK/u.add" 2> /dev/null
if cmp -s "$WORK/u.base" "$WORK/u.primary" && [[ ! -s "$WORK/u.add" ]]; then
  ok "control on cu8: pass 1 == adsb-demod, no additions"
else
  bad "control on cu8 differs ($(wc -c < "$WORK/u.add") bytes added)"
fi

"$SIC" "$WORK/s.sigmf-meta" --beast "$WORK/sic.beast" --donor-csv "$WORK/donors.csv" 2> "$WORK/sic.log"
bm=$(score "$WORK/base.beast" matched); bf=$(score "$WORK/base.beast" false)
sm=$(score "$WORK/sic.beast" matched); sf=$(score "$WORK/sic.beast" false); s17=$(score "$WORK/sic.beast" false17)
echo "    matched: adsb-demod $bm, adsb-sic $sm; false: $bf -> $sf (DF17 $s17)"
(( sm * 100 >= bm * 104 )) && ok "cancellation adds >= 4% matched messages" || bad "matched $bm -> $sm"
(( sf <= bf + 3 && s17 == 0 )) && ok "at most 3 more false decodes, no false DF17" || bad "false $bf -> $sf, DF17 $s17"

"$SIC" "$WORK/s.sigmf-meta" --erasures --beast "$WORK/er.beast" --recording "$WORK/er.adsbrec" 2> "$WORK/er.log"
em=$(score "$WORK/er.beast" matched); e17=$(score "$WORK/er.beast" false17)
echo "    --erasures: matched $em, false DF17 $e17 ($(grep -o 'erasure [0-9]*' "$WORK/er.log" | tail -1))"
(( e17 == 0 && em >= sm )) && ok "--erasures: no false DF17, nothing lost" || bad "--erasures matched $em false17 $e17"

# --recording holds the --beast frames (same radio times and payloads), with
# every erasure frame flagged repaired and nothing else flagged repaired
# (the demodulator does not repair by default), and the demodulator's
# weak-bit flips flagged as such.
ner=$(grep -o 'erasure [0-9]*)' "$WORK/er.log" | grep -o '[0-9]*' || echo 0)
cat > "$WORK/same.py" << 'PYEOF'
# same.py HERE BEAST ADSBREC: "same records repaired flagged sorted"
import collections, sys
sys.path.insert(0, sys.argv[1])
from adsbrec import REPAIRED, BITS_FLIPPED, Recording
from beast_frames import parse_beast
beast = parse_beast(open(sys.argv[2], "rb").read())
recs = list(Recording.open(sys.argv[3]))
same = collections.Counter(beast) == collections.Counter((r.radio_ts, r.payload.hex().upper()) for r in recs)
rx = [r.rx_ns for r in recs]
print(int(same and len(recs) > 0), len(recs), sum(1 for r in recs if r.flags & REPAIRED),
      sum(1 for r in recs if r.flags & (REPAIRED | BITS_FLIPPED)), int(rx == sorted(rx)))
PYEOF
read -r rsame rn rrep rflag _ < <(python3 "$WORK/same.py" "$HERE" "$WORK/er.beast" "$WORK/er.adsbrec")
echo "    --recording: $rn records, $rrep repaired (erasure additions $ner), $rflag flagged"
(( rsame == 1 && ner > 0 && rrep == ner && rflag > rrep )) &&
  ok "--recording: the --beast frames, erasure frames flagged repaired, weak-bit flips flagged" ||
  bad "--recording: same $rsame, repaired $rrep vs erasure $ner"
up=$("$REPLAY" "$WORK/er.adsbrec" | grep -o '^upstream *[0-9]*' | grep -o '[0-9]*$' || echo 0)
(( up == rflag && up > 0 )) && ok "adsb-replay counts every flagged frame as changed upstream ($up)" ||
  bad "adsb-replay upstream $up, flagged $rflag"
"$SIC" "$WORK/s.sigmf-meta" --no-cancel --recording "$WORK/c.adsbrec" 2> /dev/null
read -r csame _ _ _ csorted < <(python3 "$WORK/same.py" "$HERE" "$WORK/base.beast" "$WORK/c.adsbrec")
(( csame == 1 && csorted == 1 )) && ok "--no-cancel --recording holds adsb-demod's frames, in rx_ns order" ||
  bad "--no-cancel recording: same $csame, sorted $csorted"

# The erasure search must follow the sample rate (half-chips are 0.5 spu).
"$SYNTH" -o "$WORK/r6" --format cs16 --aircraft 300 --duration 3 --rate 6000000 --seed 11 > /dev/null 2>&1
"$SIC" "$WORK/r6.sigmf-meta" --erasures --beast "$WORK/r6.beast" 2> "$WORK/r6.log"
r6=$(grep -o 'erasure [0-9]*)' "$WORK/r6.log" | grep -o '[0-9]*' || echo 0)
r617=$(python3 "$HERE/iq-score.py" "$WORK/r6.sigmf-meta" "$WORK/r6.beast" --json |
  python3 -c 'import json, sys; print(json.load(sys.stdin)["false_by_df"].get("DF17", 0))')
(( r6 > 0 && r617 == 0 )) && ok "--erasures at 6 MS/s finds frames ($r6), no false DF17" || bad "--erasures at 6 MS/s: $r6 frames, $r617 false DF17"

python3 "$HERE/sic-plant.py" plant "$WORK/s.sigmf-data" cs16 "$WORK/donors.csv" 6 "$WORK/p.cs16" "$WORK/p.csv" --min-snr 20
"$DEMOD" "$WORK/p.cs16" --format cs16 --rate 2400000 --beast "$WORK/p.base" 2> /dev/null
"$SIC" "$WORK/p.cs16" --format cs16 --beast "$WORK/p.sic" 2> /dev/null
read -r _ pb < <(python3 "$HERE/sic-plant.py" score "$WORK/p.csv" "$WORK/p.base")
read -r _ ps < <(python3 "$HERE/sic-plant.py" score "$WORK/p.csv" "$WORK/p.sic")
echo "    planted 6 dB under a donor: adsb-demod $pb, adsb-sic $ps"
total=${pb#*/}
(( ${pb%/*} * 100 <= total && ${ps%/*} * 100 >= total * 60 )) && ok "planted replies: demod <= 1%, sic >= 60%" ||
  bad "planted: demod $pb, sic $ps"

"$SYNTH" -o "$WORK/ac" --format cs16 --aircraft 100 --duration 3 --seed 5 --modeac-rate 1000 > /dev/null 2>&1
"$SIC" "$WORK/ac.sigmf-meta" --modeac --beast "$WORK/ac.beast" 2> "$WORK/ac.log"
acd=$(grep -o 'Mode A/C donors [0-9]*' "$WORK/ac.log" | grep -o '[0-9]*$' || echo 0)
(( acd > 0 )) && ok "--modeac cancels Mode A/C donors ($acd)" || bad "no Mode A/C donors"

# cf32 is taken at its own scale: at +-1000 nearly every sample is above the
# 0.99 clip level, so the run is refused; with --clip-level in the file's
# units it finds the same frames (times and payloads) as the file at +-1.
"$SYNTH" -o "$WORK/f" --format cf32 --aircraft 300 --duration 2 --tail 1 --seed 11 > /dev/null 2>&1
python3 -c '
import array, sys
a = array.array("f")
a.frombytes(open(sys.argv[1], "rb").read())
open(sys.argv[2], "wb").write(array.array("f", (v * 1000.0 for v in a)).tobytes())' "$WORK/f.sigmf-data" "$WORK/big.cf32"
"$SIC" "$WORK/f.sigmf-meta" --beast "$WORK/f1.beast" 2> /dev/null
brc=0
"$SIC" "$WORK/big.cf32" --format cf32 --rate 2400000 --beast "$WORK/big.beast" 2> "$WORK/big.log" || brc=$?
grep -q 'not scaled to +-1' "$WORK/big.log" && (( brc == 2 )) && [[ ! -e "$WORK/big.beast" ]] &&
  ok "cf32 at +-1000 is refused" || bad "cf32 at +-1000: exit $brc, $(tail -1 "$WORK/big.log")"
"$SIC" "$WORK/big.cf32" --format cf32 --rate 2400000 --clip-level 990 --beast "$WORK/big2.beast" 2> /dev/null
if python3 -c '
import sys
sys.path.insert(0, sys.argv[1])
from beast_frames import parse_beast
a = parse_beast(open(sys.argv[2], "rb").read())
b = parse_beast(open(sys.argv[3], "rb").read())
sys.exit(0 if a == b and len(a) > 0 else 1)' "$HERE" "$WORK/f1.beast" "$WORK/big2.beast"
then ok "cf32 at +-1000 with --clip-level 990 == the file at +-1"; else bad "cf32 at +-1000 with --clip-level 990 differs"; fi

refused=0
for o in "--taps 9" "--max-erasures 25" "--weak-bits 3" "--seg-us -1" "--huber 0" "--clip-level 0"; do
  # shellcheck disable=SC2086
  if "$SIC" "$WORK/s.sigmf-meta" $o > /dev/null 2>&1; then echo "    accepted: $o"; else refused=$((refused + 1)); fi
done
(( refused == 6 )) && ok "out-of-range options are refused" || bad "only $refused of 6 bad options refused"

echo "passed $PASS, failed $FAIL"
[[ $FAIL -eq 0 ]]
