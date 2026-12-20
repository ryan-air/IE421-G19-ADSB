#!/usr/bin/env bash
# Usage: ./start.sh [staged-dashboard-directory]
# With no stage override, prepare the dashboard on first use and reuse it thereafter.
set -euo pipefail
source "$(dirname "$0")/stop.sh"

find_matlab() {
  local candidate latest= release=
  if candidate=$(type -P matlab) && [[ -f $candidate && -x $candidate ]]; then
    printf '%s\n' "$candidate"
    return
  fi

  # Release names sort chronologically across both app bundles and Linux installs.
  for candidate in /Applications/MATLAB_R*.app/bin/matlab ~/Applications/MATLAB_R*.app/bin/matlab \
                   /usr/local/MATLAB/R*/bin/matlab /opt/MATLAB/R*/bin/matlab ~/MATLAB/R*/bin/matlab; do
    [[ -f $candidate && -x $candidate ]] || continue
    [[ $candidate =~ (R[0-9]{4}[ab])(\.app)?/bin/matlab$ ]] || continue
    if [[ ${BASH_REMATCH[1]} > $release ]]; then
      release=${BASH_REMATCH[1]}
      latest=$candidate
    fi
  done
  [[ -n $latest ]] || return 1
  printf '%s\n' "$latest"
}

# This process stays in the background and owns both Node children.
if [[ ${1:-} == --supervise ]]; then
  stage=$2
  gateway_cli=$3
  gateway_pid=
  dashboard_pid=
  cleanup() {
    if [[ -n $dashboard_pid ]]; then kill "$dashboard_pid" 2>/dev/null || true; fi
    if [[ -n $gateway_pid ]]; then kill "$gateway_pid" 2>/dev/null || true; fi
    wait || true
  }
  trap cleanup EXIT
  trap 'exit 0' INT TERM HUP
  node "$gateway_cli" --listen 127.0.0.1:8080 --feed 127.0.0.1:41900 &
  gateway_pid=$!
  dashboard=(node "$stage/server.js")
  if matlab=$(find_matlab); then
    echo "IQ Workbench MATLAB: $matlab"
    dashboard+=(--matlab "$matlab")
  fi
  PORT=${PORT:-8001} "${dashboard[@]}" &
  dashboard_pid=$!
  # macOS ships Bash 3.2, which lacks wait -n.
  while kill -0 "$gateway_pid" 2>/dev/null && kill -0 "$dashboard_pid" 2>/dev/null; do sleep 1; done
  exit 0
fi

if (( $# > 1 )); then echo "Usage: ./start.sh [staged-dashboard-directory]" >&2; exit 2; fi
lock_services
if managed_launcher; then
  echo "The ADS-B services are already running. See $state/services.log"
  exit 0
fi
command -v lsof >/dev/null || { echo "Starting the services requires lsof." >&2; exit 1; }

prepare_dashboard() (
  # The stage links to the dependencies and models, so keep its source at a
  # stable path. Only publish each directory after its setup succeeds.
  source_dir="$state/group05"
  build="$state/core"
  scratch=$(mktemp -d "$state/prepare.XXXXXX")
  trap 'rm -rf "$scratch"' EXIT
  trap 'exit 1' HUP INT TERM

  if [[ ! -d $source_dir ]]; then
    echo "Downloading the pinned Group 05 dashboard source..."
    python3 "$repo/bench/group05/fetch-source.py" "$scratch/source"
    echo "Installing the dashboard dependencies..."
    npm --prefix "$scratch/source" ci --cache "$state/npm-cache" --ignore-scripts --no-audit --no-fund
    mv "$scratch/source" "$source_dir"
  fi
  echo "Building the ADS-B tools..."
  cmake -S "$repo/core" -B "$build" -DCMAKE_BUILD_TYPE=Release -DADSB_BUILD_TESTS=OFF
  cmake --build "$build" --parallel 4 --target adsb-iqsynth adsb-demod adsb-carrier \
    adsb-beast-import adsb-decode adsb-publish adsb-live
  echo "Preparing the Spring dashboard..."
  node "$repo/bench/group05/prepare.mjs" "$source_dir" "$scratch/staged" --iq-build "$build"
  mv "$scratch/staged" "$stage"
)

default_stage="$repo/core/build/spring-dashboard-bundle"
stage=${1:-${GROUP05_STAGE:-$default_stage}}
if [[ ! -f "$stage/server.js" ]]; then
  if [[ $stage != "$default_stage" || -e $stage || -L $stage ]]; then
    echo "Expected a prepared dashboard at $stage (missing server.js)." >&2
    exit 1
  fi
  prepare_dashboard
fi
# Use the gateway from the checkout recorded by the dashboard staging tool.
gateway_repo=${GATEWAY_REPO:-}
if [[ -z $gateway_repo ]]; then
  gateway_repo=$(node -e '
    const source = require("node:fs").readFileSync(process.argv[1], "utf8");
    const runtime = source.match(/^const runtime = (".*");$/m);
    if (runtime) process.stdout.write(JSON.parse(runtime[1]));
  ' "$stage/server.js")
fi
gateway_cli="${gateway_repo:-$repo}/gateway/bin/adsb-gateway.mjs"
if [[ ! -f $gateway_cli ]]; then
  echo "Gateway missing at $gateway_cli. Set GATEWAY_REPO to the checkout used to stage the dashboard." >&2
  exit 1
fi

log="$state/services.log"
nohup "$launcher" --supervise "$stage" "$gateway_cli" </dev/null >"$log" 2>&1 9>&- &
pid=$!
# Until startup succeeds we own this child, including during an interrupt.
rollback() {
  kill -TERM "$pid" 2>/dev/null || true
  wait "$pid" 2>/dev/null || true
  rm -f "$state/launcher"
}
trap rollback EXIT
trap 'exit 1' INT TERM HUP
if started=$(LC_ALL=C ps -p "$pid" -o lstart=); then
  printf '%s\n%s\n' "$pid" "$started" > "$state/launcher"
fi

# Both direct children must own listeners. The dashboard starts listening only
# after its Workbench is ready. An unrelated server on a busy port cannot pass.
for ((i=0; i<200; i++)); do
  kill -0 "$pid" 2>/dev/null || break
  children=$(pgrep -P "$pid" | paste -sd, -) || true
  if [[ -n $children ]]; then
    listeners=$(lsof -nP -a -p "$children" -iTCP -sTCP:LISTEN -t | sort -u | wc -l) || true
    if (( listeners == 2 )) && managed_launcher; then
      trap - EXIT INT TERM HUP
      echo "Dashboard ready at http://127.0.0.1:${PORT:-8001}/"
      echo "Logs: $log"
      exit 0
    fi
  fi
  sleep 0.1
done
echo "Could not start the ADS-B services. See $log" >&2
tail -n 15 "$log" >&2
exit 1
