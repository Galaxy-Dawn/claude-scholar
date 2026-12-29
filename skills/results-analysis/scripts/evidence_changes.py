#!/usr/bin/env python3
"""Record or compare the local files behind selected research claims."""

import argparse
import errno
import hashlib
import json
import os
import re
import stat
import sys
from collections import defaultdict
from pathlib import Path


def unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON key: {key}")
        result[key] = value
    return result


def require_fields(obj, fields, label):
    if not isinstance(obj, dict) or set(obj) != set(fields):
        raise ValueError(f"{label} must contain exactly {', '.join(fields)}")


def read_json(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Expected a regular file: {path.name}")
    obj = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_keys)
    if not isinstance(obj, dict) or type(obj.get("version")) is not int or obj["version"] != 1:
        raise ValueError(f"Expected version 1 in {path.name}")
    return obj


def names(values, label):
    if (not isinstance(values, list) or not values
            or not all(isinstance(v, str) and v.strip() for v in values)
            or len(set(values)) != len(values)):
        raise ValueError(f"Expected a nonempty list of distinct strings in {label}")
    return values


def index_claims(mapping):
    require_fields(mapping, ["version", "evidence", "claims"], "Evidence map")
    evidence, claims = mapping["evidence"], mapping["claims"]
    if not all(isinstance(x, dict) and x for x in (evidence, claims)):
        raise ValueError("Evidence and claims must be nonempty objects")

    users = defaultdict(set)
    documents = defaultdict(set)
    for label, claim in claims.items():
        require_fields(claim, ["document", "uses"], label)
        if not label.strip() or not isinstance(claim["document"], str):
            raise ValueError("Expected a claim label and document path")
        documents[claim["document"]].add(label)
        for key in names(claim["uses"], label):
            users[key].add(label)
    if users.keys() != evidence.keys():
        raise ValueError("Evidence IDs differ from those used by claims: "
                         + ", ".join(sorted(users.keys() ^ evidence.keys())))

    sources = defaultdict(set)
    for key, files in evidence.items():
        if not key.strip():
            raise ValueError("Empty evidence ID")
        for name in names(files, key):
            sources[name].add(key)
    return {
        name: {
            "evidence": sorted(sources[name]),
            "claims": sorted(documents[name].union(*(users[key] for key in sources[name]))),
        }
        for name in sorted(sources.keys() | documents.keys())
    }


def file_id(info):
    return info.st_dev, info.st_ino


def digest(root, name, seen, recording):
    path = root
    for part in name.split("/"):
        path = path / part
        if path.is_symlink():
            raise OSError(errno.EINVAL, "Symbolic links are unsupported")
    info = path.stat()
    if not stat.S_ISREG(info.st_mode):
        raise OSError(errno.EINVAL, "Expected a regular file")
    # Different spellings can name the same file on case-insensitive volumes.
    if info.st_ino and file_id(info) in seen:
        raise ValueError(f"Use one path per file: {name} aliases {seen[file_id(info)]}")
    # At check time two previously distinct paths may now share an inode.
    # Compare both against their original digests to retain each claim's impact.
    if recording:
        seen[file_id(info)] = name
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def write_snapshot(path, snapshot):
    stream = path.open("x", encoding="utf-8")
    created = None
    try:
        with stream:
            created = os.fstat(stream.fileno())
            json.dump(snapshot, stream, indent=2)
            stream.write("\n")
    except OSError:
        if created is not None and path.exists() and os.path.samestat(created, path.lstat()):
            path.unlink()
        raise


def compare(action, map_path, lock_path):
    root = map_path.parent.resolve()
    if root != lock_path.parent.resolve() or map_path.name == lock_path.name:
        raise ValueError("Use separate map and snapshot files in the same directory")
    mapping = read_json(map_path)
    index = index_claims(mapping)
    for name in index:
        if (name in (map_path.name, lock_path.name) or "\\" in name or "\0" in name
                or ":" in name
                or any(p in ("", ".", "..") for p in name.split("/"))):
            raise ValueError(f"Expected a project-relative file path: {name!r}")

    encoded = json.dumps(mapping, sort_keys=True).encode()
    map_hash = hashlib.sha256(encoded).hexdigest()
    seen = {file_id(map_path.stat()): map_path.name}
    if action == "check":
        lock = read_json(lock_path)
        seen[file_id(lock_path.stat())] = lock_path.name
        require_fields(lock, ["version", "map_sha256", "files"], "Snapshot")
        if lock["map_sha256"] != map_hash:
            raise ValueError("Evidence map changed since recording")
        hashes = lock["files"]
        if (not isinstance(hashes, dict) or hashes.keys() != index.keys()
                or not all(isinstance(h, str) and re.fullmatch("[0-9a-f]{64}", h)
                           for h in hashes.values())):
            raise ValueError("Invalid or incomplete snapshot file hashes")

    files = {}
    changes = []
    for name, impact in index.items():
        try:
            files[name] = digest(root, name, seen, action == "record")
        except OSError as error:
            if action == "record":
                raise ValueError(f"Cannot record {name}: {error.strerror}") from error
            reason = "missing" if isinstance(error, FileNotFoundError) else "unreadable"
        else:
            if action == "record" or files[name] == hashes[name]:
                continue
            reason = "modified"
        changes.append({"path": name, "reason": reason, **impact})

    if action == "record":
        snapshot = {"version": 1, "map_sha256": map_hash, "files": files}
        write_snapshot(lock_path, snapshot)
        status = "recorded"
    else:
        status = "changed" if changes else "unchanged"
    return {"status": status, "scope": "declared_files_only", "file_count": len(index),
            "claim_count": len(mapping["claims"]), "changes": changes}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["record", "check"])
    parser.add_argument("map", type=Path, help="JSON mapping claims to local evidence")
    parser.add_argument("snapshot", type=Path, help="Write once with record, read with check")
    args = parser.parse_args()
    try:
        result = compare(args.action, args.map, args.snapshot)
    except (ValueError, OSError, RuntimeError) as error:
        result = {"status": "error", "error": str(error)}
    result["scientific_validity"] = "not_assessed"
    print(json.dumps(result, sort_keys=True))
    return {"changed": 1, "error": 2}.get(result["status"], 0)


if __name__ == "__main__":
    sys.exit(main())
