#!/usr/bin/env bash
# Build the shared-image DreamSim CPU runtime.
#
# Run as root on a base-image builder, never on a task VM:
#   provision_dreamsim_runtime.sh /path/to/dir-containing-dreamsim_eval
#
# Installs a standalone CPython 3.12 (scipy 1.16 needs >= 3.11; the system
# Python is 3.10) with the pinned requirements into /opt/osworld/eval-venvs/
# dreamsim, downloads the official DreamSim ensemble weights into weights/,
# proves offline inference in a network-less namespace, removes generated
# caches and seals the tree. The manifest is written outside the measured tree;
# pin its sha256 in the environment profile (dreamsim_runtime_manifest_sha256).
# Also installs acl and python3-venv so Twin Dial setup needs no apt.
set -euo pipefail

METRICS=$(realpath "$1")
METRIC_DIR="$METRICS/dreamsim_eval"
ROOT=/opt/osworld/eval-venvs/dreamsim
MANIFEST=/opt/osworld/eval-venvs/dreamsim.manifest.json
PYTHON_SERIES=3.12
BUILD=/tmp/dreamsim-build
export UV_PYTHON_INSTALL_DIR="$BUILD/python" UV_CACHE_DIR="$BUILD/uv-cache"
export HOME="$BUILD/home" XDG_CACHE_HOME="$BUILD/home/.cache"
export PYTHONDONTWRITEBYTECODE=1

test -f "$METRIC_DIR/requirements-eval.txt"
test ! -e "$ROOT" && test ! -e "$MANIFEST"
mkdir -p "$BUILD/home" "$(dirname "$ROOT")"

apt-get update -qq
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq acl python3-venv

UV=$(command -v uv || echo /home/user/.local/bin/uv)
"$UV" --version
# Match the standalone CPython used by the robot runtime.
"$UV" python install 3.12.14
SOURCES=("$UV_PYTHON_INSTALL_DIR"/cpython-"$PYTHON_SERIES".*-linux-x86_64-gnu)
test "${#SOURCES[@]}" -eq 1
cp -a "${SOURCES[0]}" "$ROOT"
test -e "$ROOT/bin/python" || ln -s "python$PYTHON_SERIES" "$ROOT/bin/python"
"$ROOT/bin/python" --version
rm -f "$ROOT"/lib/python3.12/EXTERNALLY-MANAGED

PIP=("$UV" pip install --python "$ROOT/bin/python" --no-compile)
"${PIP[@]}" --index-url https://download.pytorch.org/whl/cpu \
  torch==2.5.1 torchvision==0.20.1
"${PIP[@]}" -r "$METRIC_DIR/requirements-eval.txt"

# Official weights, fetched once by DreamSim itself into the measured cache.
"$ROOT/bin/python" -B - "$ROOT/weights" <<'EOF'
import sys
import torch
from dreamsim import dreamsim

torch.hub.set_dir(sys.argv[1])
dreamsim(pretrained=True, device="cpu", dreamsim_type="ensemble", cache_dir=sys.argv[1])
EOF

# Offline smoke through the task's own metric code: no network namespace.
unshare -n env HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 \
  "$ROOT/bin/python" -B - "$METRICS" "$ROOT/weights" <<'EOF'
import json, sys
from pathlib import Path
from PIL import Image, ImageDraw

sys.path.insert(0, sys.argv[1])
from dreamsim_eval.dreamsim_metric import DreamSimDistance

a = Image.new("RGB", (1024, 1024), "white")
b = a.copy()
ImageDraw.Draw(b).ellipse((200, 200, 800, 800), fill="black")
metric = DreamSimDistance(Path(sys.argv[2]))
same, different = metric(a, a), metric(a, b)
assert same < 1e-4 < different, (same, different)
print(json.dumps({"same": same, "different": different, "metadata": metric.metadata}))
EOF

find "$ROOT" -name __pycache__ -type d -prune -exec rm -rf {} +
chown -R root:root "$ROOT"
chmod -R a+rX,go-w "$ROOT"

python3 -B "$METRIC_DIR/eval_runtime.py" --output "$MANIFEST"
chmod 644 "$MANIFEST"
python3 -B - "$MANIFEST" <<'EOF'
import json, sys
m = json.load(open(sys.argv[1]))
print("manifest files:", len(m["files"]))
EOF
sha256sum "$MANIFEST"
rm -rf "$BUILD"
