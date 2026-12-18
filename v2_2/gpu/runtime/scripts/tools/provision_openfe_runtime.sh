#!/usr/bin/env bash
# Provision the isolated OpenFE 1.13 alchemical free-energy GPU runtime.
#
# Run as root on a clean builder VM started from Base36 (ami-058ed40929a18a169),
# never on a task VM:
#   sudo scripts/tools/provision_openfe_runtime.sh
#
# Installs the hash-locked OpenFE 1.13 / OpenMM 8.4 CUDA / Kartograf / OpenFF
# NAGL / PoseBusters 0.6.5 / spyrmsd scientific environment into the root-owned
# read-only prefix /opt/osworld/eval-venvs/openfe, exposes /usr/local/bin
# wrappers (openfe-python, openfe), runs synthetic CUDA + NAGL + Kartograf +
# PoseBusters probes as unprivileged user, and writes /opt/osworld/openfe-runtime.json.
set -euo pipefail

[ "$(id -u)" -eq 0 ] || { echo "run as root" >&2; exit 1; }

SPEC_DIR=$(cd -- "$(dirname -- "$0")/openfe_runtime" && pwd)
RECEIPT=/opt/osworld/openfe-runtime.json
OPENFE_ENV=/opt/osworld/eval-venvs/openfe
DESKTOP_USER=user

MICROMAMBA_URL=https://github.com/mamba-org/micromamba-releases/releases/download/2.0.5-0/micromamba-linux-64
MICROMAMBA_SHA256=cdf5a2e18d213617b6c5c32d8763b4e8fc05f8173b4f4017997683cb984357eb

exec > >(tee -a /var/log/osworld-openfe-provision.log) 2>&1
test ! -e "$RECEIPT" || { echo "$RECEIPT already exists" >&2; exit 1; }
test ! -e "$OPENFE_ENV" || { echo "$OPENFE_ENV already exists" >&2; exit 1; }

BUILD_DIR=$(mktemp -d /tmp/osworld-openfe-build.XXXXXX)
cleanup() {
  rm -rf "$BUILD_DIR"
}
trap cleanup EXIT

echo "[1/5] Fetching hash-verified micromamba 2.0.5-0..."
curl -fsSL -o "$BUILD_DIR/micromamba" "$MICROMAMBA_URL"
echo "$MICROMAMBA_SHA256  $BUILD_DIR/micromamba" | sha256sum -c -
chmod 0755 "$BUILD_DIR/micromamba"

export MAMBA_ROOT_PREFIX="$BUILD_DIR/mamba-root"
mkdir -p /opt/osworld/eval-venvs "$BUILD_DIR/wheels" "$BUILD_DIR/mpl"

echo "[2/5] Building isolated OpenFE 1.13 environment from hash-locked manifests..."
"$BUILD_DIR/micromamba" create -y -p "$OPENFE_ENV" \
  --file "$SPEC_DIR/conda-linux-64.lock" </dev/null

"$OPENFE_ENV/bin/pip" download --no-cache-dir --no-deps --require-hashes \
  --dest "$BUILD_DIR/wheels" -r "$SPEC_DIR/pip-requirements.lock"
"$OPENFE_ENV/bin/pip" install --no-cache-dir --no-deps --no-index --no-build-isolation --require-hashes \
  --find-links "$BUILD_DIR/wheels" -r "$SPEC_DIR/pip-requirements.lock"

echo "[3/5] Installing CLI wrappers and setting root-only write permissions..."
entrypoints=()
for pair in "openfe-python:python" "openfe:openfe"; do
  name="${pair%%:*}"
  target="${pair##*:}"
  if [ -x "$OPENFE_ENV/bin/$target" ]; then
    cat > "/usr/local/bin/$name" <<EOF
#!/bin/sh
export PATH=$OPENFE_ENV/bin:\$PATH
exec $OPENFE_ENV/bin/$target "\$@"
EOF
    chmod 0755 "/usr/local/bin/$name"
    entrypoints+=("/usr/local/bin/$name")
  fi
done

chown -R root:root "$OPENFE_ENV"
chmod -R a+rX,go-w "$OPENFE_ENV"

echo "[4/5] Running synthetic CUDA OpenMM 8.4, NAGL, Kartograf, OpenFE, and PoseBusters probe..."
chmod 0755 "$BUILD_DIR" "$BUILD_DIR/mpl"
chmod -R a+rX "$SPEC_DIR"
PROBE_JSON="$BUILD_DIR/openfe_probe.json"
install -m 0666 /dev/null "$PROBE_JSON"
runuser -u "$DESKTOP_USER" -- env HOME=/home/"$DESKTOP_USER" MPLCONFIGDIR="$BUILD_DIR/mpl" \
  "$OPENFE_ENV/bin/python" -I -B "$SPEC_DIR/probe.py" "$PROBE_JSON"

echo "[5/5] Writing receipt $RECEIPT..."
conda_lock_sha256=$(sha256sum "$SPEC_DIR/conda-linux-64.lock" | awk '{print $1}')
pip_lock_sha256=$(sha256sum "$SPEC_DIR/pip-requirements.lock" | awk '{print $1}')

"$OPENFE_ENV/bin/python" -I -B - "$RECEIPT" "$PROBE_JSON" \
  "$conda_lock_sha256" "$pip_lock_sha256" "${entrypoints[@]}" <<'PY'
import json
import sys
from pathlib import Path

receipt_path = Path(sys.argv[1])
probe = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
conda_sha, pip_sha = sys.argv[3:5]
entrypoints = sorted(sys.argv[5:])

receipt = {
    "schema": "osworld-gpu-openfe-runtime-v1",
    "openfe_python": "/opt/osworld/eval-venvs/openfe/bin/python",
    "conda_lock_sha256": conda_sha,
    "pip_lock_sha256": pip_sha,
    "entrypoints": entrypoints,
    "versions": probe["scientific"],
}
receipt_path.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
print(receipt_path.read_text())
PY

chmod 0644 "$RECEIPT"
df -h /
echo "openfe runtime provision complete"
