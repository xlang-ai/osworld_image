#!/usr/bin/env bash
# Add the racecar aerodynamics runtime (base 22) for task 3-023.
#
# Run as root on a base-image builder started from base 21, never on a task VM:
#   provision_racecar_runtime.sh SPEC URLS
#
# SPEC is runtime/tools/racecar_runtime. URLS is a JSON file mapping each
# archive in SPEC/runtime.json to a short-lived signed download URL, made on
# the host (the Hugging Face token never reaches the builder) and deleted
# after the downloads. Installs, root-owned and read-only, under the spec root:
# - wind_tunnel/app: the fixed Vehicle Wind Tunnel (OpenFOAM 5 runtime, case
#   templates, fixed CFD parts and its Tk GUI);
# - freecad/software/freecad: FreeCAD 1.1.0 (extracted official AppImage);
# - paraview/ParaView-5.13.3-MPI-Linux-Python3.10-x86_64: official ParaView;
# - python: a standalone CPython 3.12 with the pinned evaluation wheels;
# plus the Tk/Qt libraries the GUIs need. Every archive's size and SHA-256 is
# checked before extraction. As the desktop user with a temporary home, the
# smoke runs freecadcmd, pvpython, the OpenFOAM/MPI runtime and the
# evaluation imports, and opens the FreeCAD and wind-tunnel windows.
# Progress goes to /var/log/osworld-racecar-provision.log; the receipt is
# /opt/osworld/racecar-runtime.json, the per-file manifest
# /opt/osworld/racecar-runtime.manifest.json.
#
# Before imaging: `apt-get clean` and provision_osworld_boot.sh finalize.
set -euo pipefail

SPEC=$(realpath "$1")
URLS=$(realpath "$2")
RECEIPT=/opt/osworld/racecar-runtime.json
MANIFEST=/opt/osworld/racecar-runtime.manifest.json
BUILD=/tmp/racecar-build

[ "$(id -u)" -eq 0 ] || { echo "run as root" >&2; exit 1; }
exec > >(tee -a /var/log/osworld-racecar-provision.log) 2>&1
test -f "$SPEC/runtime.json" && test -f "$URLS"
read -r ROOT PYTHON_SERIES APT_PACKAGES < <(python3 - "$SPEC/runtime.json" <<'EOF'
import json, sys
r = json.load(open(sys.argv[1]))
print(r["root"], r["python"], " ".join(r["apt"]))
EOF
)
test ! -e "$ROOT" && test ! -e "$RECEIPT"
rm -rf "$BUILD" && mkdir -p "$BUILD/archives" "$BUILD/home" && mkdir -p "$ROOT"

apt-get update -qq
# shellcheck disable=SC2086
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq $APT_PACKAGES

# Download, check and extract each pinned archive into ROOT/<name>.
python3 - "$SPEC/runtime.json" "$URLS" "$BUILD/archives" "$ROOT" <<'EOF'
import hashlib, json, subprocess, sys
from pathlib import Path
spec, urls, work, root = json.load(open(sys.argv[1])), json.load(open(sys.argv[2])), Path(sys.argv[3]), Path(sys.argv[4])
for name, pin in spec["archives"].items():
    archive = work / (name + ".tar.gz")
    subprocess.run(["curl", "-fsS", "--retry", "5", "--retry-delay", "5", "-o", str(archive), urls[name]], check=True)
    digest = hashlib.sha256()
    with archive.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    assert archive.stat().st_size == pin["bytes"], name
    assert digest.hexdigest() == pin["sha256"], name
    members = subprocess.check_output(["tar", "-tzf", str(archive)], text=True).splitlines()
    assert all(m.split("/")[0] in pin["roots"] and ".." not in m.split("/") for m in members), name
    target = root / name
    target.mkdir()
    subprocess.run(["tar", "-xzf", str(archive), "-C", str(target), "--no-same-owner"], check=True)
    archive.unlink()
    print("extracted", name, len(members), "members", flush=True)
EOF
rm -f "$URLS"

APP="$ROOT/wind_tunnel/app"
FREECAD="$ROOT/freecad/software/freecad/AppRun"
PARAVIEW=$(echo "$ROOT"/paraview/ParaView-*/bin/paraview)
test -x "$FREECAD" && test -x "$PARAVIEW" && test -f "$APP/test_application.py"

# Standalone CPython for grading, with the pinned wheels and nothing else.
export UV_PYTHON_INSTALL_DIR="$BUILD/uv-python" UV_CACHE_DIR="$BUILD/uv-cache"
UV=$(command -v uv || echo /home/user/.local/bin/uv)
"$UV" python install "$PYTHON_SERIES"
SOURCES=("$UV_PYTHON_INSTALL_DIR"/cpython-"$PYTHON_SERIES".*-linux-x86_64-gnu)
test "${#SOURCES[@]}" -eq 1
cp -a "${SOURCES[0]}" "$ROOT/python"
test -e "$ROOT/python/bin/python" || ln -s "python$PYTHON_SERIES" "$ROOT/python/bin/python"
rm -f "$ROOT/python/lib/python$PYTHON_SERIES/EXTERNALLY-MANAGED"
python3 -c 'import json,sys;print("\n".join(json.load(open(sys.argv[1]))["requirements"]))' \
  "$SPEC/runtime.json" > "$BUILD/requirements.txt"
"$UV" pip install --python "$ROOT/python/bin/python" --no-compile --no-index \
  --find-links "$ROOT/eval_runtime/wheels" -r "$BUILD/requirements.txt"
rm -rf "$ROOT/eval_runtime"

find "$ROOT" -name __pycache__ -type d -prune -exec rm -rf {} +
chown -R root:root "$ROOT"
chmod -R a+rX,go-w "$ROOT"

# Smoke as the desktop user with a throwaway home.
chown user:user "$BUILD/home" && chmod 700 "$BUILD/home"
as_user() {
  runuser -u user -- env -i HOME="$BUILD/home" PATH=/usr/local/bin:/usr/bin:/bin \
    XDG_CONFIG_HOME="$BUILD/home/.config" XDG_DATA_HOME="$BUILD/home/.local/share" \
    XDG_CACHE_HOME="$BUILD/home/.cache" XDG_RUNTIME_DIR=/run/user/1000 LANG=C.UTF-8 \
    DISPLAY=:0 XAUTHORITY=/run/user/1000/gdm/Xauthority "$@"
}
cat > "$BUILD/home/probe.py" <<'EOF'
import FreeCAD
print("freecad", ".".join(FreeCAD.Version()[:3]))
EOF
chown user:user "$BUILD/home/probe.py"
freecad=$(as_user timeout 300 "$FREECAD" freecadcmd "$BUILD/home/probe.py" 2>/dev/null | grep '^freecad ' | tail -1)
echo "$freecad"
[ "$freecad" = "freecad 1.1.0" ]
paraview=$(as_user timeout 300 "$(dirname "$PARAVIEW")/pvpython" --version 2>&1 | tail -1)
echo "$paraview"
case "$paraview" in *5.13.3*) ;; *) exit 1 ;; esac
openfoam=$(as_user bash -c '. "$1/solver_env.sh" && simpleFoam -help >/dev/null && snappyHexMesh -help >/dev/null && mpirun -np 2 true && echo "$WM_PROJECT_VERSION $(mpirun --version | head -1)"' _ "$APP")
echo "openfoam: $openfoam"
case "$openfoam" in 5.0\ *) ;; *) exit 1 ;; esac
evaluation=$(as_user "$ROOT/python/bin/python" -I -c '
import json, networkx, numpy, rtree, scipy, shapely, trimesh
box = trimesh.creation.box((1, 2, 3))
assert abs(box.volume - 6) < 1e-9
print(json.dumps({m.__name__: m.__version__ for m in (numpy, scipy, shapely, trimesh, rtree, networkx)}))')
echo "evaluation: $evaluation"
wait_window() {
  for _ in $(seq 1 90); do
    window=$(as_user xdotool search --onlyvisible --name "$1" 2>/dev/null | head -1 || true)
    [ -n "$window" ] && return 0
    sleep 2
  done
  return 1
}
as_user "$FREECAD" >"$BUILD/freecad-gui.log" 2>&1 &
wait_window FreeCAD || { cat "$BUILD/freecad-gui.log"; echo "no FreeCAD window" >&2; exit 1; }
pkill -u user -f "$ROOT/freecad/" || true
as_user env MVRC_PARAVIEW="$PARAVIEW" /usr/bin/python3 "$APP/test_application.py" >"$BUILD/tunnel-gui.log" 2>&1 &
wait_window "Vehicle Wind Tunnel" || { cat "$BUILD/tunnel-gui.log"; echo "no wind-tunnel window" >&2; exit 1; }
pkill -u user -f "$APP/test_application.py" || true
sleep 3

python3 - "$ROOT" "$RECEIPT" "$MANIFEST" "$SPEC/runtime.json" "$freecad" "$paraview" "$openfoam" "$evaluation" "$APT_PACKAGES" <<'EOF'
import hashlib, json, subprocess, sys
from pathlib import Path
root, receipt, manifest, spec, freecad, paraview, openfoam, evaluation, packages = sys.argv[1:]
def sha(p):
    digest = hashlib.sha256()
    with open(p, "rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()
files = {
    p.relative_to(root).as_posix(): sha(p)
    for p in sorted(Path(root).rglob("*"))
    if p.is_file() and not p.is_symlink()
}
Path(manifest).write_text(json.dumps(files, indent=1, sort_keys=True) + "\n")
value = {
    "schema_version": 1,
    **json.loads(Path(spec).read_text()),
    "freecad": root + "/freecad/software/freecad/AppRun",
    "paraview": str(next(Path(root).glob("paraview/ParaView-*/bin/paraview"))),
    "wind_tunnel": root + "/wind_tunnel/app",
    "evaluation_python": root + "/python/bin/python",
    "apt": {
        p: subprocess.check_output(["dpkg-query", "-W", "-f=${Version}", p], text=True)
        for p in packages.split()
    },
    "manifest": manifest,
    "manifest_sha256": sha(manifest),
    "manifest_files": len(files),
    "smoke": {
        "freecadcmd": freecad,
        "pvpython": paraview,
        "openfoam_mpi": openfoam,
        "evaluation_packages": json.loads(evaluation),
        "freecad_window": True,
        "wind_tunnel_window": True,
    },
}
Path(receipt).write_text(json.dumps(value, indent=2) + "\n")
print(json.dumps(value, indent=2))
EOF
chmod 0644 "$RECEIPT" "$MANIFEST"
rm -rf "$BUILD"
echo "racecar runtime ready; receipt sha256: $(sha256sum "$RECEIPT" | cut -d' ' -f1)"
