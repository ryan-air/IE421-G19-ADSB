#!/usr/bin/env bash
# check-iq.sh: end-to-end checks of the synthetic IQ generator
# (adsb-iqsynth, README_UPDATES.md §22.4), with readsb as an independent
# decoder.
#
#   scripts/check-iq.sh BUILD_DIR [READSB]
#
# BUILD_DIR holds tools/adsb-iqsynth. READSB (or $READSB, or readsb on PATH)
# is a readsb binary; it only needs the ifile input (build with RTLSDR=no).
#
# Checks:
#   * output does not depend on the thread count; every format has the
#     expected size; the SigMF metadata is valid JSON with one annotation per
#     rendered message
#   * a mounted transmit antenna changes the samples and annotated power
#     independently of the payload, arrival time and Doppler
#   * enabling the ground ray's Doppler changes the IQ without moving
#     packet arrivals and exposes the independently shifted path in SigMF
#   * readsb decodes the cu8 (UC8) and cs16 (SC16) files: clean messages at
#     15-30 dB SNR at >= 97% (stronger ones clip at the default gain), no
#     false DF17 and few other false decodes, every timestamp within one sample of the truth (readsb's
#     Beast output, matched by hex and time)
#   * receiver clock error (ppm), DC offset and IQ imbalance do not break
#     decoding; strong multipath costs decodes, and readsb also decodes some
#     echoes (the same message, microseconds later)
#   * the gain trade-off: high gain loses the nearby ground traffic to
#     clipping, low gain decodes it
set -euo pipefail

BUILD="${1:?usage: check-iq.sh BUILD_DIR [READSB]}"
SYNTH="$BUILD/tools/adsb-iqsynth"
READSB="${2:-${READSB:-$(command -v readsb || true)}}"
HERE="$(cd "$(dirname "$0")" && pwd)"
SCORE="$HERE/iq-score.py"
[[ -x "$SYNTH" ]] || { echo "missing $SYNTH (build with ADSB_BUILD_TOOLS=ON)" >&2; exit 2; }
[[ -n "$READSB" && -x "$READSB" ]] || { echo "need readsb: pass its path or set READSB" >&2; exit 2; }

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
PASS=0
FAIL=0
ok() { echo "PASS $*"; PASS=$((PASS + 1)); }
bad() { echo "FAIL $*"; FAIL=$((FAIL + 1)); }

# readsb's Beast output with sample-clock timestamps, via a TCP connector to
# a one-shot listener (readsb connects to it, sends, exits at end of file).
decode() {  # decode DATA FORMAT OUT
  local data="$1" fmt="$2" out="$3" portfile="$WORK/port"
  rm -f "$portfile"
  python3 - "$out" "$portfile" <<'EOF' &
import socket, sys
s = socket.socket()
s.bind(("127.0.0.1", 0))
s.listen(1)
s.settimeout(60)
open(sys.argv[2] + ".tmp", "w").write(str(s.getsockname()[1]))
import os
os.rename(sys.argv[2] + ".tmp", sys.argv[2])
c, _ = s.accept()
c.settimeout(60)
with open(sys.argv[1], "wb") as f:
    while True:
        b = c.recv(65536)
        if not b:
            break
        f.write(b)
EOF
  local listener=$!
  for _ in $(seq 100); do [[ -f "$portfile" ]] && break; sleep 0.05; done
  "$READSB" --device-type ifile --ifile "$data" --iformat "$fmt" --no-fix --net \
    --net-connector "127.0.0.1,$(cat "$portfile"),beast_out" --quiet >"$out.log" 2>&1 || true
  wait "$listener"
}

echo "== determinism and formats"
"$SYNTH" -o "$WORK/t1" --aircraft 60 --duration 2 --threads 1 --seed 7 >/dev/null
"$SYNTH" -o "$WORK/t4" --aircraft 60 --duration 2 --threads 4 --seed 7 >/dev/null
if cmp -s "$WORK/t1.sigmf-data" "$WORK/t4.sigmf-data" && cmp -s "$WORK/t1.sigmf-meta" "$WORK/t4.sigmf-meta"; then
  ok "1 and 4 threads give identical files"
else
  bad "output depends on the thread count"
fi
"$SYNTH" --data - --no-meta --aircraft 60 --duration 2 --seed 7 2>/dev/null >"$WORK/stdout.data"
cmp -s "$WORK/t1.sigmf-data" "$WORK/stdout.data" && ok "--data - streams the same bytes" || bad "--data - differs"
samples=$(python3 -c "import json;print(json.load(open('$WORK/t1.sigmf-meta'))['global']['adsb:stats']['samples'])")
for f in cu8:2 cs8:2 cs16:4 cf32:8; do
  name="${f%%:*}"; bps="${f##*:}"
  "$SYNTH" --data "$WORK/f.$name" --no-meta --format "$name" --aircraft 60 --duration 2 --seed 7 >/dev/null
  size=$(wc -c <"$WORK/f.$name" | tr -d ' ')
  [[ "$size" == $((samples * bps)) ]] && ok "$name: $size bytes = $samples samples x $bps" || bad "$name size $size"
done
if python3 - "$WORK/t1.sigmf-meta" <<'EOF'
import json, sys
m = json.load(open(sys.argv[1]))
g = m["global"]
assert g["core:datatype"] == "cu8" and g["core:version"] == "1.0.0" and g["core:sample_rate"] == 2.4e6
assert m["captures"][0]["core:frequency"] == 1090e6
a = m["annotations"]
assert len(a) == g["adsb:stats"]["rendered"] > 0
assert all(x["core:sample_start"] <= x["adsb:sample_pos"] < x["core:sample_start"] + x["core:sample_count"] for x in a)
assert [x["core:sample_start"] for x in a] == sorted(x["core:sample_start"] for x in a)
assert len(g["adsb:transmitters"]) == 60
EOF
then ok "SigMF metadata valid"; else bad "SigMF metadata"; fi

echo "== aircraft transmit antenna"
"$SYNTH" -o "$WORK/tx-omni" --aircraft 60 --duration 2 --seed 7 --max-range 20 --min-snr -100 >/dev/null
"$SYNTH" -o "$WORK/tx-top" --aircraft 60 --duration 2 --seed 7 --max-range 20 --min-snr -100 \
  --tx-antenna top --tx-shadow 20 >/dev/null
if ! cmp -s "$WORK/tx-omni.sigmf-data" "$WORK/tx-top.sigmf-data" &&
    python3 - "$WORK/tx-omni.sigmf-meta" "$WORK/tx-top.sigmf-meta" <<'EOF'
import json, sys
with open(sys.argv[1]) as f:
    omni = json.load(f)
with open(sys.argv[2]) as f:
    top = json.load(f)
assert top["global"]["adsb:tx_antenna"] == {"mount": "top", "shadow_db": 20}
before, after = omni["annotations"], top["annotations"]
assert len(before) == len(after) > 0
assert any(frame["adsb:tx_antenna_gain_db"] < -1 for frame in after)
for a, b in zip(before, after):
    for key in ("adsb:hex", "adsb:sample_pos", "adsb:doppler_hz"):
        assert a[key] == b[key]
    assert abs(b["adsb:power_dbm"] - a["adsb:power_dbm"] - b["adsb:tx_antenna_gain_db"]) < 0.011
EOF
then ok "transmit mounting changes the IQ and power truth"; else bad "transmit antenna model"; fi

echo "== terrain shadowing"
python3 - "$WORK" <<'EOF'
from pathlib import Path
import sys

out = Path(sys.argv[1])
header = "ncols 81\nnrows 81\nxllcorner -89.291\nyllcorner 39.027\ncellsize 0.025\n"
for name, peak in (("flat", 230), ("ridge", 1200)):
    rows = [" ".join([str(peak if row == 34 else 230)] * 81) for row in range(81)]
    (out / (name + ".asc")).write_text(header + "\n".join(rows) + "\n")
EOF
SCENE=(--aircraft 75 --duration 2 --max-range 45 --seed 421 --min-snr -100)
"$SYNTH" -o "$WORK/no-terrain" "${SCENE[@]}" --threads 1 >/dev/null
for scene in flat ridge; do
  "$SYNTH" -o "$WORK/$scene" "${SCENE[@]}" --terrain "$WORK/$scene.asc" --threads 1 >/dev/null
done
"$SYNTH" -o "$WORK/ridge-many" "${SCENE[@]}" --terrain "$WORK/ridge.asc" --threads 4 >/dev/null
if cmp -s "$WORK/no-terrain.sigmf-data" "$WORK/flat.sigmf-data" &&
   cmp -s "$WORK/ridge.sigmf-data" "$WORK/ridge-many.sigmf-data" &&
   cmp -s "$WORK/ridge.sigmf-meta" "$WORK/ridge-many.sigmf-meta" &&
   ! cmp -s "$WORK/flat.sigmf-data" "$WORK/ridge.sigmf-data" &&
   python3 - "$WORK/flat.sigmf-meta" "$WORK/ridge.sigmf-meta" <<'EOF'
import json, sys

flat, ridge = [json.load(open(path)) for path in sys.argv[1:]]
terrain = ridge["global"]["adsb:terrain"]
assert terrain["direct_covered"] == ridge["global"]["adsb:stats"]["transmissions"]
assert 0 < terrain["direct_attenuated"] < terrain["direct_covered"]
assert len(flat["annotations"]) == len(ridge["annotations"]) == terrain["direct_covered"]
assert max(row["adsb:terrain_loss_db"] for row in ridge["annotations"]) > 20
by_transmission = {(row["adsb:icao"], row["adsb:tx_ns"], row["adsb:hex"]): row for row in flat["annotations"]}
for row in ridge["annotations"]:
    a = by_transmission[row["adsb:icao"], row["adsb:tx_ns"], row["adsb:hex"]]
    assert a["adsb:terrain_loss_db"] == 0
    assert a["adsb:sample_pos"] == row["adsb:sample_pos"]
    assert abs(a["adsb:power_dbm"] - row["adsb:power_dbm"] - row["adsb:terrain_loss_db"]) < 0.011
EOF
then ok "ridge adds deterministic path loss; flat terrain preserves IQ"; else bad "terrain model"; fi

echo "== ground-bounce Doppler"
scene=(--aircraft 60 --duration 2 --seed 7 --max-range 20 --antenna-height 900 --ground-reflection 0.6 --format cs16)
"$SYNTH" -o "$WORK/shared-doppler" "${scene[@]}" >/dev/null
"$SYNTH" -o "$WORK/ground-doppler" "${scene[@]}" --ground-bounce-doppler >/dev/null
if ! cmp -s "$WORK/shared-doppler.sigmf-data" "$WORK/ground-doppler.sigmf-data" &&
    python3 - "$WORK/shared-doppler.sigmf-meta" "$WORK/ground-doppler.sigmf-meta" <<'EOF'
import json, sys
with open(sys.argv[1]) as f:
    shared = json.load(f)
with open(sys.argv[2]) as f:
    ground = json.load(f)
assert ground["global"]["adsb:channel"]["ground_bounce_doppler"]
before, after = shared["annotations"], ground["annotations"]
assert len(before) == len(after) > 0
assert any(abs(path["doppler_hz"] - frame["adsb:doppler_hz"]) > 1
           for frame in after for path in frame["adsb:path_truth"] if path["kind"] == "ground")
for a, b in zip(before, after):
    for key in ("adsb:hex", "adsb:sample_pos", "adsb:power_dbm", "adsb:observed_hz"):
        assert a[key] == b[key]
    paths = b["adsb:path_truth"]
    assert len(paths) == b["adsb:paths"]
    assert paths[0] == {"kind": "direct", "delay_s": 0, "doppler_hz": b["adsb:doppler_hz"]}
EOF
then ok "each ground ray can have its own Doppler"; else bad "ground-bounce Doppler"; fi

echo "== scheduled collisions and refraction"
schedule="$HERE/../../bench/iq-scenarios/collision-and-horizon.csv"
scene=(--scenario "$schedule" --duration 2 --tail 1 --format cs16 --full-scale -43
       --tx-jitter-sd 0 --ground-bounce-doppler --ground-reflection 0.35 --reflector 40.06,-88.25,250,18)
"$SYNTH" -o "$WORK/scheduled" "${scene[@]}" >/dev/null
"$SYNTH" -o "$WORK/refracted" "${scene[@]}" --k-factor 3 >/dev/null
if python3 - "$WORK/scheduled.sigmf-meta" "$WORK/refracted.sigmf-meta" <<'EOF'
import json
import sys

def load(path):
    with open(path) as f:
        return json.load(f)

normal, refracted = map(load, sys.argv[1:])
assert normal["global"]["adsb:traffic_source"] == "schedule"
assert "tx_offset_sd_hz" not in normal["global"]["adsb:generator"]
assert len(normal["global"]["adsb:transmitters"]) == 4
assert normal["global"]["adsb:stats"]["beyond_horizon"] == 1
assert refracted["global"]["adsb:stats"]["beyond_horizon"] == 0
messages = normal["annotations"]
assert len(messages) == 9
assert [i for i, a in enumerate(messages) if a["adsb:collided"]] == [4, 5, 6, 7]
assert messages[0]["adsb:doppler_hz"] < -300 and messages[1]["adsb:doppler_hz"] > 400
assert messages[0]["adsb:tx_offset_hz"] == 120008
assert messages[-1]["adsb:tx_offset_hz"] == 120112
for earlier, later, arrival_gap in [(4, 5, 20), (6, 7, 70)]:
    gap_us = (messages[later]["adsb:sample_pos"] - messages[earlier]["adsb:sample_pos"]) / 2.4
    assert abs(gap_us - arrival_gap) < 0.5
    assert 8 < abs(messages[earlier]["adsb:interferer_db"]) < 10
assert messages[2]["adsb:sample_pos"] == refracted["annotations"][2]["adsb:sample_pos"]
assert refracted["annotations"][2]["adsb:power_dbm"] - messages[2]["adsb:power_dbm"] > 20
assert not any(p["kind"] == "ground" for p in messages[2]["adsb:path_truth"])
assert any(p["kind"] == "ground" for p in refracted["annotations"][2]["adsb:path_truth"])
EOF
then ok "scheduled arrival gaps, drift and refraction agree with scenario truth"; else bad "scheduled scenario truth"; fi

# Fail before opening the output if a caller accidentally edits the DF17 CRC.
sed 's/AF1D1C$/AF1D10/' "$schedule" >"$WORK/bad-crc.csv"
if "$SYNTH" -o "$WORK/invalid" --scenario "$WORK/bad-crc.csv" >"$WORK/invalid.log" 2>&1 ||
    ! grep -q 'valid CRC' "$WORK/invalid.log" || [[ -e "$WORK/invalid.sigmf-data" || -e "$WORK/invalid.sigmf-meta" ]]; then
  bad "invalid scenario is rejected before output"
else
  ok "invalid scenario is rejected before output"
fi

decode "$WORK/refracted.sigmf-data" SC16 "$WORK/refracted.beast"
if python3 "$SCORE" "$WORK/refracted.sigmf-meta" "$WORK/refracted.beast" --df 17 \
    --require "clean>=30:1" --require "false17<=0" --require "timing<=1.0" >"$WORK/refracted.score"; then
  ok "readsb decodes the isolated scheduled replies"
else
  bad "readsb scheduled replies"; cat "$WORK/refracted.score"
fi

echo "== readsb decodes the files"
# readsb's own false decodes (DF11/16/20/21 whose parity noise satisfies,
# about 1 per second here) are allowed up to ~0.5% of the decodes; a false
# DF17 never: its plain CRC would mean the generator sent wrong bits.
REQ=(--require "clean>=15<30:0.97" --require "false<=30" --require "false17<=0" --require "timing<=1.0")
"$SYNTH" -o "$WORK/a" --aircraft 150 --duration 10 --tail 1 --seed 11 >"$WORK/a.log"
decode "$WORK/a.sigmf-data" UC8 "$WORK/a.beast"
if python3 "$SCORE" "$WORK/a.sigmf-meta" "$WORK/a.beast" "${REQ[@]}" >"$WORK/a.score"; then
  ok "cu8: $(head -1 "$WORK/a.score")"
else
  bad "cu8"; cat "$WORK/a.score"
fi
sed 's/^/    /' "$WORK/a.score"

"$SYNTH" -o "$WORK/b" --format cs16 --aircraft 150 --duration 10 --tail 1 --seed 11 >/dev/null
decode "$WORK/b.sigmf-data" SC16 "$WORK/b.beast"
python3 "$SCORE" "$WORK/b.sigmf-meta" "$WORK/b.beast" "${REQ[@]}" >"$WORK/b.score" &&
  ok "cs16: $(head -1 "$WORK/b.score")" || { bad "cs16"; cat "$WORK/b.score"; }

echo "== receiver impairments and multipath"
"$SYNTH" -o "$WORK/c" --aircraft 100 --duration 6 --tail 1 --seed 12 --ppm 40 --dc 0.01,-0.01 \
  --iq-imbalance 0.05,3 >/dev/null
decode "$WORK/c.sigmf-data" UC8 "$WORK/c.beast"
python3 "$SCORE" "$WORK/c.sigmf-meta" "$WORK/c.beast" "${REQ[@]}" >"$WORK/c.score" &&
  ok "40 ppm, DC offset, IQ imbalance: $(head -1 "$WORK/c.score")" || { bad "impairments"; cat "$WORK/c.score"; }
"$SYNTH" -o "$WORK/d" --aircraft 100 --duration 6 --tail 1 --seed 12 --ground-reflection 0.7 \
  --reflector 40.06,-88.25,250,3 >/dev/null
decode "$WORK/d.sigmf-data" UC8 "$WORK/d.beast"
python3 "$SCORE" "$WORK/d.sigmf-meta" "$WORK/d.beast" --json >"$WORK/d.json"
python3 "$SCORE" "$WORK/d.sigmf-meta" "$WORK/d.beast" | sed 's/^/    /'
if python3 - "$WORK/d.json" <<'EOF'
import json, sys
s = json.load(open(sys.argv[1]))
t = s["timing"]
print(f"    {s['false']} false decodes, {t['late_copies']} of them late copies of real messages")
sys.exit(0 if s["false"] > 0 and t["late_copies"] >= 0.8 * s["false"] else 1)
EOF
then ok "readsb decodes echoes: the false decodes are the real messages, delayed"; else bad "echo decodes"; fi
python3 "$SCORE" "$WORK/a.sigmf-meta" "$WORK/a.beast" --json >"$WORK/a.json"
if python3 - "$WORK/a.json" "$WORK/d.json" <<'EOF'
import json, sys
def clean_rate(p):
    s = json.load(open(p))
    k = sum(b["clean"][0] for b in s["bands"] if 15 <= b["snr_lo"] < 30)
    n = sum(b["clean"][1] for b in s["bands"] if 15 <= b["snr_lo"] < 30)
    return k / n
a, d = clean_rate(sys.argv[1]), clean_rate(sys.argv[2])
print(f"    clean 15-30 dB: {100*a:.1f}% without strong multipath, {100*d:.1f}% with it")
sys.exit(0 if d < a else 1)
EOF
then ok "multipath costs decodes"; else bad "multipath had no effect"; fi

echo "== gain trade-off (nearby ground traffic)"
near() {  # decode rate of messages within 5 km
  python3 - "$1" "$2" <<'EOF'
import importlib.util, os, sys
spec = importlib.util.spec_from_file_location("s", os.environ["SCORE"])
s = importlib.util.module_from_spec(spec); spec.loader.exec_module(s)
meta, truth, dec, _ = s.load(sys.argv[1], sys.argv[2])
s.score_by_time(truth, dec, 12e6 / meta["global"]["core:sample_rate"])
near = [a for a in truth if a["adsb:range_m"] < 5000 and not a["adsb:collided"]]
print(f"{sum(a['_hit'] for a in near)} {len(near)}")
EOF
}
export SCORE
"$SYNTH" -o "$WORK/g1" --aircraft 60 --ground 0.3 --duration 6 --tail 1 --seed 13 --full-scale -70 >/dev/null
"$SYNTH" -o "$WORK/g2" --aircraft 60 --ground 0.3 --duration 6 --tail 1 --seed 13 --full-scale -35 >/dev/null
decode "$WORK/g1.sigmf-data" UC8 "$WORK/g1.beast"
decode "$WORK/g2.sigmf-data" UC8 "$WORK/g2.beast"
read -r h1 n1 <<<"$(near "$WORK/g1.sigmf-meta" "$WORK/g1.beast")"
read -r h2 n2 <<<"$(near "$WORK/g2.sigmf-meta" "$WORK/g2.beast")"
echo "    within 5 km: high gain $h1/$n1, low gain $h2/$n2 decoded"
if (( n1 > 20 && h2 * 10 >= n2 * 9 && h1 * 2 < h2 )); then
  ok "high gain clips nearby traffic, low gain decodes it"
else
  bad "gain trade-off not visible"
fi

echo
echo "$PASS passed, $FAIL failed"
(( FAIL == 0 ))
