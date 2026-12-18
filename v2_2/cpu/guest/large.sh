#!/bin/bash
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
apt-get install -y flatpak gimp darktable inkscape
flatpak remote-add --if-not-exists flathub https://dl.flathub.org/repo/flathub.flatpakrepo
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
python3 "$tools/make_task_3019_smoke.py" "$work/smoke.sb3"
export TASK3019_SOURCE_ARCHIVE=$work/scratch.tar.gz TASK3019_SMOKE_SB3=$work/smoke.sb3
export TASK3019_SOURCE_SHA256=$(sha256sum scratch.tar.gz|cut -d' ' -f1)
export TASK3019_SMOKE_SHA256=$(sha256sum smoke.sb3|cut -d' ' -f1)
export TASK3019_RENDERER_HTML=$tools/task_3019_renderer.html TASK3019_RENDERER_MJS=$tools/task_3019_render_project.mjs TASK3019_PROBE_SCRIPT=$tools/check_task_3019_runtime.py
bash "$tools/provision_task_3019_scratch.sh"
