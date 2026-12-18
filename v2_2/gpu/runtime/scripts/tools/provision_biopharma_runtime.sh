#!/usr/bin/env bash
# Provision the shared BioPharma structural-biology & drug-discovery GPU runtime.
#
# Run as root on a clean builder VM started from Base35 (ami-094269056664342b5),
# never on a task VM:
#   sudo scripts/tools/provision_biopharma_runtime.sh
#
# Installs pinned Ubuntu 22.04 desktop molecular apps (PyMOL, Avogadro2,
# OpenBabel), pinned Flathub Coot (io.github.pemsley.coot, masked against
# updates), hash-locked Creator and isolated root-owned Evaluator scientific
# environments (CUDA OpenMM 8.2, AmberTools 26, RDKit, Gemmi, Servalcat,
# PoseBusters, spyrmsd, AutoDock Vina, Meeko, MDTraj), verifies CUDA + X11
# synthetic probes, and writes /opt/osworld/biopharma-runtime.json.
set -euo pipefail

[ "$(id -u)" -eq 0 ] || { echo "run as root" >&2; exit 1; }

SPEC_DIR=$(cd -- "$(dirname -- "$0")/biopharma_runtime" && pwd)
RECEIPT=/opt/osworld/biopharma-runtime.json
CREATOR_ENV=/opt/osworld/biopharma-runtime/env
EVAL_ENV=/opt/osworld/eval-venvs/biopharma
DESKTOP_USER=user

PYMOL_VERSION=2.5.0+dfsg-1build1
AVOGADRO_VERSION=1.95.1-2
OPENBABEL_VERSION=3.1.1+dfsg-6ubuntu5

COOT_APP=io.github.pemsley.coot
COOT_COMMIT=e002089e5def7a05f627daa9649c8f93c5bc4f7ff760c4b227af5c5acbe26e2f

MICROMAMBA_URL=https://github.com/mamba-org/micromamba-releases/releases/download/2.0.5-0/micromamba-linux-64
MICROMAMBA_SHA256=cdf5a2e18d213617b6c5c32d8763b4e8fc05f8173b4f4017997683cb984357eb

exec > >(tee -a /var/log/osworld-biopharma-provision.log) 2>&1
test ! -e "$RECEIPT" || { echo "$RECEIPT already exists" >&2; exit 1; }

BUILD_DIR=$(mktemp -d /tmp/osworld-biopharma-build.XXXXXX)
cleanup() {
  if [ -f "$BUILD_DIR/sources.list.bak" ]; then
    mv "$BUILD_DIR/sources.list.bak" /etc/apt/sources.list
  fi
  rm -rf "$BUILD_DIR"
}
trap cleanup EXIT

echo "[1/6] Installing pinned Ubuntu 22.04 3D molecular GUI apps..."
cp /etc/apt/sources.list "$BUILD_DIR/sources.list.bak"
sed -i 's|http://hk.archive.ubuntu.com/ubuntu|http://archive.ubuntu.com/ubuntu|g' /etc/apt/sources.list
apt-get -o Acquire::Retries=5 update -qq
DEBIAN_FRONTEND=noninteractive apt-get -o Acquire::Retries=5 install -y --no-install-recommends \
  "pymol=$PYMOL_VERSION" \
  "avogadro=$AVOGADRO_VERSION" \
  "openbabel=$OPENBABEL_VERSION"
mv "$BUILD_DIR/sources.list.bak" /etc/apt/sources.list
apt-mark hold pymol avogadro openbabel
rm -rf /var/lib/apt/lists/*

echo "[2/6] Installing pinned Flathub Coot ($COOT_APP @ $COOT_COMMIT)..."
flatpak remote-modify --enable flathub
flatpak install -y --noninteractive --system flathub "$COOT_APP//stable"
installed_coot=$(flatpak info --system --show-commit "$COOT_APP")
if [ "$installed_coot" != "$COOT_COMMIT" ]; then
  flatpak update -y --noninteractive --system --commit="$COOT_COMMIT" "$COOT_APP//stable"
  installed_coot=$(flatpak info --system --show-commit "$COOT_APP")
fi
[ "$installed_coot" = "$COOT_COMMIT" ] || { echo "Unexpected Coot commit: $installed_coot" >&2; exit 1; }
coot_runtime=$(flatpak info --system --show-runtime "$COOT_APP")
coot_runtime_mask="${coot_runtime%%/*}//${coot_runtime##*/}"
coot_runtime_commit=$(flatpak info --system --show-commit "$coot_runtime")
flatpak mask --system "$COOT_APP"
flatpak mask --system "$coot_runtime_mask"
flatpak override --system --filesystem=home "$COOT_APP"
cat > /usr/local/bin/coot <<EOF
#!/bin/sh
exec /usr/bin/flatpak run $COOT_APP "\$@"
EOF
chmod 0755 /usr/local/bin/coot

echo "[3/6] Fetching hash-verified micromamba 2.0.5-0..."
curl -fsSL -o "$BUILD_DIR/micromamba" "$MICROMAMBA_URL"
echo "$MICROMAMBA_SHA256  $BUILD_DIR/micromamba" | sha256sum -c -
chmod 0755 "$BUILD_DIR/micromamba"

export MAMBA_ROOT_PREFIX="$BUILD_DIR/mamba-root"
mkdir -p /opt/osworld/biopharma-runtime /opt/osworld/eval-venvs "$BUILD_DIR/wheels"

echo "[4/6] Building Creator & isolated Evaluator environments from hash-locked manifests..."
"$BUILD_DIR/micromamba" create -y -p "$CREATOR_ENV" \
  --file "$SPEC_DIR/conda-linux-64.lock" </dev/null

"$CREATOR_ENV/bin/pip" download --no-deps --require-hashes \
  --dest "$BUILD_DIR/wheels" -r "$SPEC_DIR/pip-requirements.lock"
"$CREATOR_ENV/bin/pip" install --no-deps --no-index --no-build-isolation --require-hashes \
  --find-links "$BUILD_DIR/wheels" -r "$SPEC_DIR/pip-requirements.lock"

"$BUILD_DIR/micromamba" create -y -p "$EVAL_ENV" \
  --file "$SPEC_DIR/conda-linux-64.lock" </dev/null
"$EVAL_ENV/bin/pip" install --no-deps --no-index --no-build-isolation --require-hashes \
  --find-links "$BUILD_DIR/wheels" -r "$SPEC_DIR/pip-requirements.lock"

echo "[5/6] Installing AMBERHOME-aware CLI entrypoints and setting root-only write permissions..."
entrypoints=()
for tool in biopharma-python vina servalcat gemmi antechamber tleap parmchk2 sqm cpptraj pdbfixer bust mk_prepare_ligand.py mk_prepare_receptor.py; do
  target="$tool"
  [ "$tool" = "biopharma-python" ] && target="python"
  if [ -x "$CREATOR_ENV/bin/$target" ]; then
    cat > "/usr/local/bin/$tool" <<EOF
#!/bin/sh
export AMBERHOME=$CREATOR_ENV
export PATH=$CREATOR_ENV/bin:\$PATH
exec $CREATOR_ENV/bin/$target "\$@"
EOF
    chmod 0755 "/usr/local/bin/$tool"
    entrypoints+=("/usr/local/bin/$tool")
  fi
done
entrypoints+=("/usr/local/bin/coot" "/usr/bin/pymol" "/usr/bin/avogadro2")

chown -R root:root /opt/osworld/biopharma-runtime "$EVAL_ENV"
chmod -R a+rX,go-w /opt/osworld/biopharma-runtime "$EVAL_ENV"

echo "[6/6] Running synthetic CUDA OpenMM, AmberTools, Servalcat, PoseBusters, and X11 GUI probes..."
chmod 0755 "$BUILD_DIR"
chmod -R a+rX "$SPEC_DIR"
PROBE_JSON="$BUILD_DIR/eval_probe.json"
install -m 0666 /dev/null "$PROBE_JSON"
runuser -u "$DESKTOP_USER" -- env HOME=/home/"$DESKTOP_USER" XDG_RUNTIME_DIR=/run/user/1000 \
  DISPLAY=:0 XAUTHORITY=/run/user/1000/gdm/Xauthority \
  "$EVAL_ENV/bin/python" -I -B "$SPEC_DIR/probe.py" all "$PROBE_JSON"
runuser -u "$DESKTOP_USER" -- env HOME=/home/"$DESKTOP_USER" \
  "$CREATOR_ENV/bin/python" -I -B "$SPEC_DIR/probe.py" scientific >/dev/null
rm -rf /home/"$DESKTOP_USER"/.var/app/"$COOT_APP" /home/"$DESKTOP_USER"/.pymol* /home/"$DESKTOP_USER"/.config/OpenScience*

conda_lock_sha256=$(sha256sum "$SPEC_DIR/conda-linux-64.lock" | awk '{print $1}')
pip_lock_sha256=$(sha256sum "$SPEC_DIR/pip-requirements.lock" | awk '{print $1}')

"$EVAL_ENV/bin/python" -I -B - "$RECEIPT" "$PROBE_JSON" "$PYMOL_VERSION" "$AVOGADRO_VERSION" \
  "$OPENBABEL_VERSION" "$COOT_APP" "$COOT_COMMIT" "$coot_runtime" "$coot_runtime_commit" \
  "$conda_lock_sha256" "$pip_lock_sha256" "${entrypoints[@]}" <<'PY'
import json
import sys
from pathlib import Path

receipt_path = Path(sys.argv[1])
probe = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
pymol_pkg, avogadro_pkg, obabel_pkg = sys.argv[3:6]
coot_app, coot_commit, coot_rt, coot_rt_commit = sys.argv[6:10]
conda_sha, pip_sha = sys.argv[10:12]
entrypoints = sorted(sys.argv[12:])

receipt = {
    "schema": "osworld-gpu-biopharma-runtime-v1",
    "creator_python": "/opt/osworld/biopharma-runtime/env/bin/python",
    "eval_python": "/opt/osworld/eval-venvs/biopharma/bin/python",
    "conda_lock_sha256": conda_sha,
    "pip_lock_sha256": pip_sha,
    "apt_packages": {
        "pymol": pymol_pkg,
        "avogadro": avogadro_pkg,
        "openbabel": obabel_pkg,
    },
    "coot_flatpak": {
        "app_id": coot_app,
        "commit": coot_commit,
        "runtime": coot_rt,
        "runtime_commit": coot_rt_commit,
        "launcher": "/usr/local/bin/coot",
        "filesystem": "home",
    },
    "entrypoints": entrypoints,
    "versions": probe["scientific"],
    "desktop_apps": probe["desktop_apps"],
}
receipt_path.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n")
print(receipt_path.read_text())
PY

chmod 0644 "$RECEIPT"
df -h /
echo "biopharma runtime provision complete"
