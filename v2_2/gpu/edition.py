"""Verify the OSWorld v2.2 GPU Heavy desktop runtime inventory."""

import os
from pathlib import Path
import subprocess

RECEIPT = Path("/opt/osworld/desktop-edition.json")
UNITY = (
    "/opt/unity/6000.3.25f1",
    "/usr/lib/unityhub",
    "/usr/local/bin/unity-6000.3.25f1",
    "/opt/osworld/unity-runtime.json",
    "/home/user/.config/UnityHub",
    "/etc/apt/sources.list.d/unityhub.list",
    "/usr/share/keyrings/unityhub.gpg",
)
HEAVY_ONLY = (
    "/home/user/.local/share/isaac-sim/6.0.1",
    "/opt/osworld/isaaclab",
    "/opt/osworld/g1-stairs-runtime-v1",
    "/opt/osworld/cascade-runtime-v1",
    "/opt/osworld/microduck-runtime-v1",
    "/opt/osworld/eval-venvs/openfe",
    "/opt/osworld/eval-venvs/biopharma",
    "/opt/osworld/biopharma-runtime",
    "/opt/osworld/racecar-runtime-v1",
)
METADATA = tuple(
    "/opt/osworld/" + name
    for name in (
        "g1-isaac51-runtime.json",
        "g1-isaac51-runtime.manifest.json",
        "cascade-runtime.json",
        "microduck-runtime.json",
        "openfe-runtime.json",
        "biopharma-runtime.json",
        "racecar-runtime.json",
        "racecar-runtime.manifest.json",
    )
)
SHARED = (
    "/opt/osworld/task3-047-runtime/freecad/AppRun",
    "/opt/osworld/eval-venvs/dreamsim/bin/python",
    "/opt/osworld/eval-venvs/cad/bin/python",
    "/opt/blender-5.0.1-linux-x64/blender",
    "/opt/osworld/flightgear-2024.1.7",
    "/opt/osworld/task2082-runtime",
    "/opt/osworld/docker-runtime.json",
    "/usr/local/bin/openfoam2512",
)


def run(*args):
    return subprocess.check_output(args, text=True, env={**os.environ, "LC_ALL": "C"})


def snaps():
    lines = run("snap", "list", "--all").splitlines()
    if not lines or lines[0].split()[:3] != ["Name", "Version", "Rev"]:
        raise RuntimeError("Unexpected snap inventory")
    active, disabled = set(), set()
    for row in lines[1:]:
        name, _, rev, _, _, notes = row.split()
        (disabled if "disabled" in notes.split(",") else active).add((name, rev))
    if (
        active & disabled
        or not active
        or any(name not in dict(active) for name, _ in disabled)
    ):
        raise RuntimeError("Missing active Snap revision")
    return active, disabled


def require(paths):
    missing = [p for p in paths if not Path(p).exists()]
    if missing:
        raise RuntimeError(f"Missing required paths: {missing}")


def verify():
    require(SHARED)
    leftovers = [p for p in UNITY if os.path.lexists(p)]
    if leftovers:
        raise RuntimeError(f"Unexpected paths: {leftovers}")
    require(HEAVY_ONLY + METADATA)
    active, _ = snaps()
    return sorted([list(pair) for pair in active])
