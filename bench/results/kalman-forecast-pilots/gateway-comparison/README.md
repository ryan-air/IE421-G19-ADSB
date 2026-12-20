# Six-second comparison with the gateway predictor

The December 9 and December 14 recordings supplied 892 matched forecasts across 12 receiver clips. Both receivers sometimes heard the same aircraft and transmissions. Position error is horizontal distance to a withheld ADS-B airborne position report. Both turn-aware models improved p95 in every receiver clip against the gateway predictor, including when it used up to 200 earlier fixes from the same clip. The table uses that longer history (`gateway_trail`). [Results by clip, day and course-change group](summary.csv)

| Cohort | Forecasts | Gateway p95 (m) | Study constant velocity p95 (m) | Three modes p95 (m) | Five modes p95 (m) |
| --- | ---: | ---: | ---: | ---: | ---: |
| December 9 | 649 | 74.55 | 58.75 | 51.64 | 52.11 |
| December 14 | 243 | 118.62 | 111.75 | 80.90 | 79.74 |
| Pooled | 892 | 86.69 | 80.94 | 64.67 | 62.56 |
| Higher recent course change | 88 | 173.16 | 161.05 | 126.01 | 128.27 |
| Lower recent course change | 707 | 44.02 | 32.28 | 32.18 | 32.16 |
| Unclassified | 97 | 69.77 | 60.40 | 60.06 | 59.70 |

For each complete 32-second window, the [runner](../../../../core/bench/replay_gateway_comparison.py)
stops observations at 20 seconds and scores against the nearest global position
within 0.25 s of the 26-second mark. The short-history gateway comparison uses
the same position reset as the research filters. The Python variants share
their position and decoded ground-velocity observations.

The [course-change calculation](../../../../core/bench/replay_maneuver_forecasts.py)
uses the first and last eligible velocity reports in the six seconds before
the cutoff. A change of at least 0.8°/s counts as higher. The reports must
span at least three seconds with speeds of at least 35 m/s at both ends.
Other cases with insufficient observations or speed remain unclassified.

The [follow-up study](../turn-default/README.md) tested the three-mode filter
with fallback on two other days. The dashboard uses a separate
[adaptive model](../flight-observations.md).

## Reproduce

Run from the repository root with Python 3.11+, NumPy and Node 22. Use the
local observation ZIPs containing `observations/*.jsonl`. Each checksum file
replaces the ZIP suffix, e.g. `DEC09.sha256` for `DEC09.zip`. Choose a new
output directory. Keep the ZIPs and per-aircraft results private.

```sh
dir=/absolute/path/to/observation-archives
python3 core/bench/replay_gateway_comparison.py "$dir/gateway-replayed" "$dir/DEC09.zip" "$dir/DEC14.zip"
python3 core/bench/check_turn_forecast_port.py "$dir/gateway-replayed/forecasts.csv" "$dir/DEC09.zip" "$dir/DEC14.zip"
```
