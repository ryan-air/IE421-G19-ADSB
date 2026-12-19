#!/usr/bin/env bash
# Stop the background services launched by this checkout's start.sh.
set -euo pipefail

repo=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)
state="$repo/core/build/manual-run"
launcher="$repo/start.sh"

# Shared with start.sh. The kernel releases the lock even if the caller exits
# unexpectedly. The background launcher must close its copy of descriptor 9.
lock_services() {
  umask 077
  mkdir -p "$state"
  exec 9>"$state/lock"
  python3 -c 'import fcntl; fcntl.flock(9, fcntl.LOCK_EX)'
  ps -p "$$" -o pid= >/dev/null
}

managed_launcher() {
  local command started
  [[ -f "$state/launcher" ]] || return 1
  { read -r pid && IFS= read -r started; } < "$state/launcher" || return 1
  [[ $pid =~ ^[1-9][0-9]*$ ]] || return 1
  [[ "$(LC_ALL=C ps -p "$pid" -o lstart=)" == "$started" ]] || return 1
  command=$(ps -ww -p "$pid" -o command=) || return 1
  [[ " $command " == *" $launcher --supervise "* ]]
}

stop_services() {
  if managed_launcher; then
    kill -TERM "$pid" 2>/dev/null || ! managed_launcher || return 1
    # The launcher waits for the gateway and dashboard. The dashboard closes
    # its Workbench and replay processes on exit.
    for ((i=0; i<150; i++)); do
      managed_launcher || break
      sleep 0.1
    done
    if managed_launcher; then
      echo "Services are still stopping. See $state/services.log" >&2
      return 1
    fi
    echo "Stopped the ADS-B services."
  else
    echo "No background launcher is running for this checkout."
  fi
  rm -f "$state/launcher"
}

if [[ ${BASH_SOURCE[0]} == "$0" ]]; then
  if (( $# )); then echo "Usage: ./stop.sh" >&2; exit 2; fi
  lock_services
  stop_services
fi
