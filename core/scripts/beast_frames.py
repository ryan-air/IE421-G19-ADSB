"""Decode timestamped messages from a Beast byte stream."""


def encode_beast(kind, tick, signal, payload):
    """Encode one Beast frame, including escapes inside the body."""
    body = tick.to_bytes(6, "big") + bytes((signal,)) + payload
    return bytes((0x1A, kind)) + body.replace(b"\x1a", b"\x1a\x1a")


def parse_beast(data):
    """Return (timestamp, HEX) for Mode S and Mode A/C frames."""
    return [(timestamp, payload) for timestamp, payload, _ in beast_frames(data)]


def beast_frames(data):
    """Return (12 MHz timestamp, HEX, signal byte) for Beast types 1–3."""
    lengths = {0x31: 2, 0x32: 7, 0x33: 14}
    out, i, n = [], 0, len(data)
    frame = None  # [type, unescaped body]

    def finish(f):
        if f and f[0] in lengths and len(f[1]) == 7 + lengths[f[0]]:
            body = f[1]
            out.append((int.from_bytes(body[:6], "big"), body[7:].hex().upper(), body[6]))

    # Split on unescaped markers, including frames with unsupported types.
    # This keeps escapes inside ignored status frames from confusing the parser.
    while i < n:
        c = data[i]
        if c == 0x1A:
            if i + 1 < n and data[i + 1] == 0x1A:
                if frame is not None:
                    frame[1].append(0x1A)
                i += 2
                continue
            finish(frame)
            frame = [data[i + 1], bytearray()] if i + 1 < n else None
            i += 2
            continue
        if frame is not None:
            frame[1].append(c)
        i += 1
    finish(frame)
    return out
