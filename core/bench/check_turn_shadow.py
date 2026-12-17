"""Run the real gateway in shadow mode against a local adsb-publish recording."""
import argparse
import json
from pathlib import Path
import socket
import subprocess
import time
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parents[2]


def free_port(kind):
    with socket.socket(socket.AF_INET, kind) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def get(port, path):
    with urlopen(f"http://127.0.0.1:{port}/{path}", timeout=4) as response:
        return json.load(response)


def wait_for_gateway(port, process):
    for _ in range(30):
        if process.poll() is not None:
            raise RuntimeError("Gateway exited during startup")
        try:
            get(port, "gateway/stats")
            return
        except OSError:
            time.sleep(.1)
    raise RuntimeError("Gateway did not start")


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("recording", type=Path)
    args.add_argument("--speed", type=float, default=36)
    args = args.parse_args()
    endpoints = [free_port(kind) for kind in (socket.SOCK_DGRAM, socket.SOCK_DGRAM, socket.SOCK_STREAM)]
    feed, retransmit, snapshot = [f"127.0.0.1:{port}" for port in endpoints]
    http_port = free_port(socket.SOCK_STREAM)
    gateway = ["node", ROOT / "gateway/bin/adsb-gateway.mjs", "--map-forecast", "shadow",
               "--listen", f"127.0.0.1:{http_port}", "--feed", feed,
               "--retransmit", retransmit, "--snapshot", snapshot, "--clock-helper", "none", "--quiet"]
    publisher = [ROOT / "core/build/release/tools/adsb-publish", args.recording,
                 "--feed", feed, "--bind", "127.0.0.1", "--retransmit-port", str(endpoints[1]),
                 "--snapshot-port", str(endpoints[2]), "--speed", str(args.speed), "--no-flush"]
    with subprocess.Popen(gateway, stdout=subprocess.DEVNULL) as gw:
        try:
            wait_for_gateway(http_port, gw)
            with subprocess.Popen(publisher, stdout=subprocess.DEVNULL) as pub:
                try:
                    print("sample,tracks,cones,eligible_delta,invalid_delta,request_ms,baseline_ms,turn_ms,max_separation_m",
                          flush=True)
                    previous_eligible = previous_invalid = 0
                    sample = 0
                    while pub.poll() is None:
                        started = time.monotonic()
                        aircraft = get(http_port, "api/aircraft/enriched?trails=false&prediction_time=6")
                        elapsed = (time.monotonic() - started) * 1000
                        stats = get(http_port, "gateway/stats")["turn_forecast"]
                        print(",".join(map(str, [sample, aircraft["stats"]["total"], aircraft["stats"]["withCones"],
                              stats["eligible"] - previous_eligible, stats["invalid"] - previous_invalid,
                              round(elapsed, 3), round(stats["last_baseline_ms"], 3),
                              round(stats["last_turn_ms"], 3), round(stats["last_max_separation_m"], 3)])), flush=True)
                        previous_eligible, previous_invalid = stats["eligible"], stats["invalid"]
                        sample += 1
                        time.sleep(1)
                    if pub.returncode or not previous_eligible:
                        raise RuntimeError("Recording did not produce a successful shadow run")
                finally:
                    if pub.poll() is None:
                        pub.terminate()
        finally:
            if gw.poll() is None:
                gw.terminate()
