"""Fail-closed APT simulation guardrail and Docker daemon.json helper for Base 39."""

from __future__ import annotations

import argparse
from collections.abc import Iterable, Mapping, Sequence
import json
from pathlib import Path
import re
import subprocess
import sys
from typing import Any

_REMV_RE = re.compile(r"^Remv\s+(\S+)")
_INST_RE = re.compile(r"^Inst\s+(\S+)(?:\s+\[([^\]]+)\])?\s+\(([^)]+)\)")


def normalize_pkg_names(names: Iterable[str]) -> set[str]:
    """Return exact names plus base names stripped of `:arch` suffixes for matching."""
    out: set[str] = set()
    for raw in names:
        name = raw.strip()
        if not name:
            continue
        out.add(name)
        if ":" in name:
            out.add(name.split(":", 1)[0])
    return out


def compute_install_targets(
    spec: Mapping[str, Any],
    installed_packages: Mapping[str, str],
) -> list[str]:
    """Build exact apt-get install targets: all pinned_and_held + only missing ensure_present."""
    targets: list[str] = []
    pinned: Mapping[str, str] = spec.get("pinned_and_held", {})
    for pkg, version in pinned.items():
        if installed_packages.get(pkg) == version:
            continue
        targets.append(f"{pkg}={version}")
    for pkg in spec.get("ensure_present", []):
        if pkg in installed_packages:
            continue
        targets.append(pkg)
    return targets


def parse_apt_simulate(output: str) -> dict[str, list[dict[str, str]]]:
    """Parse `apt-get install --simulate` stdout into removed, upgraded, and installed entries."""
    removed: list[dict[str, str]] = []
    upgraded: list[dict[str, str]] = []
    fresh: list[dict[str, str]] = []
    for raw in output.splitlines():
        line = raw.strip()
        if not line:
            continue
        remv = _REMV_RE.match(line)
        if remv:
            removed.append({"package": remv.group(1), "line": line})
            continue
        inst = _INST_RE.match(line)
        if inst:
            pkg, previous, target = inst.group(1), inst.group(2), inst.group(3)
            entry = {
                "package": pkg,
                "previous": previous or "",
                "target": target,
                "line": line,
            }
            if previous:
                upgraded.append(entry)
            else:
                fresh.append(entry)
    return {"removed": removed, "upgraded": upgraded, "fresh": fresh}


def validate_apt_simulate(
    simulate_output: str,
    held_packages: Iterable[str],
    protected_holds: Iterable[str],
) -> dict[str, Any]:
    """Fail closed if APT would remove any package or touch any held/protected package."""
    parsed = parse_apt_simulate(simulate_output)
    protected_exact = {
        p.strip() for p in (*held_packages, *protected_holds) if p.strip()
    }
    protected_bases = normalize_pkg_names(protected_exact)

    violations: list[str] = []
    for entry in parsed["removed"]:
        violations.append(f"Package removal forbidden: {entry['line']}")

    for entry in parsed["upgraded"]:
        pkg = entry["package"]
        base = pkg.split(":", 1)[0]
        if pkg in protected_exact or base in protected_bases:
            violations.append(
                f"Held/protected package would change ({entry['previous']} -> {entry['target']}): {pkg}"
            )

    for entry in parsed["fresh"]:
        pkg = entry["package"]
        if pkg in protected_exact:
            violations.append(
                f"Protected held package unexpectedly marked for fresh install: {pkg}"
            )

    return {
        "ok": not violations,
        "violations": violations,
        "removed_count": len(parsed["removed"]),
        "upgraded_count": len(parsed["upgraded"]),
        "fresh_count": len(parsed["fresh"]),
        "upgraded_packages": [e["package"] for e in parsed["upgraded"]],
    }


def merge_daemon_json(
    existing: Mapping[str, Any] | None,
    required: Mapping[str, Any],
) -> dict[str, Any]:
    """Merge required Docker daemon settings into existing config without losing other keys."""
    merged: dict[str, Any] = dict(existing or {})
    if "features" in required:
        features = dict(merged.get("features") or {})
        features.update(required["features"])
        merged["features"] = features
        if (
            features.get("containerd-snapshotter") is True
            and merged.get("storage-driver") == "overlay2"
        ):
            # Docker 29 Base 38 stores preinstalled images in the containerd
            # image store (overlayfs snapshotter); forcing legacy overlay2
            # hides workplace_runtime and meeting_runtime images.
            merged.pop("storage-driver", None)
    if "storage-driver" in required:
        merged["storage-driver"] = required["storage-driver"]
    merged["log-driver"] = required["log-driver"]
    log_opts = dict(merged.get("log-opts") or {})
    log_opts.update(required["log-opts"])
    merged["log-opts"] = log_opts

    registries: list[str] = []
    for value in [
        *(merged.get("insecure-registries") or []),
        *(required.get("insecure-registries") or []),
    ]:
        if isinstance(value, str) and value not in registries:
            registries.append(value)
    merged["insecure-registries"] = registries
    return merged


def _dpkg_installed_map() -> dict[str, str]:
    proc = subprocess.run(
        ["dpkg-query", "-W", "-f=${db:Status-Abbrev}\t${Package}\t${Version}\n"],
        capture_output=True,
        text=True,
        check=True,
    )
    installed: dict[str, str] = {}
    for line in proc.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) == 3 and len(parts[0]) >= 2 and parts[0][1] == "i":
            installed[parts[1]] = parts[2]
    return installed


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_targets = sub.add_parser("compute-targets")
    p_targets.add_argument("--spec", type=Path, required=True)

    p_sim = sub.add_parser("check-simulate")
    p_sim.add_argument("--spec", type=Path, required=True)
    p_sim.add_argument("--simulate-file", type=Path, required=True)
    p_sim.add_argument("--holds-file", type=Path, required=True)

    p_daemon = sub.add_parser("write-daemon-json")
    p_daemon.add_argument("--docker-config", type=Path, required=True)
    p_daemon.add_argument("--target", type=Path, required=True)

    args = parser.parse_args(argv)

    if args.cmd == "compute-targets":
        spec = json.loads(args.spec.read_text(encoding="utf-8"))
        targets = compute_install_targets(spec, _dpkg_installed_map())
        for t in targets:
            print(t)
        return 0

    if args.cmd == "check-simulate":
        spec = json.loads(args.spec.read_text(encoding="utf-8"))
        sim_text = args.simulate_file.read_text(encoding="utf-8")
        held_lines = [
            l.strip()
            for l in args.holds_file.read_text(encoding="utf-8").splitlines()
            if l.strip()
        ]
        result = validate_apt_simulate(
            sim_text,
            held_lines,
            spec.get("protected_base38_holds", []),
        )
        print(json.dumps(result, indent=2))
        if not result["ok"]:
            for v in result["violations"]:
                print(f"ERROR: {v}", file=sys.stderr)
            return 1
        return 0

    if args.cmd == "write-daemon-json":
        cfg = json.loads(args.docker_config.read_text(encoding="utf-8"))
        existing: dict[str, Any] = {}
        if args.target.exists():
            raw = args.target.read_text(encoding="utf-8").strip()
            if raw:
                loaded = json.loads(raw)
                if not isinstance(loaded, dict):
                    raise ValueError(f"{args.target} must contain a JSON object")
                existing = loaded
        merged = merge_daemon_json(existing, cfg["daemon_json"])
        args.target.parent.mkdir(parents=True, exist_ok=True)
        args.target.write_text(
            json.dumps(merged, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
