#!/usr/bin/env python3
"""Plan and track paired Box IQ downloads made through the local browser."""

import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import json
from pathlib import Path
import re
import shutil
import sys
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[2]
LIMIT = 10_000_000_000
STAMP = r"\d{8}T\d{6}(?:\.\d{1,9})?"
IQ_NAME = re.compile(rf"({STAMP}_{STAMP}_{STAMP})_(rx[12])\.dat")


@contextmanager
def locked_state(directory):
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "ledger.json"
    with (directory / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        state = (json.loads(path.read_text()) if path.exists()
                 else {"done": {}, "batch": None})
        original = json.dumps(state, sort_keys=True)
        yield state
        updated = json.dumps(state, sort_keys=True, indent=2)
        if json.dumps(state, sort_keys=True) != original:
            temporary = path.with_suffix(".tmp")
            temporary.write_text(updated + "\n")
            temporary.replace(path)


def load_capture_pairs(path):
    groups = {}
    seen = set()
    for item in json.loads(path.read_text()):
        match = IQ_NAME.fullmatch(item["name"])
        if not match:
            continue
        stem, receiver = match.groups()
        folder = item["folder_id"]
        file_id = item["id"]
        size = item["size"]
        sha1 = item["sha1"]
        if (not folder.isdecimal() or not file_id.isdecimal()
                or type(size) is not int or size <= 0 or size % 4
                or not re.fullmatch(r"[a-f0-9]{40}", sha1)):
            raise ValueError(f"Invalid Box metadata for {item['name']}")
        group = groups.setdefault((stem, folder), {})
        if receiver in group or file_id in seen:
            raise ValueError(f"Repeated Box entry for {item['name']}")
        seen.add(file_id)
        group[receiver] = {"id": file_id, "folder_id": folder,
                           "name": item["name"], "size": size, "sha1": sha1}
    pairs = [(group["rx1"], group["rx2"]) for _, group in sorted(groups.items())
             if group.keys() == {"rx1", "rx2"} and group["rx1"]["size"] == group["rx2"]["size"]]
    return pairs, len(groups) - len(pairs)


def key(item):
    return f"{item['id']}:{item['sha1']}"


def seed_zip(state, pairs, archive):
    if pending_items(state):
        raise ValueError("Finish the reserved batch before seeding an archive")
    archive = archive.resolve(strict=True)
    with ZipFile(archive) as capture:
        members = {(info.filename, info.file_size) for info in capture.infolist()}
    added = 0
    for pair in pairs:
        for item in pair:
            if (item["name"], item["size"]) in members and key(item) not in state["done"]:
                state["done"][key(item)] = {**item, "archive": str(archive)}
                added += 1
    return {"previously_downloaded_streams_added": added}


def retained_bytes(state):
    paths = {Path(record["path"]) for record in state["done"].values() if "path" in record}
    return sum(path.stat().st_size for path in paths if path.is_file())


def pending_items(state):
    batch = state["batch"]
    return [item for item in batch["items"] if key(item) not in state["done"]] if batch else []


def remaining_capacity(state, directory, limit):
    return max(0, min(limit - retained_bytes(state), shutil.disk_usage(directory).free))


def batch_limit(state):
    return (state["batch"] or {}).get("limit_bytes", LIMIT)


def record(state, item, path):
    path = path.resolve(strict=True)
    if not path.is_file() or path.stat().st_size != item["size"]:
        raise ValueError(f"Size mismatch for {item['name']}")
    with path.open("rb") as source:
        if hashlib.file_digest(source, "sha1").hexdigest() != item["sha1"]:
            raise ValueError(f"SHA-1 mismatch for {item['name']}")
    state["done"][key(item)] = {**item, "path": str(path)}
    if state.get("in_flight") == item["id"]:
        del state["in_flight"]


def recover_browser_file(state, item, directory):
    path = directory / item["name"]
    if path.exists():
        record(state, item, path)
        return True
    if path.with_name(path.name + ".crdownload").exists():
        raise ValueError(f"Chrome is still downloading {item['name']}")
    return False


def plan(state, pairs, directory, incomplete, limit=LIMIT):
    if limit <= 0:
        raise ValueError("The storage limit must be positive")
    directory = directory.resolve(strict=True)
    if not directory.is_dir():
        raise ValueError("The browser's download destination must be a directory")
    if pending_items(state):
        raise ValueError("A batch is already in progress. Use next to continue it.")

    waiting = []
    for pair in pairs:
        for item in pair:
            if key(item) not in state["done"]:
                recover_browser_file(state, item, directory)
        missing = [item for item in pair if key(item) not in state["done"]]
        if missing:
            from_archive = any("archive" in state["done"].get(key(item), {}) for item in pair)
            waiting.append((from_archive, len(missing) == 2, missing))

    available = remaining_capacity(state, directory, limit)
    selected = []
    for _, _, missing in sorted(waiting, key=lambda group: group[:2]):
        size = sum(item["size"] for item in missing)
        if size <= available:
            selected.extend(missing)
            available -= size

    if selected:
        state["batch"] = {"directory": str(directory), "items": selected, "limit_bytes": limit}
    return {"pairs_available": len(pairs), "unmatched_windows": incomplete,
            "windows_queued": len({(item["folder_id"], item["name"].rsplit("_", 1)[0])
                                   for item in selected}),
            "windows_waiting": len(waiting), "bytes_queued": sum(item["size"] for item in selected),
            "items": selected}


def next_item(state):
    pending = pending_items(state)
    if pending:
        directory = Path(state["batch"]["directory"])
        for item in pending:
            if recover_browser_file(state, item, directory):
                continue
            if state.get("in_flight"):
                return {"blocked": "A Chrome download is already reserved for this file",
                        "item": item, "directory": str(directory)}
            needed = sum(entry["size"] for entry in pending_items(state))
            if needed > remaining_capacity(state, directory, batch_limit(state)):
                return {"blocked": "The remaining batch exceeds the storage budget or free disk space",
                        "bytes_needed": needed}
            state["in_flight"] = item["id"]
            return {"item": item, "directory": str(directory),
                    "box_url": f"https://uofi.app.box.com/file/{item['id']}"}
    return {"item": None}


def status(state):
    return {"prior_streams": sum("archive" in item for item in state["done"].values()),
            "verified_downloads": sum("path" in item for item in state["done"].values()),
            "retained_bytes": retained_bytes(state), "limit_bytes": batch_limit(state),
            "pending_streams": len(pending_items(state)),
            "in_flight_id": state.get("in_flight"),
            "batch": state["batch"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", type=Path, default=ROOT / "data/box-rx-pull")
    commands = parser.add_subparsers(dest="command", required=True)
    plan_command = commands.add_parser("plan", help="Reserve one batch from a Box catalog")
    plan_command.add_argument("catalog", type=Path)
    plan_command.add_argument("directory", type=Path, help="Chrome's actual download directory")
    plan_command.add_argument("--limit-bytes", type=int, default=LIMIT,
                              help="Storage budget for this batch including retained files")
    seed_command = commands.add_parser("seed-zip", help="Record streams from a prior local ZIP")
    seed_command.add_argument("catalog", type=Path)
    seed_command.add_argument("archive", type=Path)
    commands.add_parser("next", help="Claim the next eligible file in the current batch")
    record_command = commands.add_parser("record", help="Verify and record the next browser download")
    record_command.add_argument("id")
    record_command.add_argument("path", type=Path)
    release_command = commands.add_parser("release", help="Clear a claim after a download failed to start")
    release_command.add_argument("id")
    commands.add_parser("status", help="Report ledger and disk usage")
    args = parser.parse_args()

    try:
        with locked_state(args.state_dir) as state:
            if args.command == "plan":
                pairs, incomplete = load_capture_pairs(args.catalog)
                result = plan(state, pairs, args.directory, incomplete, args.limit_bytes)
            elif args.command == "seed-zip":
                pairs, _ = load_capture_pairs(args.catalog)
                result = seed_zip(state, pairs, args.archive)
            elif args.command == "next":
                result = next_item(state)
            elif args.command == "record":
                pending = pending_items(state)
                if not pending or state.get("in_flight") != args.id or pending[0]["id"] != args.id:
                    raise ValueError("File ID does not match the next file in the reserved batch")
                record(state, pending[0], args.path)
                result = {"verified": pending[0]["name"], "path": str(args.path.resolve())}
            elif args.command == "release":
                if state.get("in_flight") != args.id:
                    raise ValueError("File ID does not match the active Chrome download claim")
                del state["in_flight"]
                result = {"released": args.id}
            else:
                result = status(state)
    except (OSError, ValueError, TypeError, KeyError) as error:
        parser.exit(1, f"{error}\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
