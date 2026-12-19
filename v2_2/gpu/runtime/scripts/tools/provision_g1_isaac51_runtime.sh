#!/usr/bin/env bash
# Add the Isaac Sim 5.1 / Isaac Lab runtime for task 3-012 (base 19).
#
# Run as root on a GPU (L4) base-image builder started from base 18, never on a
# task VM:
#   provision_g1_isaac51_runtime.sh SPEC SMOKE_INPUT_ARCHIVE
#
# SPEC is scripts/tools/g1_isaac51_runtime. SMOKE_INPUT_ARCHIVE is task 3-012's
# public creator input (SPEC/smoke_input.json); fetch it on the builder from a
# signed URL. It is only used to prove G1 physics here and is not installed.
#
# Installs, root-owned and read-only, at /opt/osworld/g1-stairs-runtime-v1 (the
# root SPEC/runtime.json names; task 3-012 skips installation when its
# ready.json exists):
# - a uv-managed CPython 3.11 and a venv with exactly the 220 packages of
#   SPEC/requirements.lock (Isaac Sim 5.1.0.0, torch 2.7.0, ONNX Runtime,
#   MuJoCo, rsl-rl, ...), from PyPI and pypi.nvidia.com, `uv pip check` clean;
# - Isaac Lab at the pinned commit with SPEC/isaaclab_compat.patch (Starlette
#   aligned with Isaac Sim 5.1's FastAPI), isaaclab and isaaclab_assets as
#   editable installs, its task trainers and RL scripts removed, and the
#   headless Kit experience from SPEC/headless.kit.
# This sits beside the image's Isaac Sim 6.0.1 and its Isaac Lab and never
# touches them: no PATH or environment changes, no uv/pip cache, and Kit runs
# here only with a temporary portable root. The script checks that nothing in
# the Isaac 6.0.1 trees or the user's Omniverse caches changed.
# Progress goes to /var/log/osworld-g1-isaac51-provision.log; the receipt is
# /opt/osworld/g1-isaac51-runtime.json, the per-file manifest
# /opt/osworld/g1-isaac51-runtime.manifest.json.
#
# Before imaging: remove the builder's copy of the archive and run
# provision_osworld_boot.sh finalize.
set -euo pipefail

SPEC=$(realpath "$1")
ARCHIVE=$(realpath "$2")
DESKTOP_USER=user
UV=/home/user/.local/bin/uv
RECEIPT=/opt/osworld/g1-isaac51-runtime.json
MANIFEST=/opt/osworld/g1-isaac51-runtime.manifest.json
BUILD=/tmp/g1-isaac51-build
ISAAC6=(/home/user/.local/share/isaac-sim/6.0.1 /opt/osworld/isaaclab)
USER_CACHES=(/home/user/.cache/ov /home/user/.local/share/ov /home/user/.nvidia-omniverse
  /home/user/.cache/uv /home/user/.cache/pip)

[ "$(id -u)" -eq 0 ] || { echo "run as root" >&2; exit 1; }
exec > >(tee -a /var/log/osworld-g1-isaac51-provision.log) 2>&1
for name in requirements.lock isaaclab_compat.patch headless.kit runtime.json \
  runtime_guard.py runtime_smoke.py smoke_input.json; do
  test -f "$SPEC/$name"
done
spec() {
  python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))[sys.argv[2]])' "$SPEC/$1" "$2"
}
ROOT=$(spec runtime.json root)
for path in "$ROOT" "$RECEIPT" "$MANIFEST"; do test ! -e "$path"; done
test "$(sha256sum <"$SPEC/requirements.lock" | cut -d' ' -f1)" = "$(spec runtime.json dependency_lock_sha256)"
test "$(sha256sum <"$SPEC/isaaclab_compat.patch" | cut -d' ' -f1)" = "$(spec runtime.json isaaclab_compat_patch_sha256)"
test "$(stat -c %s "$ARCHIVE")" = "$(spec smoke_input.json size_bytes)"
echo "$(spec smoke_input.json sha256)  $ARCHIVE" | sha256sum -c -
nvidia-smi --query-gpu=name --format=csv,noheader | grep -qx "$(spec runtime.json expected_gpu)"
env | grep -iE '^(isaac|omni|pythonpath)' && { echo "unexpected global Isaac environment" >&2; exit 1; }
rm -rf "$BUILD" && mkdir -p "$BUILD"
touch "$BUILD/stamp"
sleep 1

# Runtime: the same steps as task 3-012's former per-run installer.
export UV_NO_CACHE=1 UV_PYTHON_INSTALL_DIR="$ROOT/python" OMNI_KIT_ACCEPT_EULA=YES
mkdir -p "$ROOT"
"$UV" venv --python "$(spec runtime.json python)" "$ROOT/venv"
PY="$ROOT/venv/bin/python"
"$UV" pip install --python "$PY" --no-deps setuptools==80.9.0 packaging==23.0 toml==0.10.2 wheel==0.45.1
"$UV" pip install --python "$PY" --no-build-isolation -r "$SPEC/requirements.lock" \
  --extra-index-url https://pypi.nvidia.com --index-strategy unsafe-best-match
COMMIT=$(spec runtime.json isaaclab_commit)
git init -q "$ROOT/IsaacLab"
git -C "$ROOT/IsaacLab" remote add origin https://github.com/isaac-sim/IsaacLab.git
git -C "$ROOT/IsaacLab" fetch -q --depth 1 origin "$COMMIT"
git -C "$ROOT/IsaacLab" checkout -q --detach FETCH_HEAD
test "$(git -C "$ROOT/IsaacLab" rev-parse HEAD)" = "$COMMIT"
git -C "$ROOT/IsaacLab" apply --check "$SPEC/isaaclab_compat.patch"
git -C "$ROOT/IsaacLab" apply "$SPEC/isaaclab_compat.patch"
"$UV" pip install --python "$PY" --no-build-isolation --constraint "$SPEC/requirements.lock" \
  -e "$ROOT/IsaacLab/source/isaaclab" -e "$ROOT/IsaacLab/source/isaaclab_assets"
"$UV" pip check --python "$PY"
# General simulation and robot assets stay; the task's trainers and rewards go.
rm -rf "$ROOT/IsaacLab/source/isaaclab_tasks" "$ROOT/IsaacLab/source/isaaclab_mimic" \
  "$ROOT/IsaacLab/scripts/reinforcement_learning" "$ROOT/IsaacLab/scripts/demos" \
  "$ROOT/IsaacLab/docs/source/overview/environments" "$ROOT/IsaacLab/.git"
# Kit's ${app} token may resolve to the process cwd when launched via pip;
# resolve it against this installation.
sed "s|\${app}|$ROOT/IsaacLab/apps|g" "$SPEC/headless.kit" \
  >"$ROOT/IsaacLab/apps/isaaclab.python.headless.kit"
"$UV" pip freeze --python "$PY" >"$ROOT/installed_packages.txt"
install -m 644 "$SPEC/requirements.lock" "$ROOT/requirements.lock"
python3 - "$ROOT" "$SPEC/runtime.json" <<'EOF'
import json, pathlib, sys
root, expected = pathlib.Path(sys.argv[1]), json.loads(pathlib.Path(sys.argv[2]).read_text())
keys = ("isaaclab_commit", "dependency_lock_sha256", "isaaclab_compat_patch_sha256")
(root / "ready.json").write_text(json.dumps({k: expected[k] for k in keys}) + "\n")
EOF
find "$ROOT" -name __pycache__ -type d -prune -exec rm -rf {} +
chown -R root:root "$ROOT"
chmod -R a+rX,a-w "$ROOT"
# Every pin, the Lab receipt and dependency consistency, as task 3-012 checks.
sudo -u "$DESKTOP_USER" env -i HOME=/home/user PATH=/usr/bin:/bin PYTHONDONTWRITEBYTECODE=1 UV_NO_CACHE=1 \
  "$PY" "$SPEC/runtime_guard.py" --runtime "$ROOT" --expected "$SPEC/runtime.json" \
  | python3 -c 'import json, sys; r = json.load(sys.stdin); print("runtime guard:", r["python"], len(r["packages"]), "packages", r["dependency_check"])'

# G1 physics smoke as the desktop user: the real robot, height rays and walking
# ONNX for 100 PhysX steps, with a temporary Kit portable root and input copy.
SMOKE=$(mktemp -d /tmp/g1-smoke.XXXXXX)
python3 - "$ARCHIVE" "$SMOKE/input" "$SPEC/smoke_input.json" <<'EOF'
import hashlib, json, pathlib, sys, tarfile
archive, root, spec = sys.argv[1], pathlib.Path(sys.argv[2]), json.load(open(sys.argv[3]))
members, seen = spec["members"], set()
root.mkdir()
with tarfile.open(archive) as bundle:
    for m in bundle:
        parts = pathlib.PurePosixPath(m.name).parts
        assert not m.name.startswith("/") and ".." not in parts, m.name
        if m.isdir():
            continue
        assert m.isfile() and m.name in members and m.name not in seen, m.name
        target = root.joinpath(*parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        data = bundle.extractfile(m).read()
        assert hashlib.sha256(data).hexdigest() == members[m.name], m.name
        target.write_bytes(data)
        seen.add(m.name)
assert seen == set(members), "smoke input is incomplete"
print("smoke input files:", len(seen))
EOF
printf '#!/bin/sh\nexport OMNI_KIT_ACCEPT_EULA=YES PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1\nexec %s "$@"\n' "$PY" \
  >"$SMOKE/input/python.sh"
chmod 755 "$SMOKE/input/python.sh"
mkdir "$SMOKE/kit" "$SMOKE/work"
chown -R "$DESKTOP_USER:$DESKTOP_USER" "$SMOKE"
# Kit appends to ~/.nvidia-omniverse/logs even with a portable root; restore it.
OMNI_HOME=/home/user/.nvidia-omniverse
[ ! -e "$OMNI_HOME" ] || cp -a "$OMNI_HOME" "$BUILD/nvidia-omniverse"
(cd "$SMOKE/work" && sudo -u "$DESKTOP_USER" env -i HOME=/home/user PATH=/usr/bin:/bin \
  OMP_NUM_THREADS=4 "$SMOKE/input/python.sh" "$SPEC/runtime_smoke.py" \
  --input "$SMOKE/input" --output "$SMOKE/physics.json" --kit-state "$SMOKE/kit")
smoke=$(python3 - "$SMOKE/physics.json" <<'EOF'
import json, sys
r = json.load(open(sys.argv[1]))
assert r.get("status") == "ready" and r.get("physics_steps") == 100, r
assert r.get("observation_shape") == [1, 475] and r.get("height_ray_shape") == [1, 187, 3], r
print(json.dumps({k: r[k] for k in ("status", "physics_steps", "observation_shape", "height_ray_shape")}))
EOF
)
echo "physics smoke: $smoke"
rm -rf "$SMOKE"
sleep 5
leftover=$(pgrep -u "$DESKTOP_USER" -af 'g1-smoke|omni.telemetry|kit/kit' || true)
[ -z "$leftover" ] || { echo "smoke left processes: $leftover" >&2; exit 1; }
rm -rf "$OMNI_HOME"
[ ! -e "$BUILD/nvidia-omniverse" ] || cp -a "$BUILD/nvidia-omniverse" "$OMNI_HOME"

# Isaac Sim 6.0.1, its Isaac Lab and the user's Omniverse/uv/pip caches are unchanged.
watched=()
for path in "${ISAAC6[@]}" "${USER_CACHES[@]}"; do if [ -e "$path" ]; then watched+=("$path"); fi; done
changed=$(find "${watched[@]}" -xdev -newer "$BUILD/stamp" -print | head -20)
[ -z "$changed" ] || { echo "Isaac 6.0.1 or user caches changed:" >&2; echo "$changed" >&2; exit 1; }
echo "isaac 6.0.1 trees and user caches: unchanged"

python3 - "$RECEIPT" "$MANIFEST" "$ROOT" "$SPEC" "$smoke" <<'EOF'
import hashlib, json, os, subprocess, sys
from pathlib import Path
receipt, manifest, root, spec, smoke = sys.argv[1:]
root, spec = Path(root), Path(spec)
def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()
files = {}
for current, dirs, names in os.walk(root):
    dirs.sort()
    for name in sorted(names):
        p = Path(current) / name
        if p.is_symlink():
            files[p.relative_to(root).as_posix()] = "link:" + os.readlink(p)
        elif p.is_file():
            files[p.relative_to(root).as_posix()] = sha(p)
Path(manifest).write_text(json.dumps(files, indent=0, sort_keys=True) + "\n")
expected = json.loads((spec / "runtime.json").read_text())
size = subprocess.check_output(["du", "-sb", str(root)], text=True).split()[0]
Path(receipt).write_text(json.dumps({
    "schema_version": 1,
    "task": "3-012",
    "root": str(root),
    "python": expected["python"],
    "isaaclab_commit": expected["isaaclab_commit"],
    "dependency_lock_sha256": expected["dependency_lock_sha256"],
    "isaaclab_compat_patch_sha256": expected["isaaclab_compat_patch_sha256"],
    "packages": expected["packages"],
    "installed_packages_sha256": sha(root / "installed_packages.txt"),
    "headless_kit_sha256": sha(root / "IsaacLab/apps/isaaclab.python.headless.kit"),
    "files": len(files),
    "manifest": manifest,
    "manifest_sha256": sha(manifest),
    "bytes": int(size),
    "physics_smoke": json.loads(smoke),
}, indent=2) + "\n")
print("receipt files:", len(files), "bytes:", size)
EOF
chmod 644 "$RECEIPT" "$MANIFEST"
sha256sum "$RECEIPT"
rm -rf "$BUILD"
df -h / | tail -1
