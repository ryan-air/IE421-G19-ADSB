# Turn-aware map forecast default evaluation

The three-mode filter passed the short-horizon point-error checks on the two additional archived sessions. The observed turn-region coverage and the unavailable live feed leave the default decision open. The gateway accepts `--map-forecast shadow` for side-by-side timing and `--map-forecast turn-aware` for explicit one-to-six-second map API requests. The enriched endpoint defaults to 300-second cones. [Gateway usage](../../../../gateway/README.md#short-horizon-turn-aware-forecasts)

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

The hybrid met the proposed 10% p95 improvement target on both days for all six-second forecasts. The lower-course-change proxy stayed within the proposed 5% degradation limit and improved on both days. The candidate ran on 966 of the 1,350 pooled forecasts. December 8 coverage for higher recent course change was 18 of 23 candidate forecasts, or 78.26%. The radius covered 98.65% of candidate forecasts overall. A fresh set with more independently labeled turns is needed to tune and validate the displayed uncertainty. The saved table also includes 12- and 30-second exploratory scores. [Scores](held-out.csv)

## Gateway shadow run

A loopback test replayed the December 8 RX1 recording through the actual C++ publisher and gateway. The HTTP driver polled the map endpoint and recorded both forecast costs and the maximum separation between six-second endpoints per poll. The 300-second collision endpoint uses its existing predictor and existing vertical separation logic. Neither the archived position reference nor this traffic replay provides labeled encounters for warning validation. [Shadow measurements](shadow.csv) · [Shadow driver](../../../../core/bench/check_turn_shadow.py) · [Gateway collision implementation](../../../../gateway/src/gateway.mjs)

The run produced 32 nonempty polls, peaked at 68 tracks, and evaluated 616 eligible turn-aware cones with 0 invalid outputs. Median measured compute per nonempty poll was 2.6 ms for the existing forecast and 40.0 ms for the additional turn-aware forecast. Median HTTP request time was 54.4 ms and p95 was 89.0 ms. Timing reflects the accelerated replay and this machine. Both configured live multicast listeners received zero feed packets during separate 20-second (full) and 30-second (conflated) checks. [Recorded-feed timing](shadow.csv)

## Reproduce

Run the deterministic synthetic parity check with `python3 core/bench/check_turn_forecast_port.py`. Python needs NumPy. The [archival forecast replay](../gateway-comparison/README.md) documents how to verify the field cases with local observations.

Run from the repository root with Node 22 and the existing Release import, decoder and publisher executables. Allow temporary space for decoded recordings. Use locally retained clean Beast files with the filenames and hashes in the manifest. The recorded inputs are kept with the local study data. [SHA-256 manifest](inputs.sha256)

```sh
base=bench/results/kalman-forecast-pilots
dir=/absolute/path/to/clean-beast-files
manifest="$PWD/$base/turn-default/inputs.sha256"
(cd "$dir" && shasum -a 256 -c "$manifest")
for source in "$dir"/*.beast; do
  core/build/release/tools/adsb-beast-import "$source" -o "$source.rec"
  core/build/release/tools/adsb-decode "$source.rec" -o "$source.jsonl"
done
node core/bench/replay_turn_readiness.mjs "$dir"/*.jsonl
python3 core/bench/check_turn_forecast_port.py
python3 core/bench/check_turn_shadow.py "$dir/20261208_rx1-clean.beast.rec"
```
