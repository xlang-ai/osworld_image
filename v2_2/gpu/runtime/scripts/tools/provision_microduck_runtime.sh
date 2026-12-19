#!/usr/bin/env bash
# Image build only: pinned libraries, without robot/task assets or agent tools.
# Usage: sudo bash provision_microduck_runtime.sh scripts/tools/microduck_runtime
set -euo pipefail

SPEC=$(realpath "$1")
ROOT=/opt/osworld/microduck-runtime-v1
RECEIPT=/opt/osworld/microduck-runtime.json
UV=/home/user/.local/bin/uv

[ "$(id -u)" -eq 0 ] || { echo "run as root" >&2; exit 1; }
test ! -e "$ROOT" && test ! -e "$RECEIPT"
exec > >(tee -a /var/log/osworld-microduck-provision.log) 2>&1
install -d -m 755 "$ROOT"
install -m 644 "$SPEC/pyproject.toml" "$SPEC/uv.lock" "$SPEC/pins.json" "$ROOT/"
export UV_PYTHON_INSTALL_DIR="$ROOT/python" UV_PROJECT_ENVIRONMENT="$ROOT/venv"
export UV_CACHE_DIR=/var/tmp/osworld-microduck-uv
"$UV" python install --no-bin 3.12.14
"$UV" sync --frozen --no-install-project --extra training --python 3.12.14 --project "$ROOT"
"$UV" pip check --python "$ROOT/venv/bin/python"
"$ROOT/venv/bin/python" -I -B - "$ROOT" "$RECEIPT" <<'PY'
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import sys

root, receipt = map(Path, sys.argv[1:])
pins = json.loads((root / "pins.json").read_text())
assert str(root) == pins["root"]
assert platform.python_version() == pins["python"]
packages = {name: importlib.metadata.version(name) for name in pins["packages"]}
for name, expected in pins["packages"].items():
    assert packages[name].split("+")[0] == expected, (name, packages[name])
import mujoco
import onnxruntime
import torch
import warp
import mujoco_warp

data = {
    "schema": 1,
    "root": str(root),
    "python": platform.python_version(),
    "packages": packages,
    "lock_sha256": hashlib.sha256((root / "uv.lock").read_bytes()).hexdigest(),
}
files = {}
for folder in (root / "python", root / "venv"):
    for parent, dirs, names in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if d != "__pycache__")
        for name in sorted(names):
            path = Path(parent) / name
            if path.suffix == ".pyc":
                continue
            if path.is_symlink():
                value = "link:" + os.readlink(path)
            else:
                digest = hashlib.sha256()
                with path.open("rb") as stream:
                    for block in iter(lambda: stream.read(1 << 20), b""):
                        digest.update(block)
                value = digest.hexdigest()
            files[path.relative_to(root).as_posix()] = value
manifest = root / "installed-manifest.json"
manifest.write_text(json.dumps(files, sort_keys=True) + "\n")
data["installed_manifest_sha256"] = hashlib.sha256(manifest.read_bytes()).hexdigest()
receipt.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
print(receipt.read_text())
print("receipt_sha256", hashlib.sha256(receipt.read_bytes()).hexdigest())
PY
chown -R root:root "$ROOT" "$RECEIPT"
chmod -R a+rX,a-w "$ROOT" "$RECEIPT"
rm -rf "$UV_CACHE_DIR"
echo "Runtime installed. Qualify CUDA and a fresh clone before publishing."
