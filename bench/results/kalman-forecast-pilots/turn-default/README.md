# Turn-aware map forecast default evaluation

The fixed three-mode filter reduced six-second point error on two additional
archived sessions. Its uncertainty radius missed several higher-course-change
cases, and no live traffic reached the test listeners during this study.

The gateway still defaults to `--map-forecast constant-velocity` with
300-second cones. Use `--map-forecast shadow` for side-by-side timing or
`--map-forecast turn-aware` for explicit one-to-six-second map API requests.
These results apply to the [gateway experiment](../../../../gateway/README.md#short-horizon-turn-aware-forecasts).
The dashboard runs a separate [adaptive filter](../flight-observations.md).

## Port verification

The JavaScript filter matched 892 previously published Python point errors with a maximum absolute difference of 4.22 × 10⁻¹² m. On every eighth forecast, 112 in total, the 95% ellipse inclusion and equivalent-area radius agreed within the verifier's tolerance. The gateway integration test exercised the shadow response, the short-horizon override, stale-velocity fallback and the standard 300-second response. [Verifier](../../../../core/bench/check_turn_forecast_port.py) · [Integration tests](../../../../gateway/test/prediction.test.mjs)

## Accuracy and calibration

The November 30 RX1 and December 8 RX1/RX2 clean Beast captures came from earlier receiver studies and sit outside the December 9/14 position comparison. The replay froze the three-mode settings. To approximate TrackUpdate input, it retained changed positions and changed speed or track, with timestamps in milliseconds. Both predictors used only reports earlier than the cutoff. The six-second evaluation allowed ±0.25 s for a withheld airborne global position. The two December 8 receivers can contribute overlapping observations. [Decoded replay](../../../../core/bench/replay_turn_readiness.mjs) · [Source hashes](inputs.sha256) · [All horizons and cohorts](held-out.csv)

| Six-second cohort | Forecasts | Gateway p95 | Turn-aware with fallback p95 | Candidate 95% radius coverage when used |
| --- | ---: | ---: | ---: | ---: |
| November 30 | 374 | 101.82 m | 66.30 m | 99.28% |
| December 8 | 976 | 85.88 m | 74.81 m | 98.41% |
| Pooled | 1,350 | 90.95 m | 71.22 m | 98.65% |
| Higher recent course change, pooled | 54 | 172.89 m | 142.17 m | 90.20% |
| Lower recent course change, pooled | 1,084 | 53.68 m | 47.60 m | 99.29% |
| Unclassified course change, pooled | 212 | 633.83 m | 633.83 m | 97.14% |

The hybrid met the proposed 10% p95 improvement target on both days. It
used the candidate for 966 forecasts and the gateway fallback for 384.
The recent course-change groups use the [same 0.8°/s threshold](../gateway-comparison/README.md)
as the earlier study. Of the 212 cases without sufficient speed or velocity
history to classify, only 70 used the candidate. Both methods had the same
p95 in that group.

The nominal 95% radius covered 98.65% of candidate forecasts overall. For
higher course change on December 8 it covered 18 of 23, or 78.26%. A fresh
set with more independently labeled turns is needed to tune and validate
the displayed uncertainty. The [saved table](held-out.csv) also includes
three-, 12- and 30-second scores.

## Gateway shadow run

A loopback test replayed the December 8 RX1 recording through the actual C++ publisher and gateway. The HTTP driver polled the map endpoint and recorded both forecast costs and the maximum separation between six-second endpoints per poll. The 300-second collision endpoint uses its existing predictor and existing vertical separation logic. Neither the archived position reference nor this traffic replay provides labeled encounters for warning validation. [Shadow measurements](shadow.csv) · [Shadow driver](../../../../core/bench/check_turn_shadow.py) · [Gateway collision implementation](../../../../gateway/src/gateway.mjs)

The run produced 32 nonempty polls, peaked at 68 tracks, and evaluated 616 eligible turn-aware cones with 0 invalid outputs. Median measured compute per nonempty poll was 2.6 ms for the existing forecast and 40.0 ms for the additional turn-aware forecast. Median HTTP request time was 54.4 ms and p95 was 89.0 ms. Timing reflects the accelerated replay and this machine. Both configured live multicast listeners received zero feed packets during separate 20-second (full) and 30-second (conflated) checks. [Recorded-feed timing](shadow.csv)

## Reproduce

From the repository root, run the synthetic parity check with Python 3.11+,
NumPy and Node 22. It checks 56 centers and 56 covariances without recordings.
The [archival forecast replay](../gateway-comparison/README.md#reproduce)
documents verification of the 892 earlier forecasts.

```sh
python3 core/bench/check_turn_forecast_port.py
```

For the two additional sessions, build the [Release tools](../../../../REPRODUCING.md#presets)
and use the three locally retained [Beast files](inputs.sha256).
The following commands verify the inputs before decoding, then write a new
directory under `build/` with intermediate files and both CSVs. Allow disk
space for the decoded recordings. Timing varies between shadow runs.

```sh
(
set -e
dir=/absolute/path/to/clean-beast-files
manifest="$PWD/bench/results/kalman-forecast-pilots/turn-default/inputs.sha256"
(cd "$dir" && shasum -a 256 -c "$manifest")
mkdir -p build
out=$(mktemp -d build/turn-replay.XXXXXX)
while read -r digest capture; do
  core/build/release/tools/adsb-beast-import "$dir/$capture" -o "$out/$capture.rec"
  core/build/release/tools/adsb-decode "$out/$capture.rec" -o "$out/$capture.jsonl"
done < "$manifest"
node core/bench/replay_turn_readiness.mjs "$out"/*.jsonl > "$out/held-out.csv"
python3 core/bench/check_turn_shadow.py "$out/20261208_rx1-clean.beast.rec" > "$out/shadow.csv"
echo "$out"
)
```
