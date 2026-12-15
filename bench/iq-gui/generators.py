"""Generator-specific commands and the common SigMF recording contract."""

import csv
import json
import math

FORMATS = {"cu8": "cu8", "cs8": "ci8", "cs16": "ci16_le", "cf32": "cf32_le"}
SAMPLE_BYTES = {"cu8": 2, "ci8": 2, "ci16_le": 4, "cf32_le": 8}
CPP_ONLY = frozenset({"ground", "modeac_rate"})
CPP_VIRTUAL = {"latitude", "longitude", "tx_min_power", "tx_max_power", "dc_i", "dc_q", "iq_gain", "iq_phase"}
SEEDED_FIELDS = {"aircraft", "max_range", "ground", "tx_offset_sd", "tx_drift_sd", "tx_min_power", "tx_max_power"}


def cpp_args(settings, fields, terrain=None):
    mode = settings["mode"]
    args = ["--format",settings["format"],"--tx-antenna",settings["antenna"]]
    for key in fields:
        if key not in CPP_VIRTUAL and (mode == "seeded" or key not in SEEDED_FIELDS):
            args.extend(["--"+key.replace("_","-"),str(settings[key])])
    args.extend(["--receiver",f'{settings["latitude"]},{settings["longitude"]}',
                 "--dc",f'{settings["dc_i"]},{settings["dc_q"]}',
                 "--iq-imbalance",f'{settings["iq_gain"]},{settings["iq_phase"]}'])
    if settings.get("terrain"):
        if not terrain:
            raise ValueError("Specify a local elevation grid with --terrain PATH.")
        args.extend(["--terrain", str(terrain)])
    if not settings["noise"]:
        args.append("--no-noise")
    if mode == "seeded":
        args.extend(["--tx-power",f'{settings["tx_min_power"]},{settings["tx_max_power"]}'])
    else:
        args.extend(["--scenario","schedule.csv"])
    if not settings["doppler"]:
        args.append("--no-doppler")
    if settings["ground_doppler"]:
        args.append("--ground-bounce-doppler")
    for row in settings["reflectors"]:
        args.extend(["--reflector",",".join(str(row[name]) for name in ("lat","lon","alt","loss"))])
    return args


def write_schedule(directory, schedule, names):
    with (directory/"schedule.csv").open("w",newline="",encoding="utf-8") as handle:
        writer = csv.DictWriter(handle,fieldnames=[*names,"hex"])
        writer.writeheader()
        writer.writerows(schedule)


def matlab_command(executable, directory):
    return [str(executable), "-sd", str(directory), "-batch",
            "addpath(getenv('ADSB_WORKBENCH_MATLAB')); "
            "runAdsbScenarioSigmf('matlab-scenario.json','scenario',"
            "getenv('ADSB_WORKBENCH_CAPTURE_PROFILE'),getenv('ADSB_WORKBENCH_TERRAIN'));"]


def read_recording(directory, settings, max_bytes):
    """Validate the producer output before handing it to common consumers."""
    with (directory/"scenario.sigmf-meta").open(encoding="utf-8") as handle:
        metadata = json.load(handle)
    info = metadata["global"]
    datatype = info["core:datatype"]
    rate = info["core:sample_rate"]
    source = info["adsb:receiver"]
    raw_size = (directory/"scenario.sigmf-data").stat().st_size
    samples = info["adsb:stats"]["samples"]
    annotations = metadata["annotations"]
    if (datatype != FORMATS[settings["format"]] or not math.isclose(rate, settings["rate"], rel_tol=0, abs_tol=0.000501)
            or info.get("core:num_channels",1) != 1 or not isinstance(annotations,list)):
        raise ValueError("Generator output does not match the requested SigMF format.")
    if (not raw_size or raw_size > max_bytes or raw_size != samples*SAMPLE_BYTES[datatype]):
        raise ValueError("Generator output is incomplete or exceeds the IQ size limit.")
    for frame in annotations:
        start, count = frame["core:sample_start"],frame["core:sample_count"]
        if not 0 <= start < start+count <= samples:
            raise ValueError("Generator produced an annotation outside the recording.")
    if "origin_lla" in source:
        receiver_position = source["origin_lla"][:2]
    else:
        receiver_position = [source["lat"],source["lon"]]
    return metadata, receiver_position, raw_size
