"""Analyze DF17 burst SNR and phase for one continuous IQ channel or a synchronized pair."""
import argparse
from collections import defaultdict, deque
import json
import math
import os
from pathlib import Path
import tempfile

import numpy as np

from measure_pass import burst_snr, carrier_fits, matched_fit
from track_pass import CLOCK, coherent, frames, indexed, near, noise_power, phase_measurement
from track_pass import run, sha, tracks_from_union, union
from coherent_iq import FORMATS

SIGMF = {"ci8": "cs8", "cu8": "cu8", "ci16_le": "cs16", "cf32_le": "cf32"}


class Channel:
    def __init__(self, path, fmt=None, rate=None):
        self.files = [path]
        self.frequency = None
        if path.suffix in (".sigmf-data", ".sigmf-meta"):
            meta = json.loads(path.with_suffix(".sigmf-meta").read_text())
            info, captures = meta["global"], meta.get("captures", [])
            if (info.get("core:num_channels", 1) != 1 or len(captures) > 1 or
                    info.get("core:offset", 0) or info.get("core:trailing_bytes", 0) or
                    any(c.get("core:sample_start", 0) or c.get("core:header_bytes", 0) for c in captures) or
                    "core:dataset" in info):
                raise ValueError("expected a contiguous single-channel SigMF file beginning at sample zero")
            if fmt or rate is not None:
                raise ValueError("use the sample format and rate from SigMF metadata")
            fmt, rate = SIGMF.get(info["core:datatype"]), info["core:sample_rate"]
            if captures:
                self.frequency = captures[0].get("core:frequency")
            self.files = [path.with_suffix(".sigmf-meta"), path.with_suffix(".sigmf-data")]
            path = self.files[1]
        if fmt not in FORMATS or not isinstance(rate, (float, int)) or not 1.9e6 <= rate <= 100e6:
            raise ValueError("expected a supported complex sample format and rate in [1.9, 100] MS/s")
        dtype, self.scale = FORMATS[fmt]
        size = path.stat().st_size
        if not size or size % (2*np.dtype(dtype).itemsize):
            raise ValueError("input must contain complete complex samples")
        self.raw = np.memmap(path, dtype=dtype, mode="r").reshape(-1, 2)
        self.path, self.format, self.rate = path, fmt, rate

    def samples(self, start, stop, step=1):
        if start < 0 or stop > len(self.raw) or stop <= start:
            return None
        x = self.raw[start:stop:step].astype(np.float32)
        if self.format == "cu8":
            x -= 127.5
        x = x.view(np.complex64).ravel() / self.scale
        return x if np.isfinite(x).all() else None


def alignment(streams, rate, supplied):
    # Unique payloads on both channels avoid pairing repeated squitters across time.
    a, b = map(indexed, streams)
    anchors = sorted((ticks[0], b[p][0]-ticks[0]) for p,ticks in a.items()
                     if len(ticks) == 1 and len(b.get(p, ())) == 1)
    if len(anchors) < 12 and supplied is None:
        raise ValueError("too few unique shared DF17 anchors; supply a known RX2 delay or analyze channels individually")
    if not anchors:
        return supplied, 0, "supplied"
    deltas = np.array([d for _,d in anchors]) * rate / CLOCK
    offset = round(float(np.median(deltas))) if supplied is None else supplied
    # Check each time quartile; a single shift is inappropriate for drifting clocks.
    tolerance = max(1., rate / CLOCK)
    if any(np.percentile(abs(chunk-offset), 95) > tolerance for chunk in np.array_split(deltas, min(4, len(deltas)))):
        raise ValueError("shared DF17 timing is inconsistent with a constant integer delay; split or resynchronize the pair")
    return offset, len(anchors), "shared DF17" if supplied is None else "supplied and checked"


def reference_power(samples):
    if samples is None or len(samples) < 128:
        return None
    try:
        return noise_power(samples)
    except ValueError:
        return None


def observe(channels, streams, delay, tracks, names):
    rate = channels[0].rate
    burst = round(rate * 120e-6)
    gap = round(rate * 8e-6)
    guard = 4 * round(rate / 30000)
    offsets = [0, delay][:len(channels)]
    indices = [indexed(s) for s in streams]
    pilots = defaultdict(deque)
    report = {}
    epoch = None
    for event in union(*streams):
        tick, payload, _ = event
        key = payload[2:8]
        sample = round(tick * rate / CLOCK)
        # Cache a representative sample of the preceding second every 10 ms.
        bucket_size = round(rate * .01)
        boundary = sample // bucket_size * bucket_size
        if boundary != epoch:
            epoch = boundary
            begin = max(0, -min(offsets), boundary-round(rate))
            step = max(1, math.ceil((boundary-begin)/4096))
            refs = [ch.samples(begin+d, boundary+d, step) for ch,d in zip(channels, offsets)]
            floors = [reference_power(x) for x in refs]
        samples = [ch.samples(sample+d-gap-guard, sample+d+burst) for ch,d in zip(channels, offsets)]
        snr = [burst_snr(x, floor, guard, burst) if x is not None and floor is not None else None
               for x,floor in zip(samples, floors)]
        decoded = [i+1 for i,index in enumerate(indices) if near(index,event)]
        angle, steer, beam_db = None, None, None
        if len(channels) == 2 and all(x is not None for x in [*samples,*floors]):
            history = pilots[key]
            while history and history[0][0] < tick - 12*CLOCK:
                history.popleft()
            prior = [z for t,z in history if t < tick - CLOCK//1000]
            if len(prior) >= 3:
                z = np.mean(prior)
                if abs(z) >= .6:
                    phase = float(np.angle(z))
                    steer = round(-math.degrees(phase), 2)
                    floor = reference_power(coherent(*refs, *floors, phase))
                    if floor is not None:
                        beam_db = burst_snr(coherent(*samples, *floors, phase), floor, guard, burst)
            phase_info = phase_measurement(*(x[-burst:] for x in samples), *floors)
            if phase_info is not None:
                angle = round(math.degrees(phase_info[0]), 2)
                if len(decoded) == 2 and all(v is not None and v >= 10 for v in snr):
                    history.append((tick,np.exp(1j * phase_info[0])))
        if key not in report:
            report[key] = dict(callsign=names.get(key,""), fixes=tracks.get(key,[]), events=[])
        report[key]["events"].append(dict(tick=tick, payload=payload, decodedChannels=decoded,
                                          channelSnrDb=snr, beamSnrDb=beam_db,
                                          rx2MinusRx1Deg=angle, rx2AppliedDeg=steer))
    return report


def analyze(channels, tools, work, supplied=None, measure_carrier=False):
    rate = channels[0].rate
    if any(ch.rate != rate for ch in channels):
        raise ValueError("paired channels require the same sample rate")
    frequencies = {ch.frequency for ch in channels if ch.frequency is not None}
    if len(frequencies) > 1:
        raise ValueError("paired channels declare different center frequencies")
    inputs = [sha(ch.path) for ch in channels]
    if len(inputs) == 2 and inputs[0] == inputs[1]:
        raise ValueError("paired analysis requires two distinct IQ streams")
    demod = tools / "adsb-demod"
    streams = []
    for i,ch in enumerate(channels):
        out = work / f"rx{i+1}.beast"
        run(demod, ch.path, "--format", ch.format, "--rate", str(rate), "--weak-bits", "0", "--beast", out)
        streams.append(frames(out))
    timing = None
    delay = 0
    if len(channels) == 2:
        delay, count, source = alignment(streams, rate, supplied)
        shift = round(delay * CLOCK / rate)
        first = max(0, -delay)
        stop = min(len(channels[0].raw), len(channels[1].raw)-delay)
        if first >= stop:
            raise ValueError("no common sample interval at supplied delay")
        streams[1] = [(t-shift,p,s) for t,p,s in streams[1] if t >= shift]
        streams = [[event for event in stream if first <= event[0]*rate/CLOCK < stop]
                   for stream in streams]
        timing = dict(rx2DelaySamples=delay, anchors=count, source=source, commonSamples=[first, stop])
    ab = union(*streams)
    tracks, names = tracks_from_union(tools, work, ab, math.inf) if ab else ({},{})
    observations = observe(channels, streams, delay, tracks, names)
    if measure_carrier:
        for i, ch in enumerate(channels):
            fits = carrier_fits(tools / "adsb-carrier", ch.path, work / f"rx{i+1}-carrier.csv", ch.format, rate)
            shift = round(i * delay * CLOCK / rate)
            for track in observations.values():
                for event in track["events"]:
                    fit = matched_fit(fits, event["payload"], event["tick"] + shift) if i+1 in event["decodedChannels"] else None
                    event.setdefault("carriers", []).append(fit)
    return dict(schema="adsb-recording-rf-v1", rate=rate, clockHz=CLOCK,
                centerHz=[ch.frequency for ch in channels], inputs=inputs, formats=[ch.format for ch in channels],
                samples=[len(ch.raw) for ch in channels], decoderSha256=sha(demod), timing=timing,
                tracks=observations)


def save_report(path, result, sources):
    if path.resolve() in {source.resolve() for source in sources}:
        raise ValueError("output must be separate from the input files")
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as f:
        pending = Path(f.name)
        try:
            json.dump(result, f, allow_nan=False, separators=(",",":"))
            f.write("\n")
            f.close()
            os.replace(pending, path)
        finally:
            pending.unlink(missing_ok=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("rx1", type=Path)
    p.add_argument("--rx2", type=Path)
    p.add_argument("--tools", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--format", choices=FORMATS, help="raw inputs only")
    p.add_argument("--rate", type=float, help="raw input sample rate in Hz")
    p.add_argument("--carrier", action="store_true", help="measure per-channel carrier offsets and fit errors")
    p.add_argument("--center-hz", type=float, help="tuned center for raw IQ in Hz")
    p.add_argument("--rx2-delay-samples", type=int, help="known RX2 sample index minus RX1 index")
    args = p.parse_args()
    if args.rx2 is None and args.rx2_delay_samples is not None:
        p.error("an RX2 delay requires --rx2")
    try:
        channels = [Channel(q,args.format,args.rate) for q in (args.rx1,args.rx2) if q is not None]
        if args.center_hz is not None:
            if not args.format or not math.isfinite(args.center_hz) or args.center_hz <= 0:
                raise ValueError("supply a positive tuning frequency with raw IQ only")
            for channel in channels:
                channel.frequency = args.center_hz
        with tempfile.TemporaryDirectory() as temp:
            result = analyze(channels,args.tools.resolve(),Path(temp),args.rx2_delay_samples,args.carrier)
        save_report(args.output, result, [f for ch in channels for f in ch.files])
    except ValueError as error:
        p.error(str(error))
