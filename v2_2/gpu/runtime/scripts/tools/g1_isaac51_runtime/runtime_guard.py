"""Validate the complete prepared runtime using its own Python interpreter."""

import argparse
import hashlib
import importlib.metadata
import json
from pathlib import Path
import subprocess
import sys


def validate_runtime(runtime: Path, expected: dict) -> dict:
    lock = runtime / "requirements.lock"
    lock_sha = hashlib.sha256(lock.read_bytes()).hexdigest()
    if lock_sha != expected["dependency_lock_sha256"]:
        raise ValueError("Runtime dependency lock changed")
    receipt = json.loads((runtime / "ready.json").read_text())
    for key in (
        "isaaclab_commit",
        "dependency_lock_sha256",
        "isaaclab_compat_patch_sha256",
    ):
        if receipt.get(key) != expected[key]:
            raise ValueError("Runtime preparation receipt differs: " + key)
    pins = dict(
        line.split("==", 1)
        for line in lock.read_text().splitlines()
        if line and not line.startswith("#")
    )
    packages = {name: importlib.metadata.version(name) for name in pins}
    python = ".".join(map(str, sys.version_info[:2]))
    if packages != pins or python != expected["python"]:
        raise ValueError("Full runtime package set differs from its lock")
    if any(
        packages.get(k.lower().replace("_", "-")) != v
        for k, v in expected["packages"].items()
    ):
        raise ValueError("Pinned runtime specification differs from its lock")
    subprocess.run(
        [
            "/home/user/.local/bin/uv",
            "pip",
            "check",
            "--python",
            sys.executable,
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=60,
    )
    return dict(python=python, packages=packages, dependency_check="passed")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--runtime", type=Path, required=True)
    p.add_argument("--expected", type=Path, required=True)
    args = p.parse_args()
    print(
        json.dumps(
            validate_runtime(args.runtime, json.loads(args.expected.read_text()))
        )
    )
