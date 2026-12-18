#!/usr/bin/env bash
# Add the KNOSSOS 5.1 runtime (base 18) for task 3-052.
#
# Run as root on a base-image builder started from base 17, never on a task VM:
#   provision_knossos_runtime.sh SPEC RUNTIME_ARCHIVE
#
# SPEC is runtime/tools/knossos_runtime. RUNTIME_ARCHIVE is the pinned HF archive
# in SPEC/runtime.json; fetch it on the builder from a signed URL so no HF
# credentials reach the machine. Installs, root-owned:
# - the KNOSSOS 5.1 runtime at /opt/osworld/knossos-5.1 (KNOSSOS/ with its Qt
#   libraries and Python 2.7), exactly the registered members, each size and
#   SHA-256 checked, so task 3-052 can check it against its own pins. The
#   archive's own xvfb/Xvfb needs glibc 2.38 and is checked but not installed;
# - the system libraries its Qt needs and xvfb (SPEC/apt-packages.txt, missing
#   ones only);
# - the evaluator venv /opt/osworld/eval-venvs/knossos on the image's standalone
#   CPython 3.12, from hash-locked wheels;
# - /opt/osworld/knossos-frame-cap.so, an LD_PRELOAD shim built from
#   SPEC/knossos_frame_cap.c. KNOSSOS repaints every viewport each 10 ms while
#   focused; on software GL that starves its event loop and one accessibility
#   snapshot of its window takes 40-80 s. The shim raises only that interval
#   (default 40 ms, KNOSSOS_FRAME_INTERVAL_MS) and brings it under a second.
# KNOSSOS is started on the system Xvfb as the desktop user, with the shim. Progress goes to
# /var/log/osworld-knossos-provision.log; the receipt is
# /opt/osworld/knossos-runtime.json.
#
# Before imaging: `apt-get clean`, remove the builder's copy of the archive and
# run provision_osworld_boot.sh finalize.
set -euo pipefail

SPEC=$(realpath "$1")
ARCHIVE=$(realpath "$2")
ROOT=/opt/osworld/knossos-5.1
VENV=/opt/osworld/eval-venvs/knossos
SHIM=/opt/osworld/knossos-frame-cap.so
BASE_VENV=/opt/osworld/eval-venvs/dreamsim
RECEIPT=/opt/osworld/knossos-runtime.json
DESKTOP_USER=user
BUILD=/tmp/knossos-build

[ "$(id -u)" -eq 0 ] || { echo "run as root" >&2; exit 1; }
exec > >(tee -a /var/log/osworld-knossos-provision.log) 2>&1
for name in runtime.json requirements.txt apt-packages.txt knossos_frame_cap.c knossos_frame_cap.map; do
  test -f "$SPEC/$name"
done
for path in "$ROOT" "$VENV" "$SHIM" "$RECEIPT"; do test ! -e "$path"; done
rm -rf "$BUILD" && mkdir -p "$BUILD/home"
export HOME="$BUILD/home" PIP_CACHE_DIR="$BUILD/pip-cache" PYTHONDONTWRITEBYTECODE=1

pin() {
  python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))[sys.argv[2]])' \
    "$SPEC/runtime.json" "$1"
}
test "$(stat -c %s "$ARCHIVE")" = "$(pin size_bytes)"
echo "$(pin sha256)  $ARCHIVE" | sha256sum -c -

# System libraries: install only what is missing, never upgrade base packages.
missing=$(grep -v '^#' "$SPEC/apt-packages.txt" | while read -r pkg; do
  [ -n "$pkg" ] || continue
  dpkg-query -W -f='${Status}' "$pkg" 2>/dev/null | grep -q "install ok installed" || echo "$pkg"
done)
echo "missing system packages: ${missing:-none}"
if [ -n "$missing" ]; then
  apt-get update -qq
  # shellcheck disable=SC2086
  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends $missing
fi

# Runtime: exactly the registered members below the archive's runtime/ folder.
python3 - "$ARCHIVE" "$ROOT" "$SPEC/runtime.json" <<'EOF'
import hashlib, json, os, pathlib, sys, tarfile
archive, root, spec = sys.argv[1], pathlib.Path(sys.argv[2]), json.load(open(sys.argv[3]))
members, executables = spec["members"], set(spec["executables"])
excluded = set(spec.get("excluded", {}))
root.mkdir(parents=True)
seen = set()
with tarfile.open(archive, "r:gz") as bundle:
    for member in bundle:
        parts = pathlib.PurePosixPath(member.name).parts
        assert parts and parts[0] == "runtime" and member.isfile(), member.name
        name = "/".join(parts[1:])
        entry = members.get(name)
        assert entry and name not in seen and member.size == entry["bytes"], name
        assert not {".", ".."} & set(parts) and "\\" not in name, name
        digest = hashlib.sha256()
        with bundle.extractfile(member) as src:
            if name in excluded:
                for chunk in iter(lambda: src.read(1 << 20), b""):
                    digest.update(chunk)
            else:
                target = root.joinpath(*parts[1:])
                target.parent.mkdir(parents=True, exist_ok=True)
                with open(target, "xb") as dst:
                    for chunk in iter(lambda: src.read(1 << 20), b""):
                        digest.update(chunk)
                        dst.write(chunk)
                os.chmod(target, 0o755 if name in executables else 0o644)
        assert digest.hexdigest() == entry["sha256"], name
        seen.add(name)
assert seen == set(members), "runtime archive is incomplete"
print("runtime members:", len(seen), "installed:", len(seen - excluded))
EOF
find "$ROOT" -type d -exec chmod 755 {} +
chown -R root:root "$ROOT"
for binary in "$ROOT/KNOSSOS/knossos" "$ROOT/KNOSSOS/plugins/platforms/libqxcb.so"; do
  gone=$(LD_LIBRARY_PATH="$ROOT/KNOSSOS/lib" ldd "$binary" | grep "not found" || true)
  [ -z "$gone" ] || { echo "KNOSSOS libraries missing for $binary: $gone" >&2; exit 1; }
done

# Frame-rate shim, built against the runtime's own Qt.
gcc -O2 -shared -fPIC -Wl,--version-script="$SPEC/knossos_frame_cap.map" \
  -o "$SHIM" "$SPEC/knossos_frame_cap.c" -ldl
nm -D --defined-only "$SHIM" | grep ' _ZN6QTimer5startEi@@Qt_5$' >/dev/null
chown root:root "$SHIM" && chmod 644 "$SHIM"

# Evaluator venv on the image's standalone CPython 3.12.
BASE_PY=$("$BASE_VENV/bin/python" -c 'import sys; print(sys._base_executable)')
"$BASE_PY" -m venv "$VENV"
"$VENV/bin/pip" install -q --no-compile --require-hashes --only-binary=:all: \
  -r "$SPEC/requirements.txt"
install -m 644 "$SPEC/requirements.txt" "$VENV/requirements.txt"
"$VENV/bin/python" -B -c 'import numpy, scipy, PIL, defusedxml; print("eval venv:", numpy.__version__, scipy.__version__, PIL.__version__)'
find "$VENV" -name __pycache__ -type d -prune -exec rm -rf {} +
chown -R root:root "$VENV"
chmod -R a+rX,go-w "$VENV"

# Smoke: KNOSSOS stays up on the bundled Xvfb as the desktop user.
SMOKE=$(mktemp -d /tmp/knossos-smoke.XXXXXX)
chown "$DESKTOP_USER:$DESKTOP_USER" "$SMOKE"
smoke=$(sudo -u "$DESKTOP_USER" env -i HOME="$SMOKE" PATH=/usr/bin:/bin ROOT="$ROOT" SHIM="$SHIM" SMOKE="$SMOKE" bash -c '
  set -u
  /usr/bin/Xvfb :97 -screen 0 1280x800x24 -nolisten tcp >"$SMOKE/xvfb.log" 2>&1 &
  xvfb=$!
  sleep 2
  cd "$ROOT/KNOSSOS"
  DISPLAY=:97 QT_QPA_PLATFORM=xcb LD_LIBRARY_PATH="$ROOT/KNOSSOS/lib" \
    PYTHONHOME="$ROOT/KNOSSOS/python" LD_PRELOAD="$SHIM" ./knossos >"$SMOKE/knossos.log" 2>&1 &
  app=$!
  sleep 15
  if kill -0 "$app" 2>/dev/null; then echo "knossos alive after 15 s"; status=0
  else echo "knossos exited early"; tail -20 "$SMOKE/knossos.log"; status=1; fi
  kill "$app" "$xvfb" 2>/dev/null; wait 2>/dev/null
  exit $status
') || { echo "smoke failed: $smoke" >&2; exit 1; }
echo "smoke: $smoke"
rm -rf "$SMOKE"

python3 - "$RECEIPT" "$SPEC" "$ROOT" "$VENV" "$smoke" "$SHIM" <<'EOF'
import hashlib, json, subprocess, sys
from pathlib import Path
receipt, spec_dir, root, venv, smoke, shim = sys.argv[1:]
spec = json.loads((Path(spec_dir) / "runtime.json").read_text())
sha = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()
files = {p.relative_to(root).as_posix(): sha(p) for p in sorted(Path(root).rglob("*")) if p.is_file()}
excluded = set(spec.get("excluded", {}))
assert files == {n: e["sha256"] for n, e in spec["members"].items() if n not in excluded}
packages = [line.strip() for line in (Path(spec_dir) / "apt-packages.txt").read_text().splitlines() if line.strip() and not line.startswith("#")]
versions = subprocess.run(["dpkg-query", "-W", "-f=${Package}=${Version}\n", *packages], capture_output=True, text=True, check=True).stdout.split()
freeze = subprocess.run([venv + "/bin/pip", "freeze", "--all"], capture_output=True, text=True, check=True).stdout.split()
Path(receipt).write_text(json.dumps({
    "schema_version": 1,
    "knossos": spec["knossos"],
    "runtime_release": {k: spec[k] for k in ("repo_id", "path", "revision", "sha256")},
    "root": root,
    "runtime_files": len(files),
    "runtime_excluded": spec.get("excluded", {}),
    "xvfb": subprocess.check_output(["dpkg-query", "-W", "-f=${Version}", "xvfb"], text=True),
    "runtime_files_sha256": hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest(),
    "frame_cap_shim": shim,
    "frame_cap_shim_sha256": sha(shim),
    "frame_cap_source_sha256": sha(Path(spec_dir) / "knossos_frame_cap.c"),
    "frame_cap_default_ms": 40,
    "eval_venv": venv,
    "eval_python": subprocess.check_output([venv + "/bin/python", "--version"], text=True).strip(),
    "eval_packages": freeze,
    "system_packages": versions,
    "smoke": smoke,
}, indent=2) + "\n")
print("receipt files:", len(files))
EOF
chmod 644 "$RECEIPT"
sha256sum "$RECEIPT"
rm -rf "$BUILD"
