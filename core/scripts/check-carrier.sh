#!/usr/bin/env bash
# check-carrier.sh: end-to-end checks of the transponder frequency-stability
# method (plan §22.5) on adsb-iqsynth scenarios, whose transmitter offsets,
# drifts, Doppler and receiver error are known.
#
#   scripts/check-carrier.sh BUILD_DIR
#
# BUILD_DIR holds tools/adsb-iqsynth and tools/adsb-carrier. Each scenario
# is generated, run through adsb-carrier (demodulate, estimate each
# message's carrier, Doppler from the decoded track) and scored by
# carrier-study.py against the truth:
#   * busy airspace at 2.4 MS/s, known receiver ppm: per-message error is
#     what the reported standard error says, Doppler within a few Hz, each
#     aircraft's offset within ~15 Hz and its drift within ~0.2 Hz/s
#   * the receiver ppm estimated from the aircraft (no reference): within
#     3 standard errors of the truth, which are ~10 ppm with 60 aircraft;
#     with transmitters within 1 kHz, within 0.3 ppm (and with a drifting
#     LO, the ppm at t = 0)
#   * offsets near the +-1 MHz tolerance still measured at 2.4 MS/s
#   * a receiver LO drifting 0.02 ppm/s (22 Hz/s): without --rx-drift every
#     aircraft's drift is off by ~22 Hz/s; with it, recovered
#   * 6 MS/s cs16 with a reflector 12 dB down and a DC offset: multipath is
#     the largest error (4x per message) but aircraft offsets hold
#   * a one-sided tail of high transponders: the default (shorth) receiver
#     estimate stays within 0.3 ppm, the mean is pulled >= 10 ppm off
#   * with --rx-drift, the main group and its standard error are taken from
#     the drift-corrected offsets (a drift that changes group membership)
#   * --aircraft-db: every aircraft found, grouped by type code, year and
#     operator (from the callsign), the tail's type entirely above the group
#   * clipping is detected before the DC offset is removed
#   * the CSV is the same with stdin input and does not depend on the run
set -euo pipefail

BUILD="${1:?usage: check-carrier.sh BUILD_DIR}"
SYNTH="$BUILD/tools/adsb-iqsynth"
CARRIER="$BUILD/tools/adsb-carrier"
HERE="$(cd "$(dirname "$0")" && pwd)"
STUDY="$HERE/carrier-study.py"
for t in "$SYNTH" "$CARRIER"; do
  [[ -x "$t" ]] || { echo "missing $t (build with ADSB_BUILD_TOOLS=ON)" >&2; exit 2; }
done

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
PASS=0
FAIL=0
ok() { echo "PASS $*"; PASS=$((PASS + 1)); }
bad() { echo "FAIL $*"; FAIL=$((FAIL + 1)); }

# study NAME [carrier-study options...]: score NAME.csv against NAME's truth.
study() {
  local name="$1"
  shift
  python3 "$STUDY" "$WORK/$name.csv" --truth "$WORK/$name.sigmf-meta" "$@" > "$WORK/$name.study" 2>&1
}

check() {  # check DESCRIPTION NAME [study options and --require rules...]
  local desc="$1" name="$2"
  shift 2
  if study "$name" "$@"; then
    ok "$desc"
  else
    bad "$desc"
    sed 's/^/    /' "$WORK/$name.study" | grep -E "FAIL|truth|err|_z|ppm|receiver" || true
  fi
}

gen() {  # gen NAME [adsb-iqsynth options...]
  local name="$1"
  shift
  "$SYNTH" -o "$WORK/$name" --tail 1 "$@" > "$WORK/$name.synth.log" 2>&1
  "$CARRIER" "$WORK/$name.sigmf-meta" --out "$WORK/$name.csv" 2> "$WORK/$name.carrier.log"
}

echo "== busy airspace, 2.4 MS/s cu8, receiver at +12 ppm"
gen busy --aircraft 60 --duration 60 --seed 3 --ppm 12
cat "$WORK/busy.carrier.log"
check "messages: error matches the reported sigma, Doppler within a few Hz" busy --rx-ppm 12 \
  --require truth_unmatched\<=5 --require msg_z_p50\>=0.55 --require msg_z_p50\<=0.95 \
  --require msg_err_p50_hz\<=40 --require doppler_err_p50_hz\<=2 --require doppler_err_p95_hz\<=10
check "aircraft: offsets and drifts against the transmitter truth (known ppm)" busy --rx-ppm 12 \
  --require aircraft\>=45 --require offset_err_rel_p50_hz\<=15 --require offset_z_p50\<=1.0 \
  --require drift_err_p50_hz_per_s\<=0.2 --require drift_z_p50\<=1.2
check "receiver ppm estimated from the aircraft: within 3 standard errors" busy --rx-estimate mean \
  --require rx_ppm_z\<=3 --require offset_err_rel_p50_hz\<=15
# On a symmetric 100 kHz Gaussian fleet the main-group estimate is noisier than
# the mean (here ~23 vs ~13 ppm); without widening the half it is ~39 ppm.
check "receiver ppm from the main group (default): within 3 standard errors, se <= 30 ppm" busy \
  --require rx_ppm_z\<=3 --require rx_ppm_se\<=30
if python3 "$STUDY" "$WORK/busy.csv" --rx-estimate none --types /dev/null > "$WORK/none.out" &&
   grep -q "not removed" "$WORK/none.out"; then
  ok "--rx-estimate none reports offsets relative to the receiver LO"
else
  bad "--rx-estimate none"
fi

echo "== offsets near the +-1 MHz tolerance, 2.4 MS/s"
gen wide --aircraft 40 --duration 30 --seed 8 --tx-offset-sd 500e3
check "offsets up to ~1 MHz measured" wide --rx-ppm 0 \
  --require offset_abs_max_hz\>=700000 --require offset_err_rel_p50_hz\<=25 --require msg_z_p50\<=0.95

echo "== receiver LO drifting 0.02 ppm/s (warming up), 120 s"
gen drift --aircraft 60 --duration 120 --seed 4 --ppm 12 --lo-drift 0.02
check "without --rx-drift every aircraft's drift is off by ~22 Hz/s" drift --rx-ppm 12 \
  --require drift_err_p50_hz_per_s\>=15
check "with --rx-drift 10 the receiver drift is found and removed" drift --rx-ppm 12 --rx-drift 10 \
  --require rx_lo_drift_err_ppm_per_s\<=0.0005 --require drift_err_p50_hz_per_s\<=0.15 \
  --require offset_err_rel_p50_hz\<=15 --require offset_err_mean_abs_hz\<=30 --require offset_rel_z_p50\<=1.0

echo "== transmitters within 1 kHz, receiver +50 ppm drifting 0.005 ppm/s: the ppm estimate is precise"
# With little transmitter scatter the aircraft pin the receiver's ppm down
# to ~0.1 ppm, so a wrong sign or a ppm measured at the wrong time shows.
gen tight --aircraft 50 --duration 60 --seed 6 --ppm 50 --lo-drift 0.005 --tx-offset-sd 1000
check "ppm at t = 0 estimated from the aircraft (with --rx-drift) within 0.3 ppm" tight --rx-estimate mean \
  --rx-drift 10 --require rx_ppm_err\<=0.3 --require rx_ppm_z\<=3 --require rx_lo_drift_err_ppm_per_s\<=0.0005

echo "== a one-sided tail: a third of the aircraft +5...+200 kHz high (as in the professor's capture)"
# Real fleets are not symmetric: older transponders sit far above 1090 MHz.
# Shift the measured frequency of every third aircraft of the tight scene up
# by 5-200 kHz (the nearest ~5 sigma of the main group away). The receiver's ppm is unchanged, so the estimate must still
# find it: the mean is pulled ~30 ppm off, the shorth stays in the main group
# and leaves every shifted aircraft out of it.
python3 - "$WORK/tight.csv" "$WORK/skew.csv" <<'PYEOF3'
import csv, sys
rows = list(csv.DictReader(open(sys.argv[1])))
icaos = sorted({r["icao"] for r in rows})
shift = {a: 5e3 + 195e3 * k / len(icaos) for k, a in enumerate(icaos) if k % 3 == 0}
with open(sys.argv[2], "w", newline="") as f:
    w = csv.DictWriter(f, fieldnames=list(rows[0]))
    w.writeheader()
    for r in rows:
        r["freq_hz"] = repr(float(r["freq_hz"]) + shift.get(r["icao"], 0.0))
        w.writerow(r)
PYEOF3
cp "$WORK/tight.sigmf-meta" "$WORK/skew.sigmf-meta"
check "shorth (default): ppm within 0.3 ppm despite the tail" skew --rx-drift 10 --require rx_ppm_err\<=0.3 \
  --require rx_aircraft_above_group\>=14
if study skew --rx-estimate mean --rx-drift 10 --require rx_ppm_err\>=10; then
  ok "the mean is pulled >= 10 ppm off by the same tail (why it is not the default)"
else
  bad "the mean was not pulled off by the tail: the scene does not test the shorth"
fi

echo "== aircraft database: groups by type code, year and operator"
# A database in tar1090-db's layout giving every shifted aircraft of the
# skewed scene one type code and the others another: every aircraft is found,
# the shifted type is entirely above the main group and the other entirely
# in it, and the callsigns the generator transmits give operators.
python3 - "$WORK/skew.csv" "$WORK/skew-db.csv" <<'PYEOF5'
import csv, sys
rows = list(csv.DictReader(open(sys.argv[1])))
icaos = sorted({r["icao"] for r in rows})
with open(sys.argv[2], "w") as f:
    for k, a in enumerate(icaos):
        f.write(f"{a};N{k}T;{'TAIL' if k % 3 == 0 else 'MAIN'};00;TEST TYPE;{2000 + k % 20};OWNER;\n")
PYEOF5
python3 "$STUDY" "$WORK/skew.csv" --rx-drift 10 --aircraft-db "$WORK/skew-db.csv" --json > "$WORK/skew-db.json"
if python3 - "$WORK/skew-db.json" <<'PYEOF6'
import json, sys
d = json.load(open(sys.argv[1]))
m, g = d["metrics"], {x["group"]: x for x in d["groups"]["type_code"]}
print(f"    {m['aircraft']} aircraft, {m['aircraft_in_db']} in the database, {m['aircraft_with_operator']} with an "
      f"operator; TAIL {g['TAIL']['above_main_group']}/{g['TAIL']['n']} above, MAIN "
      f"{g['MAIN']['in_main_group']}/{g['MAIN']['n']} in")
ok = (m["aircraft_in_db"] == m["aircraft"] and m["aircraft_with_year"] == m["aircraft"]
      and g["TAIL"]["above_main_group"] == g["TAIL"]["n"] >= 14 and g["MAIN"]["in_main_group"] == g["MAIN"]["n"]
      and m["aircraft_with_operator"] >= m["aircraft"] // 2 and len(d["groups"]["year_bin"]) == 4
      and m["aircraft_operator_unchecked"] == 0)
sys.exit(0 if ok else 1)
PYEOF6
then
  ok "every aircraft found in the database; the shifted type is all above the main group"
else
  bad "aircraft database lookup or grouping"
fi

echo "== receiver drift changes which aircraft form the main group"
# Nine aircraft seen one after another (120 s each, starting 40 s apart) by
# a receiver drifting -80 Hz/s; true offsets: six within 300 Hz of 0, three
# at +8, +10, +12 kHz. Before the drift is removed the drift spreads the
# six over ~30 kHz and all nine look like one group; after it, six are in
# a group a few hundred Hz wide and three are above. The reported group and
# standard error must come from the corrected offsets, like the ppm.
python3 - "$WORK/drift9.csv" <<'PYEOF4'
import csv, random, sys
rng = random.Random(7)
true = {f"AA{i:04X}": (rng.uniform(-300, 300) if i < 6 else 8e3 + 2e3 * (i - 6)) for i in range(9)}
cols = ["time_s", "sample_pos", "icao", "df", "len", "snr_db", "freq_hz", "sigma_hz", "coherence",
        "phase_rms_rad", "samples", "clipped", "doppler_hz", "range_km", "range_rate_mps", "pos_age_s",
        "alt_ft", "gs_kt", "category"]
order = [0, 6, 1, 2, 7, 3, 4, 8, 5]  # tail aircraft between the others
rows = []
for k, icao in enumerate(sorted(true)):
    start = 40.0 * order.index(k)
    for j in range(120):
        t = start + j + rng.random() * 0.5
        rows.append({"time_s": f"{t:.6f}", "sample_pos": f"{t * 2.4e6:.1f}", "icao": icao, "df": 17, "len": 14,
                     "snr_db": 20, "freq_hz": f"{true[icao] - 80.0 * t + rng.gauss(0, 50):.2f}",
                     "sigma_hz": 50, "coherence": 1, "phase_rms_rad": 0.1, "samples": 200, "clipped": 0,
                     "doppler_hz": 0, "range_km": 50, "range_rate_mps": 0, "pos_age_s": 0.1,
                     "alt_ft": 30000, "gs_kt": 400, "category": "A3"})
rows.sort(key=lambda r: float(r["time_s"]))
with open(sys.argv[1], "w", newline="") as f:
    w = csv.DictWriter(f, fieldnames=cols)
    w.writeheader()
    w.writerows(rows)
PYEOF4
if python3 "$STUDY" "$WORK/drift9.csv" --rx-drift 20 --require rx_group_aircraft\<=6 \
     --require rx_aircraft_above_group\>=3 --require rx_group_width_hz\<=2000 > "$WORK/drift9.study" 2>&1; then
  ok "with --rx-drift, the group and its standard error come from the drift-corrected offsets"
else
  bad "the group or standard error was taken before the drift was removed"
  grep -E "FAIL|receiver" "$WORK/drift9.study" | sed 's/^/    /' || true
fi

echo "== 6 MS/s cs16, a reflector 12 dB down, DC offset"
# Multipath is the largest error source: the echo arrives with its own
# Doppler and overlaps other bits, and the reported sigma does not include
# it (msg_z_p50 ~2.8 here). Averaging over an aircraft's messages, whose
# geometry changes, still gives offsets within ~15 Hz.
gen multi --aircraft 40 --duration 30 --seed 9 --rate 6e6 --format cs16 --dc 0.01,-0.005 \
  --reflector 40.15,-88.25,300,12
check "multipath and DC offset: aircraft offsets within ~30 Hz, drift within ~1.5 Hz/s" multi --rx-ppm 0 \
  --require aircraft\>=30 --require offset_err_rel_p50_hz\<=30 --require drift_err_p50_hz_per_s\<=1.5 \
  --require msg_err_p50_hz\<=150

echo "== clipped samples are found before the DC offset is removed"
# cs16 full scale is 0.99997; a DC offset of 0.02 moves positive clips to
# 0.98, below the clip level, if the DC is removed first.
gen clip --aircraft 30 --duration 10 --seed 2 --format cs16 --dc 0.02,0.02 --full-scale -95
"$CARRIER" "$WORK/clip.sigmf-meta" --no-dc --out "$WORK/clip-nodc.csv" --quiet
if python3 - "$WORK/clip.csv" "$WORK/clip-nodc.csv" <<'PYEOF2'
import csv, sys
a = {r["sample_pos"]: int(r["clipped"]) for r in csv.DictReader(open(sys.argv[1]))}
b = {r["sample_pos"]: int(r["clipped"]) for r in csv.DictReader(open(sys.argv[2]))}
both = [k for k in a if k in b]
ca, cb = sum(a[k] for k in both), sum(b[k] for k in both)
print(f"    {len(both)} frames: {ca} clipped samples with DC removal, {cb} without")
# None missed (a few more after the shift: values near full scale pass it)
sys.exit(0 if both and cb > 100 and cb <= ca <= 1.02 * cb else 1)
PYEOF2
then
  ok "every sample clipped without DC removal is clipped with it"
else
  bad "clipped samples missed after DC removal"
fi

echo "== input paths"
"$CARRIER" - --format cu8 --rate 2.4e6 --receiver "$(python3 -c "
import json; r = json.load(open('$WORK/wide.sigmf-meta'))['global']['adsb:receiver']
print(f\"{r['lat']},{r['lon']},{r['ground_alt_m'] + r['antenna_height_m']}\")")" \
  --out "$WORK/stdin.csv" --quiet < "$WORK/wide.sigmf-data"
"$CARRIER" "$WORK/wide.sigmf-data" --out "$WORK/again.csv" --quiet
if cmp -s "$WORK/stdin.csv" "$WORK/wide.csv" && cmp -s "$WORK/again.csv" "$WORK/wide.csv"; then
  ok "stdin with --receiver == SigMF input, and a second run is identical"
else
  bad "stdin / SigMF / rerun outputs differ"
fi
if "$CARRIER" "$WORK/wide.sigmf-meta" --receiver 95,0 > /dev/null 2>&1; then
  bad "an impossible --receiver is accepted"
else
  ok "an impossible --receiver is refused"
fi

echo "passed $PASS, failed $FAIL"
[[ $FAIL -eq 0 ]]
