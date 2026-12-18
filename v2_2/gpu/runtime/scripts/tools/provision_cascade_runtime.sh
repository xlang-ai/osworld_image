#!/usr/bin/env bash
# Image build only: Cascade/LeRobot libraries, without task assets or records.
# Usage: sudo bash provision_cascade_runtime.sh scripts/tools/cascade_runtime
set -euo pipefail

SPEC=$(realpath "$1")
ROOT=/opt/osworld/cascade-runtime-v1
RECEIPT=/opt/osworld/cascade-runtime.json
PYTHON=/opt/osworld/eval-venvs/dreamsim/bin/python

[ "$(id -u)" -eq 0 ] || { echo "run as root" >&2; exit 1; }
exec > >(tee -a /var/log/osworld-cascade-provision.log) 2>&1
export DEBIAN_FRONTEND=noninteractive
if ! command -v cc >/dev/null || [ ! -f /usr/include/linux/input.h ]; then
    apt-get update -qq
    apt-get install -y --no-install-recommends --no-upgrade build-essential linux-libc-dev
fi
install -d -m 755 "$ROOT"
install -m 644 "$SPEC/requirements.lock.txt" "$ROOT/requirements.lock.txt"
"$PYTHON" -m venv "$ROOT/venv"
"$ROOT/venv/bin/python" -m pip install --disable-pip-version-check --no-cache-dir -r "$ROOT/requirements.lock.txt"
"$ROOT/venv/bin/python" -m pip check
"$ROOT/venv/bin/python" -I -B - "$ROOT" "$RECEIPT" <<'PY'
import hashlib
import importlib.metadata
import json
from pathlib import Path
import platform
import sys

root, receipt = map(Path, sys.argv[1:])
packages = {
    dist.metadata["Name"].lower().replace("_", "-"): dist.version
    for dist in importlib.metadata.distributions()
}
for line in (root / "requirements.lock.txt").read_text().splitlines():
    name, version = line.split("==")
    assert packages[name.lower().replace("_", "-")] == version, name
assert platform.python_version() == "3.12.14"
import mujoco
import torch
import torchcodec
from lerobot.datasets.lerobot_dataset import LeRobotDataset

receipt.write_text(json.dumps({
    "schema": 1,
    "root": str(root),
    "python": platform.python_version(),
    "lock_sha256": hashlib.sha256((root / "requirements.lock.txt").read_bytes()).hexdigest(),
    "packages": dict(sorted(packages.items())),
}, indent=2, sort_keys=True) + "\n")
print(receipt.read_text())
print("receipt_sha256", hashlib.sha256(receipt.read_bytes()).hexdigest())
PY
chown -R root:root "$ROOT" "$RECEIPT"
chmod -R a+rX,a-w "$ROOT" "$RECEIPT"
echo "Cascade runtime installed; qualify CUDA, EGL and a fresh clone before release."
