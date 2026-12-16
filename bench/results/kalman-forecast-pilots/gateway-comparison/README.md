# Six-second comparison with the gateway predictor

The December 9 and December 14 recordings supplied 892 matched forecasts across 12 receiver clips. Both receivers sometimes heard the same aircraft and transmissions. Position error is horizontal distance to a withheld ADS-B airborne position report. Both turn-aware models improved p95 in every receiver clip against the existing gateway predictor, including when it used up to 200 earlier fixes from the same clip. [Results by clip, day and course-change group](summary.csv)

| Cohort | Forecasts | Gateway p95 (m) | Study constant velocity p95 (m) | Three modes p95 (m) | Five modes p95 (m) |
| --- | ---: | ---: | ---: | ---: | ---: |
| December 9 | 649 | 74.55 | 58.75 | 51.64 | 52.11 |
| December 14 | 243 | 118.62 | 111.75 | 80.90 | 79.74 |
| Pooled | 892 | 86.69 | 80.94 | 64.67 | 62.56 |
| Higher recent course change | 88 | 173.16 | 161.05 | 126.01 | 128.27 |

The runner loads the gateway's current `ProbabilityCone` and asks it to predict from each cutoff to a held-out position timestamp near six seconds later. The short-history comparison uses the same position reset as the research filters. The longer-history comparison gives the gateway up to 200 actual earlier fixes. The Python research variants share their position and decoded ground-velocity observations. The course-change grouping uses only observations before the forecast cutoff. [Gateway comparisons](../../../../core/bench/replay_gateway_comparison.py) · [Research replay and eligibility](../../../../core/bench/replay_maneuver_forecasts.py)

The runner accepts local checksum-verified ZIPs containing `observations/*.jsonl` and an adjacent `.sha256` file. The capture archives and per-aircraft result rows are kept with the local study data.

```sh
python3 core/bench/replay_gateway_comparison.py ./gateway-replayed DEC09.zip DEC14.zip
python3 core/bench/check_turn_forecast_port.py ./gateway-replayed/forecasts.csv DEC09.zip DEC14.zip
```
