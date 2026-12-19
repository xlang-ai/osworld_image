#!/usr/bin/env bash
# Add the MuseScore Studio 4.7.5 runtime (base 21) for task 3-048.
#
# Run as root on a base-image builder started from base 20, never on a task VM:
#   provision_musescore_runtime.sh SPEC
#
# SPEC is scripts/tools/musescore_runtime. Installs, root-owned and read-only:
# - the official MuseScore Studio 4.7.5 AppImage (size and SHA-256 pinned in
#   SPEC/runtime.json), extracted without FUSE to /opt/osworld/musescore-4.7.5;
# - /usr/local/bin/mscore4 (a link to its AppRun) and a desktop entry;
# - libxcb-cursor0, the one Qt xcb library base 20 lacks.
# As the desktop user with a temporary home, MuseScore converts
# SPEC/smoke.musicxml to a native .mscz and opens a window on the
# desktop. No MuseScore settings or caches are left in /home/user.
# Progress goes to /var/log/osworld-musescore-provision.log; the receipt is
# /opt/osworld/musescore-runtime.json, the per-file manifest
# /opt/osworld/musescore-runtime.manifest.json.
#
# Before imaging: `apt-get clean` and provision_osworld_boot.sh finalize.
set -euo pipefail

SPEC=$(realpath "$1")
RECEIPT=/opt/osworld/musescore-runtime.json
MANIFEST=/opt/osworld/musescore-runtime.manifest.json
DESKTOP_ENTRY=/usr/share/applications/mscore4.desktop
BUILD=/tmp/musescore-build

[ "$(id -u)" -eq 0 ] || { echo "run as root" >&2; exit 1; }
exec > >(tee -a /var/log/osworld-musescore-provision.log) 2>&1
for name in runtime.json smoke.musicxml; do test -f "$SPEC/$name"; done
read -r VERSION URL BYTES SHA256 ROOT LAUNCHER APT_PACKAGES < <(python3 - "$SPEC/runtime.json" <<'EOF'
import json, sys
r = json.load(open(sys.argv[1]))
print(r["version"], r["url"], r["bytes"], r["sha256"], r["root"], r["launcher"], " ".join(r["apt"]))
EOF
)
test ! -e "$ROOT" && test ! -e "$RECEIPT" && test ! -e "$LAUNCHER" && test ! -e "$DESKTOP_ENTRY"
rm -rf "$BUILD" && mkdir -p "$BUILD"

apt-get update -qq
# shellcheck disable=SC2086
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq $APT_PACKAGES

# The pinned AppImage, extracted without FUSE.
curl -fsSL "$URL" -o "$BUILD/MuseScore.AppImage"
test "$(stat -c %s "$BUILD/MuseScore.AppImage")" = "$BYTES"
echo "$SHA256  $BUILD/MuseScore.AppImage" | sha256sum -c -
chmod 0755 "$BUILD/MuseScore.AppImage"
(cd "$BUILD" && ./MuseScore.AppImage --appimage-extract >/dev/null)
mv "$BUILD/squashfs-root" "$ROOT"
chown -R root:root "$ROOT"
chmod -R a+rX,go-w "$ROOT"
ln -s "$ROOT/AppRun" "$LAUNCHER"
cat > "$DESKTOP_ENTRY" <<EOF
[Desktop Entry]
Type=Application
Version=1.0
Name=MuseScore Studio $VERSION
GenericName=Music notation
Icon=$ROOT/mscore4portable.png
Exec=$LAUNCHER %U
Terminal=false
MimeType=application/x-musescore;application/x-musescore+xml;application/vnd.recordare.musicxml;application/vnd.recordare.musicxml+xml;audio/midi;
Categories=AudioVideo;Audio;Graphics;Publishing;Midi;Music;Qt;
EOF
chmod 0644 "$DESKTOP_ENTRY"

# Smoke as the desktop user, with a throwaway home: version, a MusicXML ->
# .mscz conversion, and a window on the desktop. MuseScore always loads Qt's
# xcb platform, so even the command-line steps need the desktop's display.
# MuseScore also creates ~/Documents/MuseScore4 from the user's real home.
test ! -e /home/user/Documents/MuseScore4
install -d -o user -g user -m 700 "$BUILD/home" "$BUILD/smoke"
install -o user -g user -m 644 "$SPEC/smoke.musicxml" "$BUILD/smoke/smoke.musicxml"
as_user() {
  runuser -u user -- env -i HOME="$BUILD/home" PATH=/usr/local/bin:/usr/bin:/bin \
    XDG_CONFIG_HOME="$BUILD/home/.config" XDG_DATA_HOME="$BUILD/home/.local/share" \
    XDG_CACHE_HOME="$BUILD/home/.cache" XDG_RUNTIME_DIR=/run/user/1000 LANG=C.UTF-8 \
    DISPLAY=:0 XAUTHORITY=/run/user/1000/gdm/Xauthority "$@"
}
reported=$(as_user timeout 120 "$LAUNCHER" --version 2>/dev/null | tail -1)
echo "version: $reported"
[ "$reported" = "MuseScore4 $VERSION" ]
as_user timeout 300 "$LAUNCHER" -o "$BUILD/smoke/smoke.mscz" "$BUILD/smoke/smoke.musicxml"
smoke=$(python3 - "$BUILD/smoke/smoke.mscz" <<'EOF'
import json, re, sys, zipfile
with zipfile.ZipFile(sys.argv[1]) as archive:
    names = archive.namelist()
    score = [n for n in names if n.endswith(".mscx")]
    assert len(score) == 1, names
    text = archive.read(score[0]).decode()
pitches = [int(p) for p in re.findall(r"<pitch>(\d+)</pitch>", text)]
assert pitches == [60, 64, 67], pitches
print(json.dumps({"converted": "smoke.musicxml", "mscx": score[0], "pitches": pitches}))
EOF
)
echo "smoke: $smoke"
as_user "$LAUNCHER" >"$BUILD/gui.log" 2>&1 &
window=""
for _ in $(seq 1 90); do
  window=$(as_user xdotool search --onlyvisible --name MuseScore 2>/dev/null | head -1 || true)
  [ -n "$window" ] && break
  sleep 2
done
pkill -u user -f "$ROOT/bin/mscore4portable" || true
sleep 3
rm -rf /home/user/Documents/MuseScore4 /tmp/musescore-app-ipc-* /tmp/qipc_systemsem_musescore*
[ -n "$window" ] || { cat "$BUILD/gui.log"; echo "no MuseScore window" >&2; exit 1; }
echo "window: $window"

python3 - "$ROOT" "$RECEIPT" "$MANIFEST" "$SPEC/runtime.json" "$reported" "$smoke" "$APT_PACKAGES" <<'EOF'
import hashlib, json, subprocess, sys
from pathlib import Path
root, receipt, manifest, spec, reported, smoke, packages = sys.argv[1:]
sha = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()
files = {
    p.relative_to(root).as_posix(): sha(p)
    for p in sorted(Path(root).rglob("*"))
    if p.is_file() and not p.is_symlink()
}
Path(manifest).write_text(json.dumps(files, indent=1, sort_keys=True) + "\n")
value = {
    "schema_version": 1,
    **json.loads(Path(spec).read_text()),
    "reported_version": reported,
    "apt": {
        p: subprocess.check_output(["dpkg-query", "-W", "-f=${Version}", p], text=True)
        for p in packages.split()
    },
    "manifest": manifest,
    "manifest_sha256": sha(manifest),
    "manifest_files": len(files),
    "smoke": {**json.loads(smoke), "window": True},
}
Path(receipt).write_text(json.dumps(value, indent=2) + "\n")
print(json.dumps(value, indent=2))
EOF
chmod 0644 "$RECEIPT" "$MANIFEST"
rm -rf "$BUILD"
echo "musescore runtime ready; receipt sha256: $(sha256sum "$RECEIPT" | cut -d' ' -f1)"
