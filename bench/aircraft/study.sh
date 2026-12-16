#!/usr/bin/env bash
# From repository root under Linux/WSL2. Private intermediate data stay in OUT.
set -euo pipefail
umask 077
feed=${1:?v1 replay stream}
origin=${2:?start timestamp in event nanoseconds}
nasr=${3:?FAA NASR ZIP}
out=${4:?new external output directory}
case "$(realpath -m "$out")/" in "$(pwd -P)/"*) echo "use external output" >&2; exit 2;; esac
mkdir "$out"
export OPENBLAS_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1
a=bench/aircraft
python3 "$a/geometry.py" "$nasr" >"$out/routes.json"
python3 "$a/research_tracks.py" "$feed" "$origin" "$out/counts.json" |
  node "$a/research_windows.mjs" "$origin" "$out/routes.json" "$out/geometry.json" |
  gzip -1 >"$out/private.gz"
python3 "$a/holdout.py" "$out/private.gz" >"$out/forecast.json"
python3 "$a/intent.py" "$out/private.gz" "$out/geometry.json" >"$out/intent.json"
python3 "$a/figure.py" "$out/forecast.json" "$out/forecast.png"
