"""Identify local map replay inputs and stream a selected capture to the native tools."""

from datetime import datetime, timezone
from contextlib import contextmanager, ExitStack
import hashlib
from http.client import HTTPConnection
import json
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import sys
import tarfile
from tempfile import TemporaryFile
import zipfile
from urllib.parse import urlsplit

from recordings import MAX_META_BYTES, receiver_position, validate_pair

MAX_BYTES = 32 * 1024**3
MAX_ENTRIES = 4096
WIDTHS = {"cu8": 2, "cs8": 2, "cs16": 4, "sc16q11": 4, "cf32": 8}
BOX_RX = re.compile(r"\d{8}T\d{6}\.\d+(?:_\d{8}T\d{6}\.\d+)*_rx([12]|_rtlsdr1)\.dat", re.I)


def named_capture_day(name):
    """Calendar day for the dated receiver filenames used in the team's archives."""
    name = PurePosixPath(name).name
    if BOX_RX.fullmatch(name):
        days = set(re.findall(r"(\d{8})T", name))
    else:
        archived = re.fullmatch(r"(\d{8})(?:_rx[12]-clean\.beast|\d{6}_beast_binary\.dat)", name, re.I)
        days = {archived[1]} if archived else set()
    if len(days) == 1:
        try:
            return datetime.strptime(days.pop(), "%Y%m%d").date()
        except ValueError:
            pass
    return None


def beast_prefix(data):
    """Check two frame boundaries, including Beast's doubled escape bytes."""
    offset = 0
    for _ in range(2):
        if data[offset:offset + 1] != b"\x1a" or data[offset + 1:offset + 2] not in (b"1", b"2", b"3"):
            return False
        width = {49: 9, 50: 14, 51: 21}[data[offset + 1]]
        offset += 2
        for _ in range(width):
            if offset >= len(data):
                return False
            if data[offset] == 26:
                if data[offset + 1:offset + 2] != b"\x1a":
                    return False
                offset += 1
            offset += 1
    return True


def classify(name, prefix):
    extension = PurePosixPath(name.lower()).suffix
    if prefix.startswith(b"ADSBREC1"):
        return {"kind": "recording"}
    if extension == ".sigmf-data":
        return {"kind": "sigmf"}
    if beast_prefix(prefix) or extension == ".beast" or name.lower().endswith("_beast_binary.dat"):
        return {"kind": "beast"}
    receiver = BOX_RX.fullmatch(PurePosixPath(name).name)
    if receiver:
        fmt = "cu8" if receiver[1].lower() == "_rtlsdr1" else "sc16q11"
        return {"kind": "iq", "format": fmt, "rate": 2400000}
    if extension[1:] in WIDTHS or extension in (".dat", ".iq", ".raw", ".bin"):
        return {"kind": "iq", "format": extension[1:] if extension[1:] in WIDTHS else None}
    return None


def tar_entries(archive):
    for count, item in enumerate(archive):
        if count >= MAX_ENTRIES or item.offset_data + item.size > 64 * 1024**3:
            raise ValueError("The tar archive exceeds the replay inspection limit.")
        if item.isfile() and not item.issparse():
            yield item


@contextmanager
def member(path, plan, key="name"):
    name = plan[key]
    if plan["container"] == "zip":
        with zipfile.ZipFile(path) as archive, archive.open(name) as stream:
            yield stream
    elif plan["container"] == "tar":
        with tarfile.open(path, "r:*") as archive:
            for item in tar_entries(archive):
                if item.name == name:
                    with archive.extractfile(item) as stream:
                        yield stream
                    return
            raise ValueError("The selected capture is missing from the archive.")
    else:
        with path.open("rb") as stream:
            if key == "name":
                stream.seek(plan.get("offset", 0))
            yield stream


def inspect(path, name, offset):
    size = path.stat().st_size
    if not 0 < size <= MAX_BYTES or not 0 <= offset <= min(MAX_META_BYTES, size - 1):
        raise ValueError("Choose up to 32 GiB of capture data and up to 32 MiB of SigMF metadata.")
    entries = {}
    choices = []

    def visit(entry, length, stream):
        if entry in entries:
            raise ValueError("The archive contains duplicate member names.")
        entries[entry] = length
        if 0 < length <= MAX_BYTES and not entry.lower().endswith(".sigmf-meta"):
            plan = classify(entry, stream.read(128))
            if plan:
                choices.append(dict(plan, name=entry, size=length, container=container))

    with path.open("rb") as stream:
        stream.seek(offset)
        prefix = stream.read(512)
        stream.seek(offset)
        if not offset and zipfile.is_zipfile(path):
            container = "zip"
            with zipfile.ZipFile(path) as archive:
                if len(archive.infolist()) > MAX_ENTRIES:
                    raise ValueError("The ZIP contains too many files.")
                for item in archive.infolist():
                    mode = stat.S_IFMT(item.external_attr >> 16)
                    if item.is_dir() or mode not in (0, stat.S_IFREG) or item.filename.startswith("__MACOSX/"):
                        continue
                    with archive.open(item) as data:
                        visit(item.filename, item.file_size, data)
        elif not offset and (prefix.startswith((b"\x1f\x8b", b"BZh")) or prefix[257:262] == b"ustar"
                             or name.lower().endswith((".tar", ".sigmf"))):
            container = "tar"
            with tarfile.open(path, "r:*") as archive:
                for item in tar_entries(archive):
                    if PurePosixPath(item.name).name.startswith("._"):
                        continue
                    with archive.extractfile(item) as data:
                        visit(item.name, item.size, data)
        else:
            container = "file"
            visit(name, size - offset, stream)

    usable = []
    missing_meta = False
    for plan in choices:
        if plan["kind"] == "sigmf":
            meta = plan["name"][:-4] + "meta"
            length = offset if container == "file" else entries.get(meta, 0)
            if not 0 < length <= MAX_META_BYTES:
                missing_meta = True
                continue
            plan.update(meta=meta, metaSize=length, offset=offset)
        elif offset:
            raise ValueError("Choose a matching SigMF data and metadata pair.")
        usable.append(plan)
    if not usable:
        if missing_meta or name.lower().endswith((".sigmf-meta", ".sigmf-data")):
            raise ValueError("Choose the matching .sigmf-meta and .sigmf-data files together.")
        raise ValueError("No supported recording found. Choose ADSBREC, Beast, receiver IQ, a SigMF pair, or a capture archive.")
    return usable


def copy_capture(stream, output, size, checksum=None):
    digest = hashlib.sha512() if checksum else None
    while size:
        chunk = stream.read(min(size, 1024**2))
        if not chunk:
            raise ValueError("The capture ended early.")
        output.write(chunk)
        size -= len(chunk)
        if digest:
            digest.update(chunk)
    if digest and digest.hexdigest() != checksum.lower():
        raise ValueError("SigMF checksum mismatch. Check the selected pair.")


def import_for_dashboard(path, plan, options, origin, companion=None):
    """Stream the selected local archive members to one workbench job."""
    target = urlsplit(origin)
    if target.scheme != "http" or target.hostname not in ("127.0.0.1", "localhost") or not target.port:
        raise ValueError("A local workbench is required.")
    plans = [plan, companion] if companion else [plan]
    spec = {"channels": []}
    if plan["kind"] == "iq":
        spec.update(format=plan.get("format") or options.get("format"), rate=plan.get("rate") or options.get("rate"))
        if BOX_RX.fullmatch(PurePosixPath(plan["name"]).name):
            spec["center"] = 1090000000
    length = 0
    for item in plans:
        if item["kind"] not in ("iq", "sigmf") or not 0 < item["size"] <= 1024**3:
            raise ValueError("RF analysis requires up to 1 GiB of IQ per channel.")
        meta = item.get("metaSize", 0)
        length += meta + item["size"]
        spec["channels"].append(dict(name=PurePosixPath(item["name"]).name, meta=meta, data=item["size"]))
    conn = HTTPConnection(target.hostname, target.port, timeout=300)
    try:
        conn.putrequest("POST", "/api/beam")
        for k, v in {"Content-Type":"application/octet-stream", "X-IQ-Workbench":"1",
                     "X-IQ-Options":json.dumps(spec), "Content-Length":str(length)}.items():
            conn.putheader(k, v)
        conn.endheaders()
        for item in plans:
            for key, size in (("meta", item.get("metaSize", 0)), ("name", item["size"])):
                if size:
                    with member(path, item, key) as src:
                        while size:
                            chunk = src.read(min(size, 1024**2))
                            if not chunk:
                                raise ValueError("The selected channel ended early.")
                            conn.send(chunk)
                            size -= len(chunk)
        response = conn.getresponse()
        result = json.load(response)
        if response.status != 202:
            raise ValueError(result.get("error", "Workbench import failed."))
        return result
    finally:
        conn.close()


def convert(path, plan, options, tools, output):
    if plan["kind"] == "recording":
        if plan["container"] == "file":
            output.hardlink_to(path)
            return
        with member(path, plan) as stream, output.open("xb") as dest:
            copy_capture(stream, dest, plan["size"])
        return
    capture_day = named_capture_day(plan["name"])
    receiver = checksum = None
    demod = None
    if plan["kind"] == "sigmf":
        with member(path, plan, "meta") as stream:
            metadata, _ = validate_pair(stream.read(plan["metaSize"]), plan["size"], MAX_BYTES)
        captures = metadata.get("captures", [])
        if captures and captures[0].get("core:sample_start", 0) == 0:
            try:
                start = datetime.fromisoformat(captures[0]["core:datetime"].replace("Z", "+00:00"))
                if start.tzinfo:
                    capture_day = start.astimezone(timezone.utc).date()
            except (KeyError, ValueError, AttributeError):
                pass
        info = metadata["global"]
        fmt, rate = info["core:datatype"], info["core:sample_rate"]
        receiver, checksum = receiver_position(info), info.get("core:sha512")
    elif plan["kind"] == "iq":
        fmt = plan.get("format") or options.get("format")
        rate = plan.get("rate") or options.get("rate")
        if fmt not in WIDTHS or type(rate) not in (float, int) or not 2e6 <= rate <= 12e6:
            raise ValueError("Choose the IQ sample format and enter its sample rate (2–12 MS/s).")
        if plan["size"] % WIDTHS[fmt]:
            raise ValueError("The file ends partway through an IQ sample. Check the format or capture.")
    if plan["kind"] in ("sigmf", "iq"):
        demod = [tools / "adsb-demod", "-", "--format", fmt, "--rate", str(rate), "--beast", "-", "--quiet"]
    importer = [tools / "adsb-beast-import", "-", "-o", output]
    if receiver:
        importer += ["--receiver", ",".join(map(str, receiver))]
    with member(path, plan) as stream, ExitStack() as stack:
        log = stack.enter_context(TemporaryFile())
        processes = []
        def launch(command, stdin, stdout):
            process = subprocess.Popen(command, stdin=stdin, stdout=stdout, stderr=log)
            processes.append(process)
            return process
        try:
            decoder = launch(demod, subprocess.PIPE, subprocess.PIPE) if demod else None
            writer = launch(importer, decoder.stdout if decoder else subprocess.PIPE, subprocess.DEVNULL)
            if decoder:
                decoder.stdout.close()
            try:
                with (decoder or writer).stdin as pipe:
                    copy_capture(stream, pipe, plan["size"], checksum)
            except BrokenPipeError:
                pass  # Report the tool's diagnostic below.
            results = [proc.wait() for proc in processes]
            if any(results):
                log.seek(max(0, log.seek(0, 2) - 1000))
                raise ValueError(log.read().decode(errors="replace").strip() or "Capture conversion failed.")
        finally:
            for proc in reversed(processes):
                if proc.poll() is None:
                    proc.kill()
                proc.wait()

    return capture_day.isoformat() if capture_day else None


if __name__ == "__main__":
    try:
        action, input_file = sys.argv[1:3]
        request = json.load(sys.stdin)
        if action == "inspect":
            print(json.dumps(inspect(Path(input_file), request["name"], request.get("offset", 0))))
        elif action == "import":
            print(json.dumps(import_for_dashboard(Path(input_file), request["plan"], request["options"],
                                                  request["origin"], request.get("companion"))))
        elif action == "convert":
            print(convert(Path(input_file), request["plan"], request["options"], Path(sys.argv[3]), Path(sys.argv[4])) or "")
    except (OSError, ValueError, KeyError, RuntimeError, EOFError, tarfile.TarError, zipfile.BadZipFile) as error:
        sys.exit(str(error))
