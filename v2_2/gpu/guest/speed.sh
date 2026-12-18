#!/bin/bash
set -euo pipefail
w=$(mktemp -d)
trap 'rm -rf "$w"' EXIT
python3 - "$w" <<'PY'
import sys,subprocess,json
for pin in json.load(open('speeddreams-content-lock.json')).values():
    subprocess.run(['curl','--fail','-L','--retry','4','-o',sys.argv[1]+'/'+pin['filename'],pin['url']],check=True)
PY
python3 provision_speeddreams_runtime.py --assets-dir "$w" --content-lock speeddreams-content-lock.json --receipt /opt/osworld/speeddreams-runtime.json
apt-get install -y cmake build-essential libopenscenegraph-dev libvorbis-dev libsdl2-dev libopenal-dev libenet-dev libexpat1-dev libjpeg-dev libplib-dev libpng-dev libcurl4-openssl-dev libogg-dev freeglut3-dev patchelf libtinygltf-dev libsdl2-mixer-dev libglm-dev libcjson-dev libminizip-dev librhash-dev libxmu-dev
git init -q "$w/src"
git -C "$w/src" fetch --depth=1 https://forge.a-lec.org/speed-dreams/speed-dreams-code.git 664cbcb196cbacbdf96dbc38d9ce2029e47587aa
git -C "$w/src" checkout --detach FETCH_HEAD
git -C "$w/src" submodule update --init freesolid
for patch in official-race real-time; do
    git -C "$w/src" apply "$PWD/../../dev_tasks/task_3_067/native/$patch.patch"
done
(cd "$w/src" && cmake -B "$w/build" -DSD_ASSUME_DATADIR=1 -DCMAKE_INSTALL_PREFIX=/usr)
cmake --build "$w/build" -j4 --target robottools standardgame legacymenu
base=/usr/lib/x86_64-linux-gnu/games/speed-dreams-2
for path in lib/librobottools.so modules/racing/standardgame.so modules/userinterface/legacymenu.so; do
    src=$(find "$w/build" -type f -name "${path##*/}" -print -quit)
    patchelf --set-rpath "$(patchelf --print-rpath "$base/$path")" "$src"
    install -m755 "$src" "$base/$path"
done
python3 - "$base" <<'PY'
import hashlib,json,subprocess,sys
from pathlib import Path
mods={}
for name in ['lib/librobottools.so','modules/racing/standardgame.so','modules/userinterface/legacymenu.so']:
    p=Path(sys.argv[1])/name
    if 'not found' in subprocess.check_output(['ldd',p],text=True):raise RuntimeError(name)
    mods[str(p)]=hashlib.sha256(p.read_bytes()).hexdigest()
Path('/opt/osworld/speeddreams-official-race-v1.json').write_text(json.dumps(dict(version='finish-and-assists-real-time-v1',module_sha256=mods)))
PY
