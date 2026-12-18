#!/bin/bash
set -euo pipefail
curl -fsSL https://dl.openfoam.com/pubkey.gpg | gpg --batch --yes --dearmor -o /usr/share/keyrings/openfoam.gpg
echo 'deb [signed-by=/usr/share/keyrings/openfoam.gpg] https://dl.openfoam.com/repos/deb jammy main' >/etc/apt/sources.list.d/openfoam.list
apt-get update -qq
mapfile -t packages < cfturbo_runtime/packages.txt
apt-get install -y --no-install-recommends "${packages[@]}"
install -m755 cfturbo_runtime/openfoam2512 /usr/local/bin/openfoam2512
openfoam2512 bash -c 'cd "$WM_PROJECT_DIR" && wmakeLnIncludeAll'
python3 - <<'PY'
from pathlib import Path
import json,subprocess
from datetime import datetime,timezone
packages={}
for spec in Path('cfturbo_runtime/packages.txt').read_text().splitlines():
    name,want=spec.split('=')
    version=subprocess.check_output(['dpkg-query','-W','-f=${Version}',name],text=True).strip()
    if version!=want:raise RuntimeError((name,want,version))
    packages[name]=version
Path('/opt/osworld/cfd-runtime.json').write_text(json.dumps(dict(schema='osworld-cfd-runtime-v1',created_utc=datetime.now(timezone.utc).isoformat(),packages=packages,openfoam2512_version=packages['openfoam2512'],gpu_required=False,entrypoints=['/usr/local/bin/openfoam2512']),indent=2))
PY
