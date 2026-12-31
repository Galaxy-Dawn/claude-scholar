#!/usr/bin/env python3
"""Record or compare the Python environment behind an experiment run."""

import argparse
import errno
import importlib.metadata
import json
import os
import platform
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

SCHEMA_VERSION = 1
REQUIRED_KEYS = {"schema", "recorded_at", "python", "platform", "packages"}
ALLOWED_KEYS = REQUIRED_KEYS | {"git", "env", "command"}


def unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON key: {key}")
        result[key] = value
    return result


def normalize_package_name(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def collect_packages():
    found = {}
    for dist in importlib.metadata.distributions():
        try:
            meta = dist.metadata
            raw_name = meta.get("Name") if meta is not None else None
        except (AttributeError, KeyError, OSError, ValueError, UnicodeDecodeError):
            continue
        if not isinstance(raw_name, str) or not raw_name.strip():
            continue
        key = normalize_package_name(raw_name.strip())
        if not key:
            continue
        try:
            version = dist.version
        except (AttributeError, KeyError, OSError, ValueError, UnicodeDecodeError):
            version = None
        version_str = str(version).strip() if version is not None else ""
        found.setdefault(key, set()).add(version_str)

    packages = {}
    for key in sorted(found):
        versions = sorted(found[key])
        packages[key] = versions[0] if len(versions) == 1 else versions
    return packages


def run_git(args):
    try:
        return subprocess.run(
            ["git", *args],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (FileNotFoundError, OSError, subprocess.SubprocessError):
        return None


def read_git_info():
    inside = run_git(["rev-parse", "--is-inside-work-tree"])
    if inside is None or inside.returncode != 0 or inside.stdout.strip() != "true":
        return None

    commit_proc = run_git(["rev-parse", "HEAD"])
    commit = commit_proc.stdout.strip() if commit_proc and commit_proc.returncode == 0 else None
    if not commit:
        commit = None

    status_proc = run_git(["--no-optional-locks", "status", "--porcelain", "--untracked-files=normal"])
    if status_proc is not None and status_proc.returncode == 0:
        dirty = bool(status_proc.stdout.strip())
    else:
        dirty = None

    branch_proc = run_git(["symbolic-ref", "--short", "-q", "HEAD"])
    if branch_proc is not None and branch_proc.returncode == 0:
        branch = branch_proc.stdout.strip() or None
    else:
        branch = None

    return {"commit": commit, "dirty": dirty, "branch": branch}


def validate_env_names(names):
    cleaned = []
    seen = set()
    for name in names:
        if not name or not name.strip() or "=" in name or "\0" in name or any(c.isspace() for c in name):
            raise ValueError(f"Invalid environment variable name: {name!r}")
        if name not in seen:
            seen.add(name)
            cleaned.append(name)
    return sorted(cleaned)


def build_snapshot(env_names, command):
    if command is not None and not command.strip():
        raise ValueError("--command must be a non-empty string")

    snapshot = {
        "schema": SCHEMA_VERSION,
        "recorded_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "python": {
            "version": platform.python_version(),
            "implementation": platform.python_implementation(),
        },
        "platform": {
            "system": platform.system(),
            "release": platform.release(),
            "machine": platform.machine(),
        },
        "packages": collect_packages(),
    }

    git_info = read_git_info()
    if git_info is not None:
        snapshot["git"] = git_info

    if env_names:
        cleaned = validate_env_names(env_names)
        snapshot["env"] = {name: os.environ.get(name) for name in cleaned}

    if command is not None:
        snapshot["command"] = command

    return snapshot


def write_snapshot_atomic(out_path, snapshot):
    if out_path.exists() or out_path.is_symlink():
        raise FileExistsError(f"Refusing to overwrite existing path: {out_path.name}")
    parent = out_path.parent
    if not parent.is_dir():
        raise OSError(f"Parent directory does not exist: {parent}")

    payload = json.dumps(snapshot, indent=2) + "\n"
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=parent,
            prefix=f".{out_path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        no_link_errnos = {errno.EPERM, errno.EXDEV} | {
            getattr(errno, name) for name in ("ENOTSUP", "EOPNOTSUPP") if hasattr(errno, name)
        }
        try:
            os.link(tmp_path, out_path)
        except OSError as exc:
            if exc.errno not in no_link_errnos:
                raise
            if out_path.exists() or out_path.is_symlink():
                raise FileExistsError(f"Refusing to overwrite existing path: {out_path.name}") from exc
            os.replace(tmp_path, out_path)
            tmp_path = None
    finally:
        if tmp_path is not None and (tmp_path.exists() or tmp_path.is_symlink()):
            try:
                tmp_path.unlink()
            except OSError:
                pass


def parse_iso_timestamp(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}: recorded_at must be an ISO-8601 timestamp string")
    normalized = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise ValueError(f"{label}: recorded_at is not a valid ISO-8601 timestamp") from exc
    return value


def validate_snapshot(data, label):
    if not isinstance(data, dict):
        raise ValueError(f"{label}: expected a JSON object")
    keys = set(data)
    if "schema" not in data or type(data["schema"]) is not int or data["schema"] != SCHEMA_VERSION:
        raise ValueError(f"{label}: unsupported or missing schema version (expected {SCHEMA_VERSION})")
    missing = REQUIRED_KEYS - keys
    if missing:
        raise ValueError(f"{label}: missing required fields: {', '.join(sorted(missing))}")
    extra = keys - ALLOWED_KEYS
    if extra:
        raise ValueError(f"{label}: unexpected fields: {', '.join(sorted(extra))}")

    parse_iso_timestamp(data["recorded_at"], label)

    py = data["python"]
    if (not isinstance(py, dict) or set(py) != {"version", "implementation"}
            or not all(isinstance(v, str) and v.strip() for v in py.values())):
        raise ValueError(f"{label}: invalid python metadata")

    plat = data["platform"]
    if (not isinstance(plat, dict) or set(plat) != {"system", "release", "machine"}
            or not all(isinstance(v, str) for v in plat.values())):
        raise ValueError(f"{label}: invalid platform metadata")

    pkgs = data["packages"]
    if not isinstance(pkgs, dict):
        raise ValueError(f"{label}: packages must be a JSON object")
    for name, ver in pkgs.items():
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"{label}: invalid package name")
        if isinstance(ver, str):
            continue
        if isinstance(ver, list) and ver and all(isinstance(v, str) for v in ver):
            continue
        raise ValueError(f"{label}: invalid version for package {name!r}")

    if "git" in data:
        git_info = data["git"]
        if not isinstance(git_info, dict) or set(git_info) != {"commit", "dirty", "branch"}:
            raise ValueError(f"{label}: invalid git metadata")
        if git_info["commit"] is not None and (
            not isinstance(git_info["commit"], str) or not git_info["commit"].strip()
        ):
            raise ValueError(f"{label}: invalid git commit")
        if git_info["dirty"] is not None and not isinstance(git_info["dirty"], bool):
            raise ValueError(f"{label}: invalid git dirty flag")
        if git_info["branch"] is not None and (
            not isinstance(git_info["branch"], str) or not git_info["branch"].strip()
        ):
            raise ValueError(f"{label}: invalid git branch")

    if "env" in data:
        env_map = data["env"]
        if not isinstance(env_map, dict):
            raise ValueError(f"{label}: env must be a JSON object")
        for key, val in env_map.items():
            if not isinstance(key, str) or not key.strip():
                raise ValueError(f"{label}: invalid env variable name")
            if val is not None and not isinstance(val, str):
                raise ValueError(f"{label}: invalid value for env variable {key!r}")

    if "command" in data and not isinstance(data["command"], str):
        raise ValueError(f"{label}: command must be a string")

    return data


def read_snapshot(path):
    if not path.is_file():
        raise ValueError(f"Expected a readable file: {path.name}")
    try:
        raw = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ValueError(f"Cannot read {path.name}: {exc}") from exc
    try:
        data = json.loads(raw, object_pairs_hook=unique_keys)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON in {path.name}: {exc}") from exc
    return validate_snapshot(data, path.name)


def compute_diff(old, new):
    old_pkgs, new_pkgs = old["packages"], new["packages"]
    pkg_added = {k: new_pkgs[k] for k in sorted(new_pkgs.keys() - old_pkgs.keys())}
    pkg_removed = {k: old_pkgs[k] for k in sorted(old_pkgs.keys() - new_pkgs.keys())}
    pkg_changed = {
        k: {"old": old_pkgs[k], "new": new_pkgs[k]}
        for k in sorted(old_pkgs.keys() & new_pkgs.keys())
        if old_pkgs[k] != new_pkgs[k]
    }

    py_changed = {
        field: {"old": old["python"][field], "new": new["python"][field]}
        for field in ("version", "implementation")
        if old["python"][field] != new["python"][field]
    }

    plat_changed = {
        field: {"old": old["platform"][field], "new": new["platform"][field]}
        for field in ("system", "release", "machine")
        if old["platform"][field] != new["platform"][field]
    }

    old_git = old.get("git")
    new_git = new.get("git")
    old_state = None if old_git is None else {"commit": old_git["commit"], "dirty": old_git["dirty"]}
    new_state = None if new_git is None else {"commit": new_git["commit"], "dirty": new_git["dirty"]}
    git_diff = None if old_state == new_state else {"old": old_state, "new": new_state}

    old_env, new_env = old.get("env", {}), new.get("env", {})
    env_added = {k: new_env[k] for k in sorted(new_env.keys() - old_env.keys())}
    env_removed = {k: old_env[k] for k in sorted(old_env.keys() - new_env.keys())}
    env_changed = {
        k: {"old": old_env[k], "new": new_env[k]}
        for k in sorted(old_env.keys() & new_env.keys())
        if old_env[k] != new_env[k]
    }

    identical = (
        not pkg_added
        and not pkg_removed
        and not pkg_changed
        and not py_changed
        and not plat_changed
        and git_diff is None
        and not env_added
        and not env_removed
        and not env_changed
    )

    return {
        "identical": identical,
        "python": py_changed,
        "platform": plat_changed,
        "git": git_diff,
        "packages": {
            "added": pkg_added,
            "removed": pkg_removed,
            "changed": pkg_changed,
        },
        "env": {
            "added": env_added,
            "removed": env_removed,
            "changed": env_changed,
        },
    }


def format_version(value):
    if isinstance(value, list):
        return ", ".join(value)
    return value


def format_env_value(value):
    if value is None:
        return "null"
    if value == "" or any(ch.isspace() for ch in value):
        return json.dumps(value)
    return value


def format_human(diff):
    if diff["identical"]:
        return "Environments are identical."
    lines = ["Environments differ:"]
    if diff["python"]:
        lines.append("  python:")
        for key, change in diff["python"].items():
            lines.append(f"    {key}: {change['old']} -> {change['new']}")
    if diff["platform"]:
        lines.append("  platform:")
        for key, change in diff["platform"].items():
            lines.append(f"    {key}: {change['old']} -> {change['new']}")
    if diff["git"] is not None:
        lines.append("  git:")
        old_git, new_git = diff["git"]["old"], diff["git"]["new"]
        if old_git is None or new_git is None:
            for label, state in (("old", old_git), ("new", new_git)):
                if state is None:
                    lines.append(f"    {label}: (not in a git work tree)")
                else:
                    commit = state["commit"] or "(no commits)"
                    lines.append(f"    {label}: commit={commit}, dirty={str(state['dirty']).lower()}")
        else:
            if old_git["commit"] != new_git["commit"]:
                lines.append(
                    f"    commit: {old_git['commit'] or '(none)'} -> {new_git['commit'] or '(none)'}"
                )
            if old_git["dirty"] != new_git["dirty"]:
                lines.append(
                    f"    dirty: {str(old_git['dirty']).lower()} -> {str(new_git['dirty']).lower()}"
                )
    pkgs = diff["packages"]
    if pkgs["added"] or pkgs["removed"] or pkgs["changed"]:
        lines.append("  packages:")
        if pkgs["added"]:
            lines.append("    added:")
            for name, ver in pkgs["added"].items():
                lines.append(f"      + {name}=={format_version(ver)}")
        if pkgs["removed"]:
            lines.append("    removed:")
            for name, ver in pkgs["removed"].items():
                lines.append(f"      - {name}=={format_version(ver)}")
        if pkgs["changed"]:
            lines.append("    changed:")
            for name, change in pkgs["changed"].items():
                lines.append(
                    f"      ~ {name}: {format_version(change['old'])} -> {format_version(change['new'])}"
                )
    env = diff["env"]
    if env["added"] or env["removed"] or env["changed"]:
        lines.append("  env:")
        if env["added"]:
            lines.append("    added:")
            for name, val in env["added"].items():
                lines.append(f"      + {name}={format_env_value(val)}")
        if env["removed"]:
            lines.append("    removed:")
            for name, val in env["removed"].items():
                lines.append(f"      - {name}={format_env_value(val)}")
        if env["changed"]:
            lines.append("    changed:")
            for name, change in env["changed"].items():
                lines.append(
                    f"      ~ {name}: {format_env_value(change['old'])} -> {format_env_value(change['new'])}"
                )
    return "\n".join(lines)


def cmd_record(args):
    snapshot = build_snapshot(args.env, args.command)
    write_snapshot_atomic(args.out, snapshot)
    pkg_count = len(snapshot["packages"])
    print(f"Recorded {args.out.name} ({pkg_count} packages)")
    return 0


def cmd_diff(args):
    old = read_snapshot(args.old)
    new = read_snapshot(args.new)
    diff = compute_diff(old, new)
    if args.json:
        print(json.dumps(diff, indent=2, sort_keys=True))
    else:
        print(format_human(diff))
    return 0 if diff["identical"] else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="action", required=True)

    rec = subparsers.add_parser("record", help="Write the current Python environment to OUT.json")
    rec.add_argument("out", type=Path, help="Destination JSON file (must not already exist)")
    rec.add_argument(
        "--env",
        action="extend",
        nargs="+",
        default=[],
        metavar="NAME",
        help="Environment variable names to record (missing variables are stored as null)",
    )
    rec.add_argument("--command", help="Optional experiment command string for provenance")

    dif = subparsers.add_parser("diff", help="Compare two recorded environment JSON files")
    dif.add_argument("old", type=Path, help="Baseline environment JSON file")
    dif.add_argument("new", type=Path, help="Comparison environment JSON file")
    dif.add_argument("--json", action="store_true", help="Print structured JSON diff output")

    args = parser.parse_args(argv)
    try:
        if args.action == "record":
            return cmd_record(args)
        return cmd_diff(args)
    except (ValueError, OSError, RuntimeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
