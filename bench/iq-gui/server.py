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
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
from threading import Lock, Thread
from urllib.parse import urlsplit

from generators import CPP_ONLY, FORMATS, SAMPLE_BYTES, SEEDED_FIELDS, cpp_args, matlab_command, read_recording, write_schedule

from recordings import MAX_META_BYTES, numeric, receiver_position, save_pair, save_samples, validate_pair

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CORE = ROOT / "core"
SCRIPTS = CORE / "scripts"
FIXTURE = HERE.parent / "iq-scenarios" / "collision-and-horizon.csv"
MAX_IQ_BYTES = 1024**3
sys.path.insert(0, str(SCRIPTS))
from beast_frames import parse_beast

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
COLLISION = {
    "mode": "schedule", "duration": 2, "seed": 1, "format": "cs16", "full_scale": -43,
    "tx_jitter_sd": 0, "ground_reflection": 0.35,
    "reflectors": [{"lat": 40.06, "lon": -88.25, "alt": 250, "loss": 18}],
}
PRESETS = {
    "Busy airspace": {},
    "Weak signals": {"noise_figure": 22},
    "Scheduled collisions": COLLISION,
    "Radio horizon": COLLISION | {"k_factor": 3},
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
    generator = data.get("generator", "cpp")
    mode = data.get("mode", "seeded")
    fmt = data.get("format", "cu8")
    antenna = data.get("antenna", "omni")
    capture_profile = data.get("capture_profile", "none")
    if generator not in ("cpp", "matlab") or mode not in ("seeded", "schedule") or fmt not in tuple(FORMATS) or antenna not in ("omni", "bottom", "top"):
        raise ValueError("Choose a valid generator, traffic mode, sample format and aircraft antenna.")
    if capture_profile not in ("none", "rx1", "rx2"):
        raise ValueError("Choose a valid capture RF profile.")
    fields = {key: spec for group in FIELDS.values() for key, spec in group.items()}
    settings = {key: number(data, key, spec) for key, spec in fields.items()}
    for key in ("aircraft", "seed", "receiver_altitude"):
        if settings[key] != int(settings[key]):
            raise ValueError(f"{key.replace('_', ' ').capitalize()} requires a whole number.")
        settings[key] = int(settings[key])
    if settings["tx_max_power"] < settings["tx_min_power"] and mode == "seeded":
        raise ValueError("Maximum transmitter power must be at least the minimum power.")
    if capture_profile != "none" and (generator != "matlab" or settings["rate"] != 2400000):
        raise ValueError("Capture RF profiles use the MATLAB generator at 2.4 MS/s.")
    if generator == "matlab":
        if settings["seed"] >= 2**32:
            raise ValueError("MATLAB seeds must be at most 4294967295.")
        unsupported = [fields[key][0] for key in sorted(CPP_ONLY & fields.keys())
                       if key in data and settings[key] != fields[key][1]]
        if unsupported:
            raise ValueError("Use C++ for these settings: " + ", ".join(unsupported) + ".")
    clock_ratio = 1 + settings["ppm"] / 1e6
    estimated_samples = math.ceil((settings["duration"] + settings["tail"] + 0.1) *
                                  settings["rate"] * clock_ratio)
    if estimated_samples * SAMPLE_BYTES[FORMATS[fmt]] > MAX_IQ_BYTES:
        raise ValueError("Estimated IQ size exceeds 1 GiB. Shorten the run or lower its sample rate.")
    reflectors = [values for values, _ in records(data, "reflectors", REFLECTOR_FIELDS, 6)]
    schedule = []
    if mode == "schedule":
        for values, row in records(data, "schedule", ROW_FIELDS, 1000):
            value = row.get("hex", "")
            if not isinstance(value, str) or not re.fullmatch(r"[0-9A-Fa-f]{28}", value):
                raise ValueError("Every scheduled frame needs 28 hexadecimal digits for its DF17 payload.")
            tx_ns = math.floor(values["tx_us"] * 1000 + 0.5)
            duration_ns = math.floor(settings["duration"] * 1e9 + 0.5)
            if tx_ns >= duration_ns:
                raise ValueError("Every scheduled transmit time must be before the scenario ends.")
            schedule.append(values | {"hex": value.upper()})
        if not schedule:
            raise ValueError("Add at least one scheduled reply.")
        schedule.sort(key=lambda row: row["tx_us"])
        validate_schedule(schedule)
    options = {key: flag(data, key) for key in ("carrier", "readsb", "retry")}
    if options["readsb"] and (settings["rate"] != 2400000 or fmt not in ("cu8", "cs16")):
        raise ValueError("The readsb comparison uses cu8 or cs16 at 2.4 MS/s.")
    return settings | options | {
        "generator": generator, "mode": mode, "format": fmt, "antenna": antenna,
        "terrain": flag(data, "terrain"), "noise": flag(data, "noise", True), "doppler": flag(data, "doppler", True),
        "ground_doppler": flag(data, "ground_doppler", True),
        "reflectors": reflectors, "schedule": schedule, "capture_profile": capture_profile,
    }


def validate_schedule(schedule):
    transmitters = {}
    for row in schedule:
        payload = int(row["hex"], 16)
        address = row["hex"][2:8]
        if payload >> 107 != 17 or address == "000000":
            raise ValueError("Scheduled frames must be DF17 with a nonzero aircraft address.")
        remainder = payload
        for bit in range(111, 23, -1):
            if remainder & (1 << bit):
                remainder ^= 0x1FFF409 << (bit - 24)
        if remainder:
            raise ValueError("Scheduled DF17 frames need a valid CRC.")
        rf = tuple(row[name] for name in ("power_dbm", "offset_hz", "drift_hz_per_s"))
        tx_ns = math.floor(row["tx_us"] * 1000 + 0.5)
        if address in transmitters:
            previous_rf, previous_tx = transmitters[address]
            if previous_rf != rf or tx_ns - previous_tx < 120000:
                raise ValueError("Each aircraft needs fixed RF settings and at least 120 µs between replies.")
        transmitters[address] = (rf, tx_ns)


def run_tool(command, directory, log, output=None, *, env=None, timeout=180):
    with (directory / log).open("wb") as stderr:
        if output:
            with (directory / output).open("wb") as stdout:
                result = subprocess.run(command, cwd=directory, stdout=stdout, stderr=stderr, timeout=timeout, env=env)
        else:
            result = subprocess.run(command, cwd=directory, stdout=stderr, stderr=stderr, timeout=timeout, env=env)
    if result.returncode:
        with (directory / log).open("rb") as report:
            report.seek(max(0, report.seek(0, 2) - 1800))
            detail = report.read().decode(errors="replace").strip()
        raise ValueError(detail or f"{Path(command[0]).name} exited with code {result.returncode}.")


def export_replay(tools, directory, receiver, source="synthetic-iq"):
    """Package baseline decoder output for the existing track replay pipeline."""
    importer = tools / "adsb-beast-import"
    if not importer.is_file() or not (directory / "cpp.beast").stat().st_size:
        return None
    filename = "scenario.adsbrec"
    args = [str(importer), "cpp.beast", "-o", filename, "--source", source]
    if receiver:
        args.extend(["--receiver", ",".join(map(str, receiver))])
    run_tool(args, directory, "replay.log")
    return filename


def score(directory, receiver, beast):
    name = f"{receiver}.json"
    command = [sys.executable, str(SCRIPTS / "iq-score.py"), "scenario.sigmf-meta", beast, "--df", "17", "--json"]
    # adsb-demod timestamps start at sample zero. An isolated reflected copy
    # must never set the time origin for all other decoded transmissions.
    if receiver in ("cpp", "retry"):
        command.append("--clock-metrics")
    run_tool(command, directory, f"{receiver}-score.log", name)
    data = json.loads((directory / name).read_text())
    if data["matching"] != "time" and data["decoded"]:
        raise ValueError("Supply timestamped Beast frames for this comparison.")
    if data["matching"] == "time" and data["decoded"] and data["timing"] is None:
        raise ValueError("Clock alignment needs a decoded DF17 payload that occurs once in the scenario. "
                         "Add an isolated reply with its own payload and try again.")
    return {"matched": data["df"].get("DF17", [0])[0], "truth": data["messages"],
            "unmatched": data["false"], "bands": data["bands"]}


def decode_result(directory, stem, truth, scores, files, name):
    beast = f"{stem}.beast"
    files.append(beast)
    if truth:
        scores[name] = score(directory, stem, beast)
        files.append(f"{stem}.json")
    else:
        packets = parse_beast((directory / beast).read_bytes())
        scores[name] = {"decoded": sum(len(h) == 28 and int(h[:2], 16) >> 3 == 17 for _, h in packets)}


class App:
    def __init__(self, build, output, readsb, matlab=None, capture_profile=None, terrain=None, dashboard_origin=None):
        self.tools = build / "tools"
        self.output = output
        self.readsb = readsb
        self.matlab = matlab
        self.capture_profile = capture_profile
        self.terrain = terrain
        self.dashboard_origin = dashboard_origin
        self.active = False
        self.runs = {}
        self.lock = Lock()

    def prepared_runs(self):
        # The output directory appears with the first run; until then nothing is prepared.
        try:
            names = [path.name for path in self.output.iterdir() if path.is_dir()]
        except FileNotFoundError:
            names = []
        runs = (self.prepared_run(name) for name in names)
        return sorted((run for run in runs if run), key=lambda run: (run["label"], run["id"]))

    def prepared_run(self, run_id):
        if not re.fullmatch(r"[0-9a-f]{16}", run_id):
            return None
        directory = self.output / run_id
        try:
            metadata = json.loads((directory / "prepared.json").read_text())
            channels = metadata["channels"]
            if not isinstance(metadata["label"], str) or not isinstance(channels, list) or len(channels) not in (1, 2):
                return None
        except (OSError, ValueError, KeyError, TypeError):
            return None
        files = ["scenario.adsbrec", "beam.json"]
        if len(channels) == 2:
            files.append("rx2.adsbrec")
        if not all((directory / name).is_file() for name in files):
            return None
        return dict(id=run_id, label=metadata["label"], channels=channels, captureDay=metadata.get("captureDay"),
                    files=files, mapStatus="ready", beamStatus="ready", status="ready", stage="Analysis complete")

    def start(self, data):
        options = configure(data)
        if options["readsb"] and not self.readsb:
            raise ValueError("Start the GUI with the path to readsb v3.16.21 to enable this comparison.")
        if options["generator"] == "matlab" and not self.matlab:
            raise ValueError("Start the workbench with --matlab PATH to generate with MATLAB.")
        if options["capture_profile"] != "none" and not self.capture_profile:
            raise ValueError("Start the workbench with --capture-profile PATH to use a local RF profile.")
        if options["terrain"] and not self.terrain:
            raise ValueError("Start the workbench with --terrain PATH to use an elevation grid.")
        return self.launch(options)

    def import_recording(self, raw, stream, size, data):
        if not isinstance(data, dict) or set(data) - {"retry", "carrier", "readsb"}:
            raise ValueError("Only receiver options are supported for imported recordings.")
        options = {key: flag(data, key) for key in ("retry", "carrier", "readsb")}
        meta, truth = validate_pair(raw, size, MAX_IQ_BYTES)
        info = meta["global"]
        if options["readsb"] and (not self.readsb or info["core:sample_rate"] != 2400000
                                  or info["core:datatype"] not in ("cu8", "ci16_le")):
            raise ValueError("The readsb comparison needs readsb and cu8 or cs16 at 2.4 MS/s.")
        options.update(generator="import", truth=truth)
        return self.launch(options, (raw, stream, size, meta))

    def reserve_run(self):
        run_id = secrets.token_hex(8)
        with self.lock:
            if self.active:
                raise ValueError("A run is in progress. Wait for it to finish.")
            directory = self.output / run_id
            directory.mkdir()
            self.active = True
        return run_id, directory

    def import_beam(self, spec, stream, size):
        if not isinstance(spec, dict):
            raise ValueError("Missing recording settings.")
        channels = spec.get("channels")
        if not isinstance(channels, list) or len(channels) not in (1, 2):
            raise ValueError("Choose one or two IQ channels.")
        total = 0
        for channel in channels:
            if not isinstance(channel, dict):
                raise ValueError("Invalid channel description.")
            meta, data = channel.get("meta"), channel.get("data")
            if type(meta) is not int or type(data) is not int or not 0 <= meta <= MAX_META_BYTES or not 0 < data <= MAX_IQ_BYTES:
                raise ValueError("Each channel supports up to 1 GiB of IQ and 32 MiB of metadata.")
            if not isinstance(channel.get("name"), str) or not 0 < len(channel["name"]) <= 255:
                raise ValueError("Missing channel filename.")
            total += meta + data
        if size != total or len({bool(c["meta"]) for c in channels}) != 1:
            raise ValueError("Choose a matching input type and complete files for each channel.")
        args = []
        if not channels[0]["meta"]:
            fmt, rate, center = (spec.get(k) for k in ("format", "rate", "center"))
            if fmt not in (*FORMATS, "sc16q11") or not numeric(rate) or not 1.9e6 <= rate <= 100e6:
                raise ValueError("Specify the raw sample format and rate (1.9–100 MS/s).")
            args += ["--format", fmt, "--rate", str(rate)]
            if center is not None:
                if not numeric(center) or center <= 0:
                    raise ValueError("The tuning frequency must be positive.")
                args += ["--center-hz", str(center)]
        delay = spec.get("delay")
        if delay is not None:
            if type(delay) is not int or len(channels) != 2:
                raise ValueError("A known RX2 delay must be a whole number of samples for a paired recording.")
            args += ["--rx2-delay-samples", str(delay)]
        for tool in ("adsb-demod", "adsb-beast-import", "adsb-decode", "adsb-carrier"):
            if not (self.tools / tool).is_file():
                raise ValueError(f"Build {tool} in the workbench build directory first.")
        run_id, directory = self.reserve_run()
        try:
            inputs = directory / "inputs"
            inputs.mkdir()
            paths = []
            receiver = None
            raw_args = [] if channels[0]["meta"] else ["--format", fmt, "--rate", str(rate)]
            for index, channel in enumerate(channels, 1):
                sub = inputs / str(index)
                sub.mkdir()
                if channel["meta"]:
                    raw = stream.read(channel["meta"])
                    meta, _ = validate_pair(raw, channel["data"], MAX_IQ_BYTES)
                    center = (meta.get("captures") or [{}])[0].get("core:frequency")
                    if center is not None and (not numeric(center) or center <= 0):
                        raise ValueError("Invalid SigMF tuning frequency.")
                    if index == 1:
                        receiver = receiver_position(meta["global"])
                    save_pair(sub, raw, stream, channel["data"], meta["global"].get("core:sha512"))
                    paths.append(sub / "scenario.sigmf-meta")
                else:
                    path = sub / "samples.iq"
                    save_samples(path, stream, channel["data"])
                    paths.append(path)
            if len(paths) == 2:
                args += ["--rx2", str(paths[1])]
            with self.lock:
                self.runs[run_id] = dict(status="running", stage="Decoding IQ and measuring replies", files=[], beamStatus="running", mapStatus="running",
                                         channels=[c["name"] for c in channels], truth=False)
            Thread(target=self.execute_import, args=(run_id, directory, paths[0], args, raw_args, receiver),
                   daemon=True).start()
        except Exception:
            shutil.rmtree(directory, ignore_errors=True)
            with self.lock:
                self.runs.pop(run_id, None)
                self.active = False
            raise
        return run_id

    def measure_beam(self, run_id, directory, first, args):
        try:
            run_tool([sys.executable, HERE.parent / "coherent/analyze_recording.py", first, *args,
                      "--tools", self.tools, "--carrier", "--output", directory / "beam.json"],
                     directory, "beam.log", timeout=None)
            self.update(run_id, beamStatus="ready")
        except (ValueError, OSError) as error:
            self.update(run_id, beamStatus="error", beamError=str(error))

    def execute_import(self, run_id, directory, first, args, raw_args, receiver):
        beam = Thread(target=self.measure_beam, args=(run_id, directory, first, args))
        beam.start()
        try:
            run_tool([self.tools / "adsb-demod", first, *raw_args, "--beast", "cpp.beast"],
                     directory, "cpp.log", timeout=None)
            replay = export_replay(self.tools, directory, receiver, "imported-iq")
            if replay:
                self.update(run_id, mapStatus="ready", files=[replay])
            else:
                self.update(run_id, mapStatus="error", mapError="No decoded frames for map replay.")
        except (ValueError, OSError, subprocess.TimeoutExpired) as error:
            self.update(run_id, mapStatus="error", mapError=str(error))
        finally:
            beam.join()
            (directory / "cpp.beast").unlink(missing_ok=True)
            shutil.rmtree(directory / "inputs", ignore_errors=True)
            with self.lock:
                state = self.runs[run_id]
                if state["beamStatus"] == "ready":
                    state["files"].append("beam.json")
                state.update(status=state["beamStatus"], stage=state.get("beamError", "Analysis complete"))
                self.active = False

    def launch(self, options, upload=None):
        required = ["adsb-demod"]
        if options["generator"] == "cpp":
            required.append("adsb-iqsynth")
        if options["carrier"]:
            required.append("adsb-carrier")
        for name in required:
            if not (self.tools / name).is_file():
                raise ValueError(f"Build {name} first or point the GUI at your CMake build directory.")
        run_id, directory = self.reserve_run()
        try:
            # Finish reading the HTTP body before returning control to the request handler.
            meta = None
            if upload:
                raw, stream, size, meta = upload
                save_pair(directory, raw, stream, size, meta["global"].get("core:sha512"))
            with self.lock:
                self.runs[run_id] = {"status": "running", "stage": "Reading IQ" if upload else "Generating IQ",
                                     "generator": options["generator"], "scores": {}, "files": [], "notes": [],
                                     "truth": options.get("truth", True)}
            if upload:
                self.update(run_id, channels=["RX1"], beamStatus="running", mapStatus="running")
            Thread(target=self.execute, args=(run_id, directory, options, meta), daemon=True).start()
        except Exception:
            with self.lock:
                self.runs.pop(run_id, None)
                self.active = False
            shutil.rmtree(directory, ignore_errors=True)
            raise
        return run_id

    def update(self, run_id, **changes):
        with self.lock:
            self.runs[run_id].update(changes)

    def generate(self, directory, options, files):
        (directory / "settings.json").write_text(json.dumps(options, indent=2) + "\n")
        files.append("settings.json")
        schedule = options["schedule"]
        if schedule:
            write_schedule(directory, schedule, ROW_FIELDS)
            files.append("schedule.csv")
        if options["generator"] == "matlab":
            (directory / "matlab-scenario.json").write_text(json.dumps({"version": 2} | options) + "\n")
            files.append("matlab-scenario.json")
            env = os.environ | {
                "ADSB_WORKBENCH_MATLAB": str(HERE.parent / "matlab"),
                "ADSB_WORKBENCH_TERRAIN": str(self.terrain or ""),
                "ADSB_WORKBENCH_CAPTURE_PROFILE": str(self.capture_profile or ""),
            }
            run_tool(matlab_command(self.matlab, directory), directory, "generator.log", env=env)
        else:
            fields = [key for group in FIELDS.values() for key in group]
            run_tool([str(self.tools / "adsb-iqsynth"), "-o", "scenario", *cpp_args(options, fields, self.terrain)],
                     directory, "generator.log")
        files.append("generator.log")
        return read_recording(directory, options, MAX_IQ_BYTES)

    def execute(self, run_id, directory, options, metadata=None):
        files = []
        scores = {}
        notes = []
        status, stage = "error", "Run failed"
        truth = options.get("truth", True)
        beam = None
        if options["generator"] == "import":
            beam = Thread(target=self.measure_beam, args=(run_id, directory, directory / "scenario.sigmf-meta", []))
            beam.start()
        try:
            if metadata is None:
                metadata, receiver, size = self.generate(directory, options, files)
            else:
                receiver = receiver_position(metadata["global"])
                size = (directory / "scenario.sigmf-data").stat().st_size
            files += ["scenario.sigmf-meta", "scenario.sigmf-data"]
            global_info = metadata["global"]
            positions = {}
            frames = metadata.get("annotations", [])
            if receiver and truth:
                for frame in frames:
                    coords = [frame.get(k) for k in ("adsb:lat", "adsb:lon", "adsb:alt_ft")]
                    if all(map(numeric, coords)) and isinstance(frame.get("adsb:icao"), str):
                        positions.setdefault(frame["adsb:icao"], coords)
                    if len(positions) == 5000:
                        break
            source = global_info.get("adsb:receiver", {})
            stats = global_info.get("adsb:stats", {}).copy()
            stats.setdefault("rendered", len(frames))
            stats.setdefault("transmissions", len(frames))
            if "collided" not in stats:
                stats["collided"] = sum(bool(f.get("adsb:collided")) for f in frames)
            self.update(run_id, stats=stats, receiver=receiver, positions=list(positions.values()), bytes=size,
                        rate=global_info["core:sample_rate"], datatype=global_info["core:datatype"],
                        terrain=global_info.get("adsb:terrain"))
            iq = ["scenario.sigmf-meta", "--format", global_info["core:datatype"],
                  "--rate", str(global_info["core:sample_rate"])]
            for name in ("C++", *(("C++ timing retry",) if options["retry"] else ())):
                retry = name != "C++"
                stem = "retry" if retry else "cpp"
                self.update(run_id, stage=f"Decoding with {name}")
                run_tool([str(self.tools / "adsb-demod"), *iq, "--beast", f"{stem}.beast",
                          *(["--timing-retry"] if retry else [])], directory, f"{stem}.log")
                decode_result(directory, stem, truth, scores, files, name)
            try:
                replay = export_replay(self.tools, directory, receiver,
                                       "imported-iq" if options["generator"] == "import" else "synthetic-iq")
                if replay:
                    files.append(replay)
                    if beam:
                        self.update(run_id, mapStatus="ready", files=list(files))
                elif beam:
                    self.update(run_id, mapStatus="error", mapError="No decoded frames for map replay.")
            except (OSError, ValueError, subprocess.TimeoutExpired) as error:
                notes.append(f"Replay export: {error}")
                if beam:
                    self.update(run_id, mapStatus="error", mapError=str(error))
            if options["readsb"]:
                self.update(run_id, stage="Comparing readsb")
                try:
                    run_tool([sys.executable, str(SCRIPTS / "compare-iq.py"), "scenario.sigmf-data",
                              "--format", global_info["core:datatype"].replace("ci16_le", "cs16"),
                              "--demod", str(self.tools / "adsb-demod"), "--readsb", str(self.readsb),
                              "--out", "readsb-check", "--min-recall", "0"], directory, "readsb.log")
                    shutil.copyfile(directory / "readsb-check/readsb.beast", directory / "readsb.beast")
                    decode_result(directory, "readsb", truth, scores, files, "readsb")
                except (OSError, ValueError, subprocess.TimeoutExpired) as error:
                    notes.append(f"readsb comparison: {error}")
            if options["carrier"]:
                self.update(run_id, stage="Estimating carrier frequency")
                try:
                    carrier_command = [str(self.tools / "adsb-carrier"), *iq, "--out", "carriers.csv"]
                    if "origin_lla" in source:
                        lat, lon, alt = source["origin_lla"]
                        carrier_command += ["--receiver", f'{lat},{lon},{alt+source.get("height_m", 0)}']
                    run_tool(carrier_command, directory, "carrier.log")
                    files.append("carriers.csv")
                    command = [sys.executable, str(SCRIPTS / "carrier-study.py"), "carriers.csv",
                               "--aircraft-out", "aircraft.csv", "--json"]
                    if truth and "adsb:transmitters" in global_info:
                        command += ["--truth", "scenario.sigmf-meta"]
                    if source.get("lo_drift_ppm_per_s", 0) or source.get("lo_drift_hz_per_s", 0):
                        command += ["--rx-drift", "10"]
                    elif "ppm" in source or "lo_offset_hz" in source:
                        command += ["--rx-ppm", str(source.get("ppm", source.get("lo_offset_hz", 0) / 1090))]
                    run_tool(command, directory, "study.log", "carrier.json")
                    metrics = json.loads((directory / "carrier.json").read_text())["metrics"]
                    self.update(run_id, carrier={key: value for key, value in metrics.items()
                                                 if type(value) is int or (type(value) is float and math.isfinite(value))})
                    files += ["aircraft.csv", "carrier.json"]
                except (OSError, ValueError, subprocess.TimeoutExpired) as error:
                    notes.append(f"Carrier study: {error}")
            status, stage = "ready", "Run complete"
        except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as error:
            files.extend(name for name in ("generator.log", "cpp.log", "retry.log")
                         if name not in files and (directory / name).is_file())
            status, stage = "error", str(error)
        finally:
            if beam:
                if self.runs[run_id]["mapStatus"] == "running":
                    self.update(run_id, mapStatus="error", mapError=stage)
                beam.join()
                if self.runs[run_id]["beamStatus"] == "ready":
                    files.append("beam.json")
            with self.lock:
                self.runs[run_id].update(status=status, stage=stage, scores=scores, files=files, notes=notes)
                self.active = False

    def import_matlab(self, run_id, raw):
        directory = self.output / run_id
        with self.lock:
            state = self.runs.get(run_id)
            if self.active or not state or state["status"] != "ready":
                raise ValueError("A completed run is required for MATLAB scoring.")
            if not state.get("truth", True):
                raise ValueError("Scoring requires ADS-B transmission truth.")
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

    def headers_for(self, status, media, size, beam_page=False):
        self.send_response(status)
        self.send_header("Content-Type", media)
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-store")
        parent = self.app.dashboard_origin or "'none'"
        if beam_page:
            parent = " ".join(filter(None, ("'self'", self.app.dashboard_origin)))
        self.send_header("Content-Security-Policy",
                         f"default-src 'self'; object-src 'none'; frame-ancestors {parent}; base-uri 'none'")
        self.send_header("X-Content-Type-Options", "nosniff")

    def respond(self, value, status=HTTPStatus.OK):
        data = json.dumps(value, allow_nan=False).encode()
        self.headers_for(status, "application/json", len(data))
        self.end_headers()
        self.wfile.write(data)

    def send_file(self, path, attachment=False):
        with path.open("rb") as file:
            media = "application/octet-stream" if attachment else (mimetypes.guess_type(path.name)[0] or "text/plain")
            self.headers_for(HTTPStatus.OK, media, path.stat().st_size, beam_page=path == HERE / "beam.html")
            if attachment:
                self.send_header("Content-Disposition", f'attachment; filename="{path.name}"')
            self.end_headers()
            shutil.copyfileobj(file, self.wfile, 1 << 20)

    def do_GET(self):
        if not self.local():
            return self.respond({"error": "Open this application on localhost."}, HTTPStatus.FORBIDDEN)
        path = urlsplit(self.path).path
        assets = {"/": "index.html", "/app.css": "app.css", "/app.js": "app.js"}
        if path in ("/replay-rf.mjs", "/site-trace.mjs"):
            return self.send_file(HERE.parent / "matlab/beamforming" / path[1:])
        if path in ("/beam.html", "/beam.js"):
            return self.send_file(HERE / path[1:])
        if path in assets:
            return self.send_file(HERE / assets[path])
        if path == "/api/dashboard":
            origins = (self.app.dashboard_origin or "").split()
            return self.respond({"origin": origins[0] if origins else None})
        if path == "/api/prepared-recordings":
            return self.respond(self.app.prepared_runs())
        if path == "/api/schema":
            return self.respond({"maxIQ": MAX_IQ_BYTES, "maxMeta": MAX_META_BYTES,
                                 "dashboardOrigin": (self.app.dashboard_origin or "").split(" ")[0],
                                 "groups": FIELDS, "schedule": ROW_FIELDS, "reflector": REFLECTOR_FIELDS,
                                 "fixture": fixture(), "presets": PRESETS, "readsb": bool(self.app.readsb),
                                 "matlab": bool(self.app.matlab), "matlabProfile": bool(self.app.capture_profile),
                                 "terrain": bool(self.app.terrain),
                                 "cppOnly": sorted(CPP_ONLY),
                                 "seededOnly": sorted(SEEDED_FIELDS)})
        match = re.fullmatch(r"/api/runs/([0-9a-f]{16})(?:/([a-z][a-z0-9.-]+))?", path)
        if match:
            run_id, filename = match.groups()
            with self.app.lock:
                state = self.app.runs.get(run_id)
                snapshot = json.loads(json.dumps(state))
            if snapshot is None:
                snapshot = self.app.prepared_run(run_id)
            if snapshot is not None:
                if filename is None:
                    return self.respond(snapshot)
                if filename in snapshot["files"] or (filename == "beam.json" and snapshot.get("beamStatus") == "ready"):
                    return self.send_file(self.app.output / run_id / filename, attachment=True)
        self.respond({"error": "This run or file was not found."}, HTTPStatus.NOT_FOUND)

    def do_POST(self):
        if not self.local() or self.headers.get("X-IQ-Workbench") != "1":
            return self.respond({"error": "Use the local application to submit a run."}, HTTPStatus.FORBIDDEN)
        path = urlsplit(self.path).path
        matlab = re.fullmatch(r"/api/runs/([0-9a-f]{16})/matlab", path)
        if path not in ("/api/runs", "/api/import", "/api/beam") and not matlab:
            return self.respond({"error": "This operation was not found."}, HTTPStatus.NOT_FOUND)
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if path == "/api/beam":
                if self.headers.get_content_type() != "application/octet-stream":
                    raise ValueError("Expected channel IQ samples.")
                self.connection.settimeout(60)
                spec = json.loads(self.headers.get("X-IQ-Options", "{}"))
                return self.respond({"id": self.app.import_beam(spec, self.rfile, size)}, HTTPStatus.ACCEPTED)
            if path == "/api/import":
                if self.headers.get_content_type() != "application/octet-stream":
                    raise ValueError("Expected a SigMF file pair.")
                split = int(self.headers.get("X-SigMF-Meta-Bytes", "0"))
                if not 0 < split <= MAX_META_BYTES or not 0 < size - split <= MAX_IQ_BYTES:
                    raise ValueError("Select a nonempty pair with at most 32 MiB of metadata and 1 GiB of IQ.")
                options = json.loads(self.headers.get("X-IQ-Options", "{}"))
                self.connection.settimeout(60)
                run = self.app.import_recording(self.rfile.read(split), self.rfile, size - split, options)
                return self.respond({"id": run}, HTTPStatus.ACCEPTED)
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
        except (ValueError, OSError, OverflowError, RecursionError, subprocess.TimeoutExpired) as error:
            self.respond({"error": str(error)}, HTTPStatus.BAD_REQUEST)


def dashboard_origin(value):
    # Restrict framing to a single local origin. API requests stay same-origin.
    match = re.fullmatch(r"http://(127[.]0[.]0[.]1|localhost):([1-9][0-9]{0,4})", value)
    if not match or int(match[2]) > 65535:
        raise argparse.ArgumentTypeError("Use a local origin such as http://127.0.0.1:8001")
    return value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--build", type=Path, default=CORE / "build/release")
    parser.add_argument("--output", type=Path, default=CORE / "build/iq-gui")
    parser.add_argument("--readsb", type=Path)
    parser.add_argument("--matlab", type=Path, help="MATLAB executable for the optional MATLAB generator")
    parser.add_argument("--capture-profile", type=Path, help="Local RF profile JSON for MATLAB generation")
    parser.add_argument("--terrain", type=Path, help="Local Esri ASCII elevation grid for either generator")
    parser.add_argument("--dashboard-origin", type=dashboard_origin, action="append",
                        help="Allow this local dashboard to embed the UI (repeatable)")
    args = parser.parse_args()
    if args.terrain and not args.terrain.is_file():
        parser.error("--terrain must point to a local Esri ASCII elevation grid")
    if args.readsb and not args.readsb.is_file():
        parser.error("--readsb must point to the readsb v3.16.21 executable")
    if args.matlab and (not args.matlab.is_file() or not os.access(args.matlab, os.X_OK)):
        parser.error("--matlab must point to a MATLAB executable")
    if args.capture_profile and (not args.matlab or not args.capture_profile.is_file()):
        parser.error("--capture-profile requires --matlab and a local profile file")
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    app = App(args.build.resolve(), output, args.readsb.resolve() if args.readsb else None,
              args.matlab.resolve() if args.matlab else None,
              args.capture_profile.resolve() if args.capture_profile else None,
              args.terrain.resolve() if args.terrain else None, " ".join(args.dashboard_origin or ()) or None)
    with ThreadingHTTPServer(("127.0.0.1", args.port), partial(Handler, app=app)) as server:
        print(f"Open http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
