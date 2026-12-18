#!/usr/bin/env bash
# Add the Gaussian Splat runtime (base 17) for task 3-037.
#
# Run as root on a GPU base-image builder started from base 16, never on a task VM:
#   provision_splat_runtime.sh SPEC LICHTFELD_ARCHIVE SUPERSPLAT_ARCHIVE
#
# SPEC is scripts/tools/splat_runtime. The two archives are the pinned HF release
# in SPEC/apps.json; fetch them on the builder from signed URLs so no HF
# credentials reach the machine. Installs, root-owned:
# - LichtFeld Studio 0.5.3 (portable r2 build) at /opt/lichtfeld-studio-0.5.3,
#   /usr/local/bin/lichtfeld-studio (NVIDIA offload) and a desktop entry;
# - SuperSplat 2.13.0 (static build) at /opt/supersplat-2.13.0,
#   /usr/local/bin/supersplat (serves it on 127.0.0.1:3038 and opens Chrome on
#   Vulkan ANGLE, the only path to the GPU on the desktop) and a desktop entry;
# - the splat renderer at /opt/osworld/splat-renderer: a PlayCanvas 2.23.0 bundle
#   that Playwright 1.55.1 drives in the system Chrome on Vulkan ANGLE, plus a
#   venv with numpy and Pillow from hash-locked wheels.
# A synthetic splat is rendered on the GPU as the desktop user. Progress goes to
# /var/log/osworld-splat-provision.log; the receipt is /opt/osworld/splat-runtime.json
# and the per-file manifest /opt/osworld/splat-runtime.manifest.json.
#
# Before imaging: `apt-get clean`, remove the builder's copies of these inputs and
# run provision_osworld_boot.sh finalize.
set -euo pipefail

SPEC=$(realpath "$1")
LF_ARCHIVE=$(realpath "$2")
SS_ARCHIVE=$(realpath "$3")
LF_NAME=lichtfeld-0.5.3-ubuntu22-l4-r2.tar.gz
SS_NAME=supersplat-2.13.0-dist.tar.gz
LF_ROOT=/opt/lichtfeld-studio-0.5.3
SS_ROOT=/opt/supersplat-2.13.0
ROOT=/opt/osworld/splat-renderer
RECEIPT=/opt/osworld/splat-runtime.json
MANIFEST=/opt/osworld/splat-runtime.manifest.json
BUILD=/tmp/splat-build
DESKTOP_USER=user
SOURCES="package.json package-lock.json app.js worker.mjs"

[ "$(id -u)" -eq 0 ] || { echo "run as root" >&2; exit 1; }
exec > >(tee -a /var/log/osworld-splat-provision.log) 2>&1
for name in $SOURCES requirements.txt apps.json smoke.py; do test -f "$SPEC/$name"; done
for path in "$LF_ROOT" "$SS_ROOT" "$ROOT" "$RECEIPT" "$MANIFEST" \
  /usr/local/bin/lichtfeld-studio /usr/local/bin/supersplat; do
  test ! -e "$path"
done
nvidia-smi -L
command -v node && command -v /opt/google/chrome/chrome
rm -rf "$BUILD" && mkdir -p "$BUILD/home"
export HOME="$BUILD/home" npm_config_cache="$BUILD/npm-cache"
export PIP_CACHE_DIR="$BUILD/pip-cache" PYTHONDONTWRITEBYTECODE=1

pin() {
  python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["files"][sys.argv[2]][sys.argv[3]])' \
    "$SPEC/apps.json" "$1" "$2"
}
safe_extract() {  # archive, target: regular files, directories and same-folder links
  python3 - "$1" <<'EOF'
import sys, tarfile
from pathlib import PurePosixPath
for m in tarfile.open(sys.argv[1]):
    path = PurePosixPath(m.name)
    ok = not path.is_absolute() and ".." not in path.parts
    if m.issym():
        ok = ok and "/" not in m.linkname and m.linkname not in ("", ".", "..")
    elif not (m.isfile() or m.isdir()):
        ok = False
    if not ok:
        sys.exit("unsafe archive member: " + m.name)
EOF
  install -d -m 755 "$2"
  tar -xzf "$1" -C "$2" --no-same-owner --no-same-permissions
}
for name in "$LF_NAME:$LF_ARCHIVE" "$SS_NAME:$SS_ARCHIVE"; do
  file=${name#*:}
  test "$(stat -c %s "$file")" = "$(pin "${name%%:*}" size_bytes)"
  echo "$(pin "${name%%:*}" sha256)  $file" | sha256sum -c -
done

# LichtFeld Studio: the archive is the application prefix (bin/, lib/, share/).
safe_extract "$LF_ARCHIVE" "$LF_ROOT"
python3 - "$SPEC/apps.json" "$LF_NAME" "$LF_ROOT" <<'EOF'
import hashlib, json, sys
from pathlib import Path
members = json.load(open(sys.argv[1]))["files"][sys.argv[2]]["members"]
for name, sha in members.items():
    assert hashlib.sha256((Path(sys.argv[3]) / name).read_bytes()).hexdigest() == sha, name
print("lichtfeld members:", sorted(members))
EOF
test -x "$LF_ROOT/bin/run_lichtfeld.sh"
missing=$(LD_LIBRARY_PATH="$LF_ROOT/lib" ldd "$LF_ROOT/bin/LichtFeld-Studio" | grep "not found" || true)
[ -z "$missing" ] || { echo "LichtFeld libraries missing: $missing" >&2; exit 1; }
cat > /usr/local/bin/lichtfeld-studio <<EOF
#!/bin/sh
# LichtFeld Studio 0.5.3 on the NVIDIA GPU (scripts/tools/provision_splat_runtime.sh).
export __NV_PRIME_RENDER_OFFLOAD=1 __GLX_VENDOR_LIBRARY_NAME=nvidia __VK_LAYER_NV_optimus=NVIDIA_only
exec $LF_ROOT/bin/run_lichtfeld.sh "\$@"
EOF

# SuperSplat: a static build, served locally; nothing loads from the internet.
safe_extract "$SS_ARCHIVE" "$SS_ROOT"
test -f "$SS_ROOT/dist/index.html"
cat > /usr/local/bin/supersplat <<EOF
#!/bin/bash
# SuperSplat 2.13.0 from $SS_ROOT/dist on 127.0.0.1:3038, in Chrome on the GPU
# (scripts/tools/provision_splat_runtime.sh).
set -euo pipefail
url=http://127.0.0.1:3038/
export XDG_RUNTIME_DIR=\${XDG_RUNTIME_DIR:-/run/user/\$(id -u)}
export DBUS_SESSION_BUS_ADDRESS=\${DBUS_SESSION_BUS_ADDRESS:-unix:path=\$XDG_RUNTIME_DIR/bus}
if ! curl -fs -o /dev/null "\$url"; then
  systemctl --user reset-failed supersplat-server 2>/dev/null || true
  systemd-run --user --quiet --unit=supersplat-server --collect \\
    /usr/bin/python3 -m http.server 3038 --bind 127.0.0.1 --directory $SS_ROOT/dist
  for _ in \$(seq 1 50); do curl -fs -o /dev/null "\$url" && break; sleep 0.2; done
fi
exec google-chrome --no-first-run --no-default-browser-check \\
  --use-angle=vulkan --enable-features=Vulkan --ignore-gpu-blocklist \\
  --user-data-dir="\$HOME/.config/supersplat-chrome" "\$@" "\$url"
EOF
chmod 0755 /usr/local/bin/lichtfeld-studio /usr/local/bin/supersplat
cat > /usr/share/applications/osworld-lichtfeld-studio.desktop <<EOF
[Desktop Entry]
Type=Application
Name=LichtFeld Studio
Comment=Gaussian Splat training and editing
Exec=/usr/local/bin/lichtfeld-studio
Icon=applications-graphics
Terminal=false
Categories=Graphics;3DGraphics;
EOF
cat > /usr/share/applications/osworld-supersplat.desktop <<EOF
[Desktop Entry]
Type=Application
Name=SuperSplat
Comment=Gaussian Splat editor (local)
Exec=/usr/local/bin/supersplat
Icon=google-chrome
Terminal=false
Categories=Graphics;3DGraphics;
EOF

# Splat renderer: npm ci checks every package against the lockfile's integrity.
install -d -m 755 "$ROOT"
for name in $SOURCES; do install -m 644 "$SPEC/$name" "$ROOT/$name"; done
(cd "$ROOT" && npm ci --no-audit --no-fund --ignore-scripts && npm run build && npm prune --omit=dev --no-audit --no-fund)
test -f "$ROOT/dist/app.js" && test ! -e "$ROOT/node_modules/esbuild"
python3 -m venv "$ROOT/venv"
"$ROOT/venv/bin/pip" install -q --no-compile --require-hashes --only-binary=:all: \
  -r "$SPEC/requirements.txt"
install -m 644 "$SPEC/requirements.txt" "$ROOT/requirements.txt"
install -m 644 "$SPEC/smoke.py" "$ROOT/smoke.py"
find "$SS_ROOT" "$ROOT" -name __pycache__ -type d -prune -exec rm -rf {} +
chown -R root:root "$LF_ROOT" "$SS_ROOT" "$ROOT"
chmod -R a+rX,go-w "$LF_ROOT" "$SS_ROOT" "$ROOT"

# GPU smoke as the desktop user, in a scratch directory.
SMOKE=$(mktemp -d /tmp/splat-smoke.XXXXXX)
chown "$DESKTOP_USER:$DESKTOP_USER" "$SMOKE"
smoke=$(sudo -u "$DESKTOP_USER" env HOME="$SMOKE" "$ROOT/venv/bin/python" -B "$ROOT/smoke.py" "$ROOT" "$SMOKE" | tail -1)
echo "smoke: $smoke"
rm -rf "$SMOKE"
served=$(timeout 20 python3 - "$SS_ROOT/dist" <<'EOF'
import functools, http.server, sys, threading, urllib.request
handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=sys.argv[1])
server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
threading.Thread(target=server.serve_forever, daemon=True).start()
body = urllib.request.urlopen("http://127.0.0.1:%d/" % server.server_port).read()
print("supersplat index bytes:", len(body))
server.shutdown()
EOF
)
echo "$served"

python3 - "$RECEIPT" "$MANIFEST" "$SPEC/apps.json" "$smoke" "$LF_ROOT" "$SS_ROOT" "$ROOT" <<'EOF'
import hashlib, json, subprocess, sys
from pathlib import Path
receipt_path, manifest_path, apps, smoke, *roots = sys.argv[1:]
sha = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()
manifest = {
    root: {p.relative_to(root).as_posix(): sha(p) for p in sorted(Path(root).rglob("*")) if p.is_file() and not p.is_symlink()}
    for root in roots
}
Path(manifest_path).write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n")
pins = json.load(open(apps))
renderer = json.load(open(Path(roots[2]) / "package-lock.json"))["packages"]
receipt = {
    "schema_version": 1,
    "apps_release": {k: pins[k] for k in ("repo_id", "path", "revision")},
    "lichtfeld": {"version": "0.5.3", "root": roots[0], "launcher": "/usr/local/bin/lichtfeld-studio",
                  "archive_sha256": pins["files"]["lichtfeld-0.5.3-ubuntu22-l4-r2.tar.gz"]["sha256"],
                  "executable_sha256": sha(Path(roots[0]) / "bin/LichtFeld-Studio")},
    "supersplat": {"version": "2.13.0", "root": roots[1], "launcher": "/usr/local/bin/supersplat",
                   "archive_sha256": pins["files"]["supersplat-2.13.0-dist.tar.gz"]["sha256"],
                   "index_sha256": sha(Path(roots[1]) / "dist/index.html")},
    "renderer": {"root": roots[2],
                 "playcanvas": renderer["node_modules/playcanvas"]["version"],
                 "playwright": renderer["node_modules/playwright"]["version"],
                 "node": subprocess.check_output(["node", "--version"], text=True).strip(),
                 "chrome": subprocess.check_output(["/opt/google/chrome/chrome", "--version"], text=True).strip(),
                 "python": subprocess.check_output([roots[2] + "/venv/bin/python", "-c",
                     "import sys, numpy, PIL; print(sys.version.split()[0], numpy.__version__, PIL.__version__)"], text=True).split(),
                 "app_bundle_sha256": sha(Path(roots[2]) / "dist/app.js"),
                 "worker_sha256": sha(Path(roots[2]) / "worker.mjs")},
    "launchers_sha256": {p: sha(p) for p in ("/usr/local/bin/lichtfeld-studio", "/usr/local/bin/supersplat")},
    "manifest": manifest_path,
    "manifest_sha256": sha(manifest_path),
    "manifest_files": {root: len(files) for root, files in manifest.items()},
    "smoke": json.loads(smoke),
}
Path(receipt_path).write_text(json.dumps(receipt, indent=2) + "\n")
print(json.dumps(receipt, indent=2))
EOF
chmod 0644 "$RECEIPT" "$MANIFEST"
rm -rf "$BUILD"
echo "splat runtime ready; receipt sha256: $(sha256sum "$RECEIPT" | cut -d' ' -f1)"
