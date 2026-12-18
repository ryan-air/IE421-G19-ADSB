"""Validate local SigMF pairs before sending samples to the offline tools."""

import hashlib
import json
import math
import re

from generators import FORMATS, SAMPLE_BYTES

MAX_META_BYTES = 32 * 1024**2


def numeric(value):
    return type(value) in (int, float) and math.isfinite(value)


def receiver_position(info):
    source = info.get("adsb:receiver", {})
    if not isinstance(source, dict):
        raise ValueError("Invalid receiver metadata.")
    for key in ("height_m", "ppm", "lo_offset_hz", "lo_drift_ppm_per_s", "lo_drift_hz_per_s",
                "sample_clock_drift_ppm_per_s"):
        if key in source and not numeric(source[key]):
            raise ValueError(f"Invalid receiver field {key}.")
    if "origin_lla" in source:
        origin = source["origin_lla"]
        if not isinstance(origin, list) or len(origin) != 3 or not all(map(numeric, origin)):
            raise ValueError("Invalid receiver origin.")
        lat, lon = origin[:2]
    elif "lat" in source or "lon" in source:
        lat, lon = source.get("lat"), source.get("lon")
    else:
        return None
    if not numeric(lat) or not numeric(lon) or abs(lat) > 90 or abs(lon) > 180:
        raise ValueError("Invalid receiver coordinates.")
    return [lat, lon]


def valid_payload(label, payload):
    if not isinstance(payload, str) or not re.fullmatch("[0-9A-F]+", payload):
        return False
    if label in ("MODEA", "MODEC"):
        return len(payload) == 4
    df = int(payload[:2], 16) >> 3
    return label == f"DF{df}" and len(payload) == (28 if df >= 16 else 14)


def validate_pair(raw, size, limit):
    if not 0 < len(raw) <= MAX_META_BYTES or not 0 < size <= limit:
        raise ValueError("Select a nonempty pair with at most 32 MiB of metadata and 1 GiB of IQ.")
    try:
        meta = json.loads(raw.decode("utf-8"))
        # Reject NaN and infinities before serializing any results back to the browser.
        json.dumps(meta, allow_nan=False)
    except (ValueError, RecursionError) as error:
        raise ValueError("The metadata must be valid UTF-8 SigMF JSON with finite numbers.") from error
    if not isinstance(meta, dict) or not isinstance(meta.get("global"), dict):
        raise ValueError("The SigMF global section is missing.")
    info = meta["global"]
    checksum = info.get("core:sha512")
    if checksum is not None and (not isinstance(checksum, str) or not re.fullmatch("[0-9a-fA-F]{128}", checksum)):
        raise ValueError("Invalid SigMF SHA-512 checksum.")
    datatype = info.get("core:datatype")
    if datatype not in FORMATS.values():
        raise ValueError("Supported complex IQ formats are cu8, ci8, ci16_le and cf32_le.")
    rate = info.get("core:sample_rate")
    if not numeric(rate) or not 2e6 <= rate <= 12e6:
        raise ValueError("Choose IQ sampled at 2 to 12 MS/s.")
    if info.get("core:num_channels", 1) != 1:
        raise ValueError("Import one receiver at a time.")
    captures = meta.get("captures", [])
    if (not isinstance(captures, list) or len(captures) > 1 or
            any(not isinstance(c, dict) or c.get("core:sample_start", 0) != 0 or
                c.get("core:header_bytes", 0) for c in captures) or
            info.get("core:offset", 0) or info.get("core:trailing_bytes", 0)):
        raise ValueError("Use one continuous recording starting at sample zero without headers or trailers.")
    samples, remainder = divmod(size, SAMPLE_BYTES[datatype])
    stats = info.get("adsb:stats", {})
    if remainder or not isinstance(stats, dict) or stats.get("samples", samples) != samples:
        raise ValueError("IQ size does not match the metadata. Check the file pair and sample format.")
    receiver_position(info)
    frames = meta.get("annotations", [])
    if not isinstance(frames, list) or any(not isinstance(row, dict) for row in frames):
        raise ValueError("SigMF annotations must be a list of objects.")
    truth = any("adsb:hex" in row for row in frames)
    if stats.get("rendered", len(frames)) != len(frames):
        raise ValueError("Rendered message count does not match the annotation count.")
    for row in frames:
        start = row.get("core:sample_start")
        count = row.get("core:sample_count", 1)
        if not (numeric(start) and numeric(count) and int(start) == start and int(count) == count
                and 0 <= start < start + count <= samples):
            raise ValueError("An annotation falls outside the IQ recording.")
        if truth:
            payload = row.get("adsb:hex")
            pos = row.get("adsb:sample_pos")
            if not (valid_payload(row.get("core:label"), payload) and numeric(pos) and 0 <= pos < samples
                    and numeric(row.get("adsb:arrival_s", 0))
                    and numeric(row.get("adsb:snr_db")) and type(row.get("adsb:collided")) is bool):
                raise ValueError("Incomplete ADS-B truth. Use the original metadata from the generator.")
    return meta, truth


def save_pair(directory, raw, stream, size, checksum=None):
    # Never use a filename or dataset path from the browser or the metadata.
    (directory / "scenario.sigmf-meta").write_bytes(raw)
    save_samples(directory / "scenario.sigmf-data", stream, size, checksum)


def save_samples(path, stream, size, checksum=None):
    digest = hashlib.sha512() if checksum else None
    with path.open("wb") as output:
        while size:
            chunk = stream.read(min(size, 1024**2))
            if not chunk:
                raise ValueError("IQ upload ended early. Select both files and try again.")
            output.write(chunk)
            size -= len(chunk)
            if digest:
                digest.update(chunk)
    if digest and digest.hexdigest() != checksum.lower():
        raise ValueError("IQ checksum mismatch. Check that the files belong together.")
