#!/bin/bash
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y flatpak gimp darktable inkscape \
    krita=1:5.0.2+dfsg-1build1 \
    cloudcompare=2.11.3-4 \
    lmms=1.2.2+dfsg1-2build8 \
    lmms-common=1.2.2+dfsg1-2build8 \
    tap-plugins=1.0.0-1 \
    caps=0.9.26-1build1
apt-mark hold krita krita-data cloudcompare lmms lmms-common tap-plugins caps
echo 'f70bae195a9544e3cd4f576f2cfa9b7f39ce33b5e2d5d4806a6f27cae7a5eabd  /usr/bin/lmms' | sha256sum -c -
flatpak remote-add --if-not-exists flathub https://dl.flathub.org/repo/flathub.flatpakrepo
flatpak remote-modify --enable flathub
opentoonz_app=io.github.OpenToonz
opentoonz_commit=0920c8058c12df034cc2e670fe5b88e3392368f9b8e74f2b9230c6f1b884877c
flatpak install -y --noninteractive --system flathub "$opentoonz_app//stable"
flatpak update -y --noninteractive --system --commit="$opentoonz_commit" "$opentoonz_app//stable"
installed_opentoonz=$(flatpak info --system --show-commit "$opentoonz_app")
test "$installed_opentoonz" = "$opentoonz_commit"
opentoonz_runtime=$(flatpak info --system --show-runtime "$opentoonz_app")
opentoonz_runtime_mask="${opentoonz_runtime%%/*}//${opentoonz_runtime##*/}"
opentoonz_runtime_commit=$(flatpak info --system --show-commit "$opentoonz_runtime")
flatpak mask --system "$opentoonz_app"
flatpak mask --system "$opentoonz_runtime_mask"
flatpak override --system --filesystem=home "$opentoonz_app"
cat >/usr/local/bin/opentoonz <<EOF
#!/bin/sh
exec /usr/bin/flatpak run $opentoonz_app "\$@"
EOF
chmod 0755 /usr/local/bin/opentoonz
runuser -u user -- env HOME=/home/user flatpak info "$opentoonz_app" >/dev/null
install -d -m 0755 /opt/osworld
cat >/opt/osworld/animation-runtime.json <<EOF
{
  "krita_package": "$(dpkg-query -W -f='${Version}' krita)",
  "krita": "$(command -v krita)",
  "opentoonz_app": "$opentoonz_app",
  "opentoonz_version": "$(flatpak info --system "$opentoonz_app" | awk '/Version:/{print $2}')",
  "opentoonz_commit": "$installed_opentoonz",
  "opentoonz_runtime": "$opentoonz_runtime",
  "opentoonz_runtime_commit": "$opentoonz_runtime_commit",
  "opentoonz_launcher": "/usr/local/bin/opentoonz",
  "opentoonz_filesystem": "home (system override)",
  "masked": ["$opentoonz_app", "$opentoonz_runtime_mask"]
}
EOF
chmod 0644 /opt/osworld/animation-runtime.json
snap refresh --unhold shotcut
snap refresh shotcut --revision=2364
snap refresh --hold=forever shotcut
test "$(readlink /snap/shotcut/current)" = 2364
grep -q '^version: 26\.9\.27$' /snap/shotcut/2364/meta/snap.yaml
tools=$PWD
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
cd "$work"
fetch() {
    curl -fLsS --retry 4 "$1" -o "$2"
    echo "$3  $2" | sha256sum -c -
}
fetch https://mirror.clarkson.edu/blender/release/Blender5.0/blender-5.0.1-linux-x64.tar.xz blender.tar.xz 8019580ee1b7262e505f4196a00237ccf743c88d205b38d34201510676e60b09
tar -xJf blender.tar.xz -C /opt
if [[ -d /opt/blender && ! -L /opt/blender ]]; then mv /opt/blender "$work/previous-blender"; fi
ln -sfn /opt/blender-5.0.1-linux-x64 /opt/blender
ln -sfn /opt/blender/blender /usr/local/bin/blender
blender --version | grep 'Blender 5.0.1'
fetch https://github.com/IfcOpenShell/IfcOpenShell/releases/download/bonsai-0.9.0/bonsai_py311-0.9.0-linux-x64.zip bonsai.zip 979a8259af6bc3d84277adbb61fc6b449c9b94a8ad01b4b7f61e02ed52f442ec
py=/opt/blender/5.0/python/bin/python3.11
test -x "$py"
extension=/home/user/.config/blender/5.0/extensions/user_default/bonsai
mkdir -p "$extension"
unzip -qo bonsai.zip -d "$(dirname "$extension")"
test -f "$extension/blender_manifest.toml"
chown -R user:user /home/user/.config/blender
"$py" -m ensurepip
"$py" -m pip install ifcopenshell==0.9.0
install -d /opt/osworld/bonsai
"$py" -c 'import ifcopenshell as i; f=i.file(); f.create_entity("IfcProject",GlobalId=i.guid.new()); f.write("/opt/osworld/bonsai/smoke.ifc")'
fetch https://github.com/FreeCAD/FreeCAD/releases/download/1.1.4/FreeCAD_1.1.4-Linux-x86_64-py311.AppImage freecad f6dc6ba676e5ac96a565ebc8d657232f94c6158e85b4352141bd1a46f6b43434
chmod +x freecad
./freecad --appimage-extract >/dev/null
install -d /home/user/.local/share/osworld-apps
mv squashfs-root /home/user/.local/share/osworld-apps/freecad-1.1.4
cd "$tools"
step bash provision_cad_runtime.sh cad_runtime
step bash ../../guest/eval.sh large
step bash ../../guest/jaamsim.sh
python3 -I -B provision_robot_engineering_runtime.py
step bash provision_speech_runtime.sh speech_runtime
step bash ../../guest/cfd.sh
find /home/user/Documents/MuseScore4 -depth -type d -empty -delete 2>/dev/null || true
step bash provision_musescore_runtime.sh musescore_runtime
step bash provision_obs_runtime.sh obs_runtime /var/tmp/v22/assets/obs
python3 - <<'PY'
import json
from pathlib import Path
base = Path('/var/tmp/v22/assets')
pins = json.loads(Path('racecar_runtime/runtime.json').read_text())
(base/'urls.json').write_text(json.dumps({name:(base/'racecar'/name).as_uri() for name in pins['archives']}))
PY
step bash provision_racecar_runtime.sh racecar_runtime /var/tmp/v22/assets/urls.json
cd "$work"
commit=b4a7764322d4018dff916df75a042ba578bcf2a2
git init -q scratch
git -C scratch fetch --depth=1 https://github.com/scratchfoundation/scratch-editor.git "$commit"
git -C scratch archive --prefix=scratch/ --format=tar.gz "$commit" >scratch.tar.gz
python3 "$tools/make_scratch_smoke.py" "$work/smoke.sb3"
export SCRATCH_SOURCE_ARCHIVE=$work/scratch.tar.gz SCRATCH_SMOKE_SB3=$work/smoke.sb3
export SCRATCH_SOURCE_SHA256=$(sha256sum scratch.tar.gz|cut -d' ' -f1)
export SCRATCH_SMOKE_SHA256=$(sha256sum smoke.sb3|cut -d' ' -f1)
export SCRATCH_RENDERER_HTML=$tools/scratch_renderer.html SCRATCH_RENDERER_MJS=$tools/scratch_render_project.mjs SCRATCH_PROBE_SCRIPT=$tools/check_scratch_runtime.py
bash "$tools/provision_scratch.sh"
