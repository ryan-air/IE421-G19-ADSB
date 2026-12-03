#!/usr/bin/env python3
"""Local browser interface for the existing ADS-B IQ command-line tools."""

import argparse
import csv
from functools import partial
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import mimetypes
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
from threading import Lock, Thread
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CORE = ROOT / "core"
SCRIPTS = CORE / "scripts"
FIXTURE = HERE.parent / "iq-scenarios" / "collision-and-horizon.csv"
FORMATS = {"cu8": 2, "cs8": 2, "cs16": 4, "cf32": 8}
MAX_IQ_BYTES = 1024**3

# The numeric controls provide the browser schema and the server's validation rules.
FIELDS = {
    "Traffic": {
        "aircraft": ("Aircraft", 150, 1, 10000),
        "duration": ("Duration (s)", 10, 0.01, 120),
        "seed": ("Seed", 421, 0, 2**53 - 1),
        "max_range": ("Spawn radius (NM)", 180, 0.01, 1000),
        "tail": ("Noise tail (s)", 1, 0, 10),
        "ground": ("Ground aircraft fraction", 0.06, 0, 1),
        "modeac_rate": ("Mode A/C replies per aircraft (Hz)", 0, 0, 1000),
    },
    "Channel": {
        "ground_reflection": ("Ground reflection coefficient", 0.4, 0, 1),
        "k_factor": ("Effective Earth factor", 4 / 3, 0.1, 100),
        "diffraction": ("Horizon loss (dB/km)", 1, 0, 100),
    },
    "Transponder": {
        "tx_offset_sd": ("Carrier offset spread (Hz)", 120000, 0, 1000000),
        "tx_drift_sd": ("Carrier drift spread (Hz/s)", 30, 0, 10000),
        "tx_jitter_sd": ("Per-message jitter (Hz)", 20, 0, 100000),
        "tx_shadow": ("Fuselage shadow loss (dB)", 15, 0, 60),
        "tx_min_power": ("Minimum power (dBm)", 51, -50, 90),
        "tx_max_power": ("Maximum power (dBm)", 57, -50, 90),
    },
    "Receiver": {
        "latitude": ("Latitude (°)", 40.0392, -89, 89),
        "longitude": ("Longitude (°)", -88.2781, -180, 180),
        "receiver_altitude": ("Ground altitude (m)", 230, -500, 9000),
        "antenna_height": ("Antenna height (m)", 10, 0, 1000),
        "noise_figure": ("Noise figure (dB)", 6, 0, 50),
        "full_scale": ("ADC full scale (dBm)", -62, -200, 50),
        "rate": ("Sample rate (Hz)", 2400000, 2000000, 12000000),
        "ppm": ("Receiver clock error (ppm)", 0, -1000, 1000),
        "lo_drift": ("Receiver oscillator drift (ppm/s)", 0, -1, 1),
        "dc_i": ("DC offset I", 0, -1, 1),
        "dc_q": ("DC offset Q", 0, -1, 1),
        "iq_gain": ("Q gain error", 0, -0.5, 0.5),
        "iq_phase": ("IQ phase error (°)", 0, -45, 45),
    },
}
VIRTUAL = {"latitude", "longitude", "tx_min_power", "tx_max_power", "dc_i", "dc_q", "iq_gain", "iq_phase"}
SEEDED = {"aircraft", "max_range", "ground", "tx_offset_sd", "tx_drift_sd", "tx_min_power", "tx_max_power"}
ROW_FIELDS = {
    "tx_us": ("Transmit time (µs)", 0, 0, 120_000_000),
    "lat_deg": ("Latitude (°)", 40.04, -90, 90),
    "lon_deg": ("Longitude (°)", -88.28, -180, 180),
    "alt_ft": ("Altitude (ft)", 4000, -1600, 65000),
    "speed_kt": ("Speed (kt)", 200, 0, 1200),
    "track_deg": ("Track (°)", 90, 0, 360),
    "vertical_rate_fpm": ("Climb (ft/min)", 0, -20000, 20000),
    "power_dbm": ("Power (dBm)", 55, -50, 90),
    "offset_hz": ("Offset (Hz)", 0, -1000000, 1000000),
    "drift_hz_per_s": ("Drift (Hz/s)", 0, -10000, 10000),
}
REFLECTOR_FIELDS = {
    "lat": ("Latitude (°)", 40.06, -90, 90),
    "lon": ("Longitude (°)", -88.25, -180, 180),
    "alt": ("Altitude (m)", 250, -500, 20000),
    "loss": ("Loss (dB)", 15, 0, 200),
}
PRESETS = {
    "Busy airspace": {},
    "Weak signals": {"noise_figure": 22},
    "Scheduled collisions": {"mode": "schedule", "duration": 2, "format": "cs16",
                             "full_scale": -43, "tx_jitter_sd": 0, "ground_reflection": 0.35},
    "Radio horizon": {"mode": "schedule", "duration": 2, "format": "cs16", "full_scale": -43,
                      "tx_jitter_sd": 0, "ground_reflection": 0.35, "k_factor": 3,
                      "reflectors": [{"lat": 40.06, "lon": -88.25, "alt": 250, "loss": 18}]},
    "Ground-echo Doppler": {"aircraft": 60, "duration": 2, "seed": 7, "max_range": 20, "format": "cs16",
                           "full_scale": -43, "antenna_height": 900, "ground_reflection": 0.6, "reflectors": []},
    "Carrier stability": {"aircraft": 60, "duration": 60, "tx_drift_sd": 0.5, "ppm": 12, "carrier": True},
}


def fixture():
    with FIXTURE.open() as file:
        rows = csv.DictReader(line for line in file if line.strip() and not line.lstrip().startswith("#"))
        return [{key: float(row[key]) for key in ROW_FIELDS} | {"hex": row["hex"]} for row in rows]


def number(data, key, spec):
    label, default, low, high = spec
    value = data.get(key, default)
    if type(value) not in (int, float) or not low <= value <= high:
        raise ValueError(f"{label} must be between {low:g} and {high:g}.")
    return value


def flag(data, key, default=False):
    value = data.get(key, default)
    if type(value) is not bool:
        raise ValueError(f"{key} must be on or off.")
    return value


def records(data, key, fields, limit):
    rows = data.get(key, [])
    if not isinstance(rows, list) or len(rows) > limit or any(not isinstance(row, dict) for row in rows):
        raise ValueError(f"Enter at most {limit} {key} rows.")
    return [({name: number(row, name, spec) for name, spec in fields.items()}, row) for row in rows]


def configure(data):
    if not isinstance(data, dict):
        raise ValueError("Enter scenario settings before running.")
    mode = data.get("mode", "seeded")
    fmt = data.get("format", "cu8")
    antenna = data.get("antenna", "omni")
    if mode not in ("seeded", "schedule") or fmt not in tuple(FORMATS) or antenna not in ("omni", "bottom", "top"):
        raise ValueError("Choose a valid traffic mode, sample format and aircraft antenna.")
    settings = {key: number(data, key, spec) for group in FIELDS.values() for key, spec in group.items()}
    for key in ("aircraft", "seed", "receiver_altitude"):
        if settings[key] != int(settings[key]):
            raise ValueError(f"{key.replace('_', ' ').capitalize()} requires a whole number.")
    if settings["tx_max_power"] < settings["tx_min_power"] and mode == "seeded":
        raise ValueError("Maximum transmitter power must be at least the minimum power.")
    estimated_samples = math.ceil((settings["duration"] + settings["tail"] + 0.1) *
                                  settings["rate"] * (1 + settings["ppm"] / 1e6))
    if estimated_samples * FORMATS[fmt] > MAX_IQ_BYTES:
        raise ValueError("Estimated IQ size exceeds 1 GiB. Shorten the run or lower its sample rate.")
    args = ["--format", fmt, "--tx-antenna", antenna]
    for key, value in settings.items():
        if key not in VIRTUAL and (mode == "seeded" or key not in SEEDED):
            args += ["--" + key.replace("_", "-"), str(value)]
    args += ["--receiver", f'{settings["latitude"]},{settings["longitude"]}']
    args += ["--dc", f'{settings["dc_i"]},{settings["dc_q"]}',
             "--iq-imbalance", f'{settings["iq_gain"]},{settings["iq_phase"]}']
    if not flag(data, "noise", True):
        args += ["--no-noise"]
    if mode == "seeded":
        args += ["--tx-power", f'{settings["tx_min_power"]},{settings["tx_max_power"]}']
    if not flag(data, "doppler", True):
        args += ["--no-doppler"]
    if flag(data, "ground_doppler", True):
        args += ["--ground-bounce-doppler"]
    reflectors = [values for values, _ in records(data, "reflectors", REFLECTOR_FIELDS, 6)]
    for row in reflectors:
        args += ["--reflector", ",".join(str(x) for x in row.values())]
    schedule = []
    if mode == "schedule":
        for values, row in records(data, "schedule", ROW_FIELDS, 1000):
            value = row.get("hex", "")
            if not isinstance(value, str) or not re.fullmatch(r"[0-9A-Fa-f]{28}", value):
                raise ValueError("Every scheduled frame needs 28 hexadecimal digits for its DF17 payload.")
            if values["tx_us"] >= settings["duration"] * 1e6:
                raise ValueError("Every scheduled transmit time must be before the scenario ends.")
            schedule.append(values | {"hex": value.upper()})
        if not schedule:
            raise ValueError("Add at least one scheduled reply.")
        schedule.sort(key=lambda row: row["tx_us"])
        args += ["--scenario", "schedule.csv"]
    options = {key: flag(data, key) for key in ("carrier", "readsb", "retry")}
    if options["readsb"] and (settings["rate"] != 2400000 or fmt not in ("cu8", "cs16")):
        raise ValueError("The readsb comparison uses cu8 or cs16 at 2.4 MS/s.")
    return args, schedule, options


def run_tool(command, directory, log, output=None):
    with (directory / log).open("wb") as stderr:
        if output:
            with (directory / output).open("wb") as stdout:
                result = subprocess.run(command, cwd=directory, stdout=stdout, stderr=stderr, timeout=180)
        else:
            result = subprocess.run(command, cwd=directory, stdout=stderr, stderr=stderr, timeout=180)
    if result.returncode:
        with (directory / log).open("rb") as report:
            report.seek(max(0, report.seek(0, 2) - 1800))
            detail = report.read().decode(errors="replace").strip()
        raise ValueError(detail or f"{Path(command[0]).name} exited with code {result.returncode}.")


def score(directory, receiver, beast):
    name = f"{receiver}.json"
    run_tool([sys.executable, str(SCRIPTS / "iq-score.py"), "scenario.sigmf-meta", beast, "--df", "17", "--json"],
             directory, f"{receiver}-score.log", name)
    data = json.loads((directory / name).read_text())
    if data["matching"] != "time" and data["decoded"]:
        raise ValueError("Supply timestamped Beast frames for this comparison.")
    if data["matching"] == "time" and data["decoded"] and data["timing"] is None:
        raise ValueError("Clock alignment needs a decoded DF17 payload that occurs once in the scenario. "
                         "Add an isolated reply with its own payload and try again.")
    return {"matched": data["df"].get("DF17", [0])[0], "truth": data["messages"],
            "unmatched": data["false"], "bands": data["bands"]}


class App:
    def __init__(self, build, output, readsb):
        self.tools = build / "tools"
        self.output = output
        self.readsb = readsb
        self.active = False
        self.runs = {}
        self.lock = Lock()

    def start(self, data):
        args, schedule, options = configure(data)
        if options["readsb"] and not self.readsb:
            raise ValueError("Start the GUI with the path to readsb v3.16.21 to enable this comparison.")
        for name in ("adsb-iqsynth", "adsb-demod", *(("adsb-carrier",) if options["carrier"] else ())):
            if not (self.tools / name).is_file():
                raise ValueError(f"Build {name} first or point the GUI at your CMake build directory.")
        run_id = secrets.token_hex(8)
        with self.lock:
            if self.active:
                raise ValueError("A run is in progress. Wait for it to finish.")
            directory = self.output / run_id
            directory.mkdir()
            self.active = True
            self.runs[run_id] = {"status": "running", "stage": "Generating IQ", "scores": {}, "files": [], "notes": []}
        Thread(target=self.execute, args=(run_id, directory, data, args, schedule, options), daemon=True).start()
        return run_id

    def update(self, run_id, **changes):
        with self.lock:
            self.runs[run_id].update(changes)

    def execute(self, run_id, directory, data, args, schedule, options):
        files = []
        scores = {}
        notes = []
        status, stage = "ready", "Run complete"
        try:
            (directory / "settings.json").write_text(json.dumps(data, indent=2) + "\n")
            files.append("settings.json")
            if schedule:
                with (directory / "schedule.csv").open("w", newline="") as file:
                    writer = csv.DictWriter(file, fieldnames=[*ROW_FIELDS, "hex"])
                    writer.writeheader()
                    writer.writerows(schedule)
                files.append("schedule.csv")
            run_tool([str(self.tools / "adsb-iqsynth"), "-o", "scenario", *args], directory, "generator.log")
            files += ["scenario.sigmf-meta", "scenario.sigmf-data", "generator.log"]
            metadata = json.loads((directory / "scenario.sigmf-meta").read_text())
            global_info = metadata["global"]
            positions = {}
            for frame in metadata["annotations"]:
                positions.setdefault(frame["adsb:icao"], [frame["adsb:lat"], frame["adsb:lon"], frame["adsb:alt_ft"]])
            source = global_info["adsb:receiver"]
            self.update(run_id, stats=global_info["adsb:stats"], receiver=[source["lat"], source["lon"]],
                        positions=list(positions.values())[:5000], bytes=(directory / "scenario.sigmf-data").stat().st_size)
            for name in ("C++", *(("C++ timing retry",) if options["retry"] else ())):
                retry = name != "C++"
                stem = "retry" if retry else "cpp"
                self.update(run_id, stage=f"Decoding with {name}")
                run_tool([str(self.tools / "adsb-demod"), "scenario.sigmf-meta", "--beast", f"{stem}.beast",
                          *(["--timing-retry"] if retry else [])], directory, f"{stem}.log")
                scores[name] = score(directory, stem, f"{stem}.beast")
                files += [f"{stem}.beast", f"{stem}.json"]
            if options["readsb"]:
                self.update(run_id, stage="Comparing readsb")
                try:
                    run_tool([sys.executable, str(SCRIPTS / "compare-iq.py"), "scenario.sigmf-data",
                              "--format", global_info["core:datatype"].replace("ci16_le", "cs16"),
                              "--demod", str(self.tools / "adsb-demod"), "--readsb", str(self.readsb),
                              "--out", "readsb-check", "--min-recall", "0"], directory, "readsb.log")
                    shutil.copyfile(directory / "readsb-check/readsb.beast", directory / "readsb.beast")
                    scores["readsb"] = score(directory, "readsb", "readsb.beast")
                    files += ["readsb.beast", "readsb.json"]
                except (OSError, ValueError, subprocess.TimeoutExpired) as error:
                    notes.append(f"readsb comparison: {error}")
            if options["carrier"]:
                self.update(run_id, stage="Estimating carrier frequency")
                try:
                    run_tool([str(self.tools / "adsb-carrier"), "scenario.sigmf-meta", "--out", "carriers.csv"],
                             directory, "carrier.log")
                    command = [sys.executable, str(SCRIPTS / "carrier-study.py"), "carriers.csv", "--truth",
                               "scenario.sigmf-meta", "--aircraft-out", "aircraft.csv", "--json"]
                    if source["lo_drift_ppm_per_s"]:
                        command += ["--rx-drift", "10"]
                    else:
                        command += ["--rx-ppm", str(source["ppm"])]
                    run_tool(command, directory, "study.log", "carrier.json")
                    metrics = json.loads((directory / "carrier.json").read_text())["metrics"]
                    self.update(run_id, carrier={key: value for key, value in metrics.items()
                                                 if type(value) is int or (type(value) is float and math.isfinite(value))})
                    files += ["carriers.csv", "aircraft.csv", "carrier.json"]
                except (OSError, ValueError, subprocess.TimeoutExpired) as error:
                    notes.append(f"Carrier study: {error}")
        except (OSError, ValueError, subprocess.TimeoutExpired) as error:
            files.extend(name for name in ("generator.log", "cpp.log", "retry.log")
                         if name not in files and (directory / name).is_file())
            status, stage = "error", str(error)
        finally:
            with self.lock:
                self.runs[run_id].update(status=status, stage=stage, scores=scores, files=files, notes=notes)
                self.active = False

    def import_matlab(self, run_id, raw):
        directory = self.output / run_id
        with self.lock:
            state = self.runs.get(run_id)
            if self.active or not state or state["status"] != "ready":
                raise ValueError("A completed run is required for MATLAB scoring.")
            self.active = True
        try:
            if len(raw) < 2 or raw[:2] not in (b"\x1a2", b"\x1a3"):
                raise ValueError("Choose the timestamped .beast file from decodeSigmf.")
            (directory / "matlab.beast").write_bytes(raw)
            result = score(directory, "matlab", "matlab.beast")
            with self.lock:
                state["scores"]["MATLAB"] = result
                state["files"] += [name for name in ("matlab.beast", "matlab.json") if name not in state["files"]]
        finally:
            with self.lock:
                self.active = False


class Handler(BaseHTTPRequestHandler):
    def __init__(self, *args, app, **kwargs):
        self.app = app
        super().__init__(*args, **kwargs)

    def local(self):
        hosts = {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}
        origin = self.headers.get("Origin")
        return self.headers.get("Host") in hosts and (origin is None or origin in {f"http://{host}" for host in hosts})

    def headers_for(self, status, media, size):
        self.send_response(status)
        self.send_header("Content-Type", media)
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", "default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'")
        self.send_header("X-Content-Type-Options", "nosniff")

    def respond(self, value, status=HTTPStatus.OK):
        data = json.dumps(value, allow_nan=False).encode()
        self.headers_for(status, "application/json", len(data))
        self.end_headers()
        self.wfile.write(data)

    def send_file(self, path, attachment=False):
        with path.open("rb") as file:
            media = "application/octet-stream" if attachment else (mimetypes.guess_type(path.name)[0] or "text/plain")
            self.headers_for(HTTPStatus.OK, media, path.stat().st_size)
            if attachment:
                self.send_header("Content-Disposition", f'attachment; filename="{path.name}"')
            self.end_headers()
            shutil.copyfileobj(file, self.wfile, 1 << 20)

    def do_GET(self):
        if not self.local():
            return self.respond({"error": "Open this application on localhost."}, HTTPStatus.FORBIDDEN)
        path = urlsplit(self.path).path
        assets = {"/": "index.html", "/app.css": "app.css", "/app.js": "app.js"}
        if path in assets:
            return self.send_file(HERE / assets[path])
        if path == "/api/schema":
            return self.respond({"groups": FIELDS, "schedule": ROW_FIELDS, "reflector": REFLECTOR_FIELDS,
                                 "fixture": fixture(), "presets": PRESETS, "readsb": bool(self.app.readsb)})
        match = re.fullmatch(r"/api/runs/([0-9a-f]{16})(?:/([a-z][a-z0-9.-]+))?", path)
        if match:
            run_id, filename = match.groups()
            with self.app.lock:
                state = self.app.runs.get(run_id)
                snapshot = json.loads(json.dumps(state))
            if state is not None:
                if filename is None:
                    return self.respond(snapshot)
                if filename in snapshot["files"]:
                    return self.send_file(self.app.output / run_id / filename, attachment=True)
        self.respond({"error": "This run or file was not found."}, HTTPStatus.NOT_FOUND)

    def do_POST(self):
        if not self.local() or self.headers.get("X-IQ-Workbench") != "1":
            return self.respond({"error": "Use the local application to submit a run."}, HTTPStatus.FORBIDDEN)
        path = urlsplit(self.path).path
        matlab = re.fullmatch(r"/api/runs/([0-9a-f]{16})/matlab", path)
        if path != "/api/runs" and not matlab:
            return self.respond({"error": "This operation was not found."}, HTTPStatus.NOT_FOUND)
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= (8_000_000 if matlab else 1_000_000):
                raise ValueError("This submission is empty or too large.")
            expected_type = "application/octet-stream" if matlab else "application/json"
            if self.headers.get_content_type() != expected_type:
                raise ValueError(f"Expected {expected_type}.")
            data = self.rfile.read(size)
            if matlab:
                self.app.import_matlab(matlab[1], data)
                self.respond({"id": matlab[1]})
            else:
                self.respond({"id": self.app.start(json.loads(data))}, HTTPStatus.ACCEPTED)
        except (ValueError, OSError, subprocess.TimeoutExpired) as error:
            self.respond({"error": str(error)}, HTTPStatus.BAD_REQUEST)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--build", type=Path, default=CORE / "build/release")
    parser.add_argument("--output", type=Path, default=CORE / "build/iq-gui")
    parser.add_argument("--readsb", type=Path)
    args = parser.parse_args()
    if args.readsb and not args.readsb.is_file():
        parser.error("--readsb must point to the readsb v3.16.21 executable")
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    app = App(args.build.resolve(), output, args.readsb.resolve() if args.readsb else None)
    with ThreadingHTTPServer(("127.0.0.1", args.port), partial(Handler, app=app)) as server:
        print(f"Open http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
