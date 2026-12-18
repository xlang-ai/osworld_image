#!/usr/bin/env bash
# Add the OBS broadcast runtime (base 24) for tasks 3-050 and 3-062.
#
# Run as root on a base-image builder started from base 23, never on a task VM:
#   provision_obs_runtime.sh SPEC FRONTEND
#
# SPEC is scripts/tools/obs_runtime. FRONTEND is the repaired OBS frontend pinned
# in SPEC/obs.json; fetch it on the builder from a signed URL so no HF
# credentials reach the machine. Installs, root-owned:
# - OBS Studio 32.2.2 from Flathub, system-wide, at the pinned app and
#   org.freedesktop.Platform 25.08 commits, both masked against updates;
# - /opt/osworld/obs-32.2.2-a11y1/obs-app: a hard-link copy of the app's files
#   with only bin/obs replaced by the a11y1 frontend (fixes a Qt AT-SPI object
#   lifetime crash when the CUA reads and closes Edit Transform), plus the GPL
#   patch, build recipe and source pointer next to it;
# - /usr/local/bin/osworld-obs, which runs that overlay on the desktop user's
#   display and accessibility bus, and the OBS desktop entry pointing at it;
# - one venv per task under /opt/osworld/obs-venvs from hash-locked wheels;
# - wmctrl, xz-utils, tesseract-ocr, iptables and ufw where missing (the image's
#   ufw is already active; the tasks add their own rules).
# OBS is started once as the desktop user as a smoke test. Progress goes to
# /var/log/osworld-obs-provision.log; the receipt is /opt/osworld/obs-runtime.json.
#
# Before imaging: `apt-get clean`, remove the builder's copy of FRONTEND, stop
# docker and docker.socket, delete /var/lib/docker/engine-id and run
# provision_osworld_boot.sh finalize.
set -euo pipefail

SPEC=$(realpath "$1")
FRONTEND=$(realpath "$2")
ROOT=/opt/osworld/obs-32.2.2-a11y1
VENVS=/opt/osworld/obs-venvs
RECEIPT=/opt/osworld/obs-runtime.json
LAUNCHER=/usr/local/bin/osworld-obs
ENTRY=/usr/share/applications/com.obsproject.Studio.desktop
DESKTOP_USER=user
APT_PACKAGES="flatpak wmctrl xdotool xz-utils tesseract-ocr iptables ufw python3-venv curl ffmpeg"
BUILD=/tmp/obs-build

[ "$(id -u)" -eq 0 ] || { echo "run as root" >&2; exit 1; }
exec > >(tee -a /var/log/osworld-obs-provision.log) 2>&1
for name in obs.json osworld_obs.py obs-alignment-lifetime.patch build_frontend.sh \
  prepare_frontend.py requirements-3050-desktop.txt requirements-3050-companion.txt \
  requirements-3062-companion.txt; do
  test -f "$SPEC/$name"
done
for path in "$ROOT" "$VENVS" "$RECEIPT" "$LAUNCHER"; do test ! -e "$path"; done
rm -rf "$BUILD" && mkdir -p "$BUILD"
export HOME="$BUILD" PIP_CACHE_DIR="$BUILD/pip-cache" PYTHONDONTWRITEBYTECODE=1

pin() {
  python3 -c 'import functools, json, sys
d = json.load(open(sys.argv[1]))
print(functools.reduce(lambda v, k: v[k], sys.argv[2:], d))' "$SPEC/obs.json" "$@"
}
APP=$(pin app)
APP_COMMIT=$(pin app_commit)
RUNTIME=$(pin runtime)
RUNTIME_COMMIT=$(pin runtime_commit)
test "$(stat -c %s "$FRONTEND")" = "$(pin frontend bytes)"
echo "$(pin frontend sha256)  $FRONTEND" | sha256sum -c -

apt-get update -qq
# Only add what is missing; packages already in the image keep their versions.
# shellcheck disable=SC2086
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-upgrade $APT_PACKAGES

# OBS and its platform runtime, system-wide at the pinned commits.
flatpak remote-add --system --if-not-exists flathub "$(pin flathub)"
flatpak remote-modify --system --enable flathub
flatpak install -y --noninteractive --system flathub "$APP//stable"
flatpak update -y --noninteractive --system --commit="$APP_COMMIT" "$APP//stable"
flatpak update -y --noninteractive --system --commit="$RUNTIME_COMMIT" "$RUNTIME"
test "$(flatpak info --system --show-commit "$APP")" = "$APP_COMMIT"
test "$(flatpak info --system --show-runtime "$APP")" = "${RUNTIME#*/}" ||
  test "$(flatpak info --system --show-runtime "$APP")" = "$RUNTIME"
test "$(flatpak info --system --show-commit "$RUNTIME")" = "$RUNTIME_COMMIT"
flatpak mask --system "$APP"
flatpak mask --system "${RUNTIME%%/*}//${RUNTIME##*/}"

# Overlay: the pinned app's files with only bin/obs replaced. Hard links keep
# the deployment itself untouched (the mask keeps it from being updated).
DEPLOY=$(flatpak info --system --show-location "$APP")/files
install -d -m 0755 "$ROOT"
cp -al "$DEPLOY" "$ROOT/obs-app"
rm "$ROOT/obs-app/bin/obs"
install -m 0755 "$FRONTEND" "$ROOT/obs-app/bin/obs"
echo "$(pin frontend sha256)  $ROOT/obs-app/bin/obs" | sha256sum -c -
install -d -m 0755 "$ROOT/source"
for name in obs-alignment-lifetime.patch build_frontend.sh prepare_frontend.py; do
  install -m 0644 "$SPEC/$name" "$ROOT/source/$name"
done
cat > "$ROOT/source/README" <<EOF
OBS Studio 32.2.2 frontend with obs-alignment-lifetime.patch (GPL-2.0-or-later).
Original source: $(pin frontend source_url)
SHA-256: $(pin frontend source_sha256)
Built with build_frontend.sh in $(pin frontend build_sdk) at $(pin frontend build_sdk_commit).
Every other file in ../obs-app is the unmodified Flathub $APP at $APP_COMMIT.
EOF
install -m 0644 "$SPEC/osworld_obs.py" "$ROOT/osworld_obs.py"
cat > "$LAUNCHER" <<EOF
#!/bin/sh
exec /usr/bin/python3 -I $ROOT/osworld_obs.py "\$@"
EOF
chmod 0755 "$LAUNCHER"
# The Flatpak export would start the unpatched frontend; its entry is replaced.
rm -f /var/lib/flatpak/exports/share/applications/$APP.desktop
cat > "$ENTRY" <<EOF
[Desktop Entry]
Type=Application
Name=OBS Studio
Comment=Streaming and recording software
Exec=$LAUNCHER
Icon=$APP
Terminal=false
Categories=AudioVideo;Recorder;
StartupWMClass=$APP
EOF
chmod 0644 "$ENTRY"

# One venv per task, hash-locked wheels only.
for name in task3050-desktop task3050-companion task3062-companion; do
  python3 -m venv "$VENVS/$name"
  "$VENVS/$name/bin/pip" install -q --no-compile --require-hashes --only-binary=:all: \
    -r "$SPEC/$(pin venvs "$name")"
done
find "$VENVS" -name __pycache__ -type d -prune -exec rm -rf {} +
chown -R root:root "$ROOT" "$VENVS"
chmod -R a+rX,go-w "$ROOT" "$VENVS"

# Smoke: the desktop user starts the repaired OBS; its process must run the
# a11y1 frontend from the overlay.
as_user() {
  runuser -u $DESKTOP_USER -- env HOME=/home/$DESKTOP_USER DISPLAY=:0 \
    XAUTHORITY=/run/user/1000/gdm/Xauthority XDG_RUNTIME_DIR=/run/user/1000 \
    DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus "$@"
}
as_user setsid "$LAUNCHER" --disable-shutdown-check >"$BUILD/obs-smoke.log" 2>&1 &
pid=""
for _ in $(seq 1 90); do
  pid=$(pgrep -u $DESKTOP_USER -f '^/app/bin/obs' | head -1 || true)
  [ -n "$pid" ] && as_user xdotool search --onlyvisible --class obs >/dev/null 2>&1 && break
  sleep 2
done
[ -n "$pid" ] || { cat "$BUILD/obs-smoke.log"; echo "OBS did not start" >&2; exit 1; }
running=$(sha256sum "/proc/$pid/exe" | cut -d' ' -f1)
test "$running" = "$(pin frontend sha256)"
as_user xdotool search --onlyvisible --class obs >/dev/null
pkill -u $DESKTOP_USER -f '^/app/bin/obs' || true
sleep 3
rm -rf /home/$DESKTOP_USER/.var/app/$APP

python3 - "$RECEIPT" "$SPEC/obs.json" "$ROOT" "$VENVS" "$LAUNCHER" "$ENTRY" <<'EOF'
import hashlib, json, subprocess, sys
receipt, spec, root, venvs, launcher, entry = sys.argv[1:]
pins = json.load(open(spec))
sha = lambda p: hashlib.sha256(open(p, "rb").read()).hexdigest()
out = lambda *a: subprocess.check_output(a, text=True, stderr=subprocess.STDOUT).strip()
refs = [r for r in out("flatpak", "list", "--system", "--columns=ref").splitlines() if r]
freeze = {
    name: out(f"{venvs}/{name}/bin/pip", "freeze").splitlines() for name in pins["venvs"]
}
data = {
    "schema_version": 1,
    "obs_version": pins["obs_version"],
    "app": pins["app"],
    "app_commit": out("flatpak", "info", "--system", "--show-commit", pins["app"]),
    "runtime": pins["runtime"],
    "runtime_commit": out("flatpak", "info", "--system", "--show-commit", pins["runtime"]),
    "masked": out("flatpak", "mask", "--system").split(),
    "flatpak_refs": {r: out("flatpak", "info", "--system", "--show-commit", r) for r in refs},
    "frontend": pins["frontend"]["name"],
    "frontend_sha256": sha(f"{root}/obs-app/bin/obs"),
    "overlay": f"{root}/obs-app",
    "launcher": launcher,
    "launcher_sha256": sha(f"{root}/osworld_obs.py"),
    "desktop_entry": entry,
    "venvs": {name: f"{venvs}/{name}" for name in pins["venvs"]},
    "venv_freeze": freeze,
    "tesseract": out("tesseract", "--version").splitlines()[0],
    "smoke": "OBS started as the desktop user from the overlay with the a11y1 frontend",
}
open(receipt, "w").write(json.dumps(data, indent=2) + "\n")
print(json.dumps(data, indent=2))
EOF
chmod 0644 "$RECEIPT"
rm -rf "$BUILD"
echo "OBS runtime ready; receipt sha256: $(sha256sum "$RECEIPT" | cut -d' ' -f1)"
