#!/bin/bash
set -euo pipefail
root=/home/user/.local/share/isaac-sim/6.0.1
lab=/opt/osworld/isaaclab
uv python install --no-bin 3.12.14 --install-dir /opt/osworld/isaac-python
test -x "$root/bin/python" || uv venv --seed --python /opt/osworld/isaac-python/cpython-3.12.14-*/bin/python3.12 "$root"
py=$root/bin/python
"$py" -m pip install --disable-pip-version-check --retries 5 --timeout 180 --no-cache-dir --extra-index-url https://pypi.nvidia.com 'isaacsim[all,extscache]==6.0.1.0'
git init -q "$lab"
git -C "$lab" remote get-url origin >/dev/null 2>&1 || git -C "$lab" remote add origin https://github.com/isaac-sim/IsaacLab.git
git -C "$lab" fetch --depth=1 origin 354168560f6fd25a3983126fab05f632d858c5d1
git -C "$lab" checkout --detach FETCH_HEAD
for pkg in isaaclab isaaclab_physx isaaclab_ov isaaclab_visualizers; do
    project=$lab/source/$pkg
    test -d "$project"
    "$py" -m pip install --disable-pip-version-check --retries 5 --timeout 180 --no-cache-dir -e "$project"
done
"$py" -m pip install --disable-pip-version-check --retries 5 --timeout 180 --no-cache-dir coverage==7.6.1
chown -R user:user /home/user/.local/share/isaac-sim
