# Decoder cross-check against pyModeS

This comparison feeds the same Mode S frames to our C++ decoder and
[pyModeS](https://github.com/junzis/pyModeS), then compares the decoded
fields and positions. Use the [raw IQ comparison](../../REPRODUCING.md#real-iq-demodulator-comparison)
to measure which transmissions a receiver detected.

## Run a comparison

From the repository root, start with the [release build](../../REPRODUCING.md#presets).
The example below uses a [saved two-helicopter replay](../coherent/dec14-helicopters-rx1.adsbrec).
It runs without a private capture. The virtual environment keeps pyModeS
separate from the project dependencies.

```bash
run=$(mktemp -d /tmp/adsb-crosscheck.XXXXXX)
python3 -m venv "$run/venv"
source "$run/venv/bin/activate"
python -m pip install pyModeS==3.7.0
core/build/release/tools/adsb-decode bench/coherent/dec14-helicopters-rx1.adsbrec -o "$run/ours.jsonl"
python bench/crosscheck/pymodes_compare.py "$run/ours.jsonl" --json "$run/cmp.json"
```

On the **437 RX1 records** in this example, pyModeS 3.7.0 and the C++
decoder agree on every field they both return. Both assign positions to
175 airborne frames and pyModeS assigns positions to three more. The
same-frame arithmetic check below reports at most 7 mm of disagreement.
Aircraft location accuracy would require an independent position reference.

For a different recording, [import a Beast capture](../../core/README.md#importing-a-beast-capture)
and substitute its `.adsbrec` path. If it contains surface traffic, pass
`--surface-ref LAT,LON` to the Python script with the receiver coordinates.

With the virtual environment active, run
`core/scripts/check-decode.sh core/build/release` to check synthetic
traffic with and without single-bit repair. The script skips its pyModeS
checks if the active Python environment lacks the package.

## What is compared

For every frame both decoders accept, each field either decoder produces:
address, DF, type code, altitude, air/ground, squawk, callsign, category,
emergency state, raw CPR fields, NIC-B, NUCp, velocity (ground speed, track,
vertical rate and its source, GNSS − baro, airspeed and its type, heading),
TC 31 (version, NIC-A, NACp, SIL, NIC-baro, HRD), TC 29 (selected altitude
and its source, baro setting, selected heading, NACp, SIL, NIC-baro, TCAS,
autopilot modes), Comm-B register and BDS 2,0 callsign. Each field is counted
as *agree*, *differ*, *only ours* or *only pyModeS*, with example frames.
With `adsb-decode --fix`, a frame our decoder repaired (one bit) is given to
pyModeS repaired too, so both decode the same bytes; repairs are counted
separately. `adsb-decode` refuses an output path that is its input recording
(also through a symlink or hard link).

Positions need state, so `adsb-decode` also runs the track engine and prints
the position it accepted from each frame. Three comparisons:

1. **Our arithmetic:** pyModeS's own CPR formula on the same frame, with our
   position as the reference (same zone). Should be millimetres.
2. **Zone choice:** PipeDecoder's position where it is that frame's own.
3. **Everything:** all frames where both have a position. PipeDecoder also
   writes a pair's position into the pair's earlier frames, so large numbers
   here are mostly aircraft movement; the largest cases are listed.

## Differences that are expected

| Field | Why |
|---|---|
| DF18 CF 3/4/7 | No ADS-B ME field (TIS-B coarse / management, reserved); we decode nothing, pyModeS decodes the ME field anyway. Not compared. |
| squawk 0000 in TC 28 | All-zero Mode A field means "no code"; we give none. |
| air/ground of replies with VS 0 / FS 0,2 | pyModeS: airborne. We give none (readsb's rule: a transponder that cannot tell says airborne). |
| track at ground speed 0 | Undefined; we give none, pyModeS 0°. |
| vertical-rate source without a rate | We drop both when the rate is "not available". |
| CPR / velocity *only ours* | pyModeS drops these fields from frames its own consistency checks reject (its `altitude_mismatch` / `velocity_mismatch` counters). |
| Comm-B register *only* either side | We name a register only when exactly one fits; pyModeS also uses what it knows about the aircraft. |

## Results (professor's capture, 2026-11-19 evening hour, 2.0 M frames, pyModeS 3.7.0)

* Every field both decoders produce agrees: 0 differences, apart from the
  198 DF18 CF 4 frames above (not compared).
* Positions: our position equals pyModeS's formula on the same frame within
  7 mm on all 216,011 position frames; where PipeDecoder's position is the
  frame's own, within 1 m (no zone disagreements).
* Found a track-engine bug: one CRC-valid frame with corrupt CPR fields made
  phantom positions (A12AA1 near Chicago shown in Antarctica for 5 s; 83
  positions > 500 km from the receiver in day 1). Fixed in
  [PR #35](https://github.com/ryan-air/IE421-G19-ADSB/pull/35) (readsb-style bad-position handling: 83 → 4,
  the 4 from one real aircraft at 505 km; surface frames only pyModeS
  placed 37 → 0).
* pyModeS 3.7.0 itself places some Midway surface aircraft at
  (5.18, −151.95) in the Pacific.

## Several receivers (multi_rx_table.py)

`multi_rx_table.py` compares decoding methods across receivers that recorded
the same sky at the same time. Each input is `RX:METHOD:FILE`, a Beast stream
or `SECONDS HEX` text (`.txt`); `--ref RX:METHOD` picks the clock everything
is mapped onto. `multi_rx_decode.py` produces the inputs from raw IQ
recordings (adsb-demod at three weak-bit settings, adsb-sic with and without
`--erasures`, readsb with and without repair) and prints the table command.
Standard library only; tests in `test_multi_rx_table.py` (CI job
`feed protocol`).

How it works:

1. Each output's clock is mapped onto the reference by a straight line
   (offset + ppm) fitted from DF17 payloads that occur once in both.
2. Repeats of a payload within 50 µs in one output are dropped.
3. A frame is **confirmed** when another receiver (any method) has the same
   payload within 50 µs.
4. An oracle (addresses, altitudes, Mode A codes) is built from confirmed
   frames only (`--oracle-methods` limits which outputs feed it).
5. Frames heard **alone** are split: DF11/17/18 with an address the oracle
   knows, or a new address with ≥ 5 / < 5 frames; address-parity replies whose
   altitude (within 500 ft, 30 s) or Mode A code (60 s) agrees with the
   oracle, disagrees, or has no reference.

A control compares *confirmed* altitude replies against the oracle with
their own entries left out. The default C++ decoder on December 14 gave
one disagreement in 67,195 replies for RX1, two in 67,002 for RX2 and
one in 24,148 for the RTL-SDR. Treat disagreements among unconfirmed
replies as a warning about possible decoding errors.

On this capture, RX1 and RX2 share the same Pluto+ clock. The RTL-SDR
has its own clock. A confirmed RX1 frame may be supported only by RX2.
For the separate test of additional beam decodes against the RTL-SDR,
see [December 14 steering and checks](../coherent/DEC14.md#steering-and-checks).

Limits: *alone* is not *false*. Receivers with different antennas, gains or
positions hear different aircraft, and a low-gain receiver confirms few of
the frames a sensitive one hears. *Confirmed* is strong evidence but not
proof (two decoders could make the same mistake within 50 µs). Only 25 ft
altitudes are compared (Gillham and metric count as no reference). The clock
fit needs DF17 frames heard by both receivers.

Commands and the December 14 results: [REPRODUCING.md](../../REPRODUCING.md#three-receiver-comparison-dec-14).
