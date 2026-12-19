#!/usr/bin/env bash
# Build the shared CPU CAD evaluation environment before imaging.
# Run as root: provision_cad_runtime.sh /path/to/cad_runtime
# The base image supplies standalone CPython 3.12 via its DreamSim runtime.
set -euo pipefail

[ "$(id -u)" -eq 0 ] || { echo 'run as root' >&2; exit 1; }
CAD_SPEC=$(realpath "$1")
CAD_VENV=/opt/osworld/eval-venvs/cad
CAD_BUILD=/tmp/osworld-cad-build
PYTHON_BASE=/opt/osworld/eval-venvs/dreamsim/bin/python
UV_BIN=/home/user/.local/bin/uv

mkdir -p "$CAD_BUILD" /opt/osworld/eval-venvs
export UV_CACHE_DIR="$CAD_BUILD/cache"
"$UV_BIN" venv --python "$PYTHON_BASE" "$CAD_VENV"
"$UV_BIN" pip install --python "$CAD_VENV/bin/python" --only-binary=:all: \
  --no-compile -r "$CAD_SPEC/requirements.txt"
"$UV_BIN" pip check --python "$CAD_VENV/bin/python"
"$CAD_VENV/bin/python" -I -B - <<'PY'
import importlib.metadata as metadata
import json
from pathlib import Path
import numpy as np
from numba import njit
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepGProp import BRepGProp
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.GProp import GProp_GProps

outer=BRepPrimAPI_MakeBox(3.,3.,3.).Shape()
inner=BRepPrimAPI_MakeBox(1.,1.,1.).Shape()
result=BRepAlgoAPI_Cut(outer,inner).Shape()
properties=GProp_GProps()
BRepGProp.VolumeProperties_s(result,properties)
assert abs(properties.Mass()-26.)<1e-9
@njit
def squares(a):
    return (a*a).sum()
numba_result=float(squares(np.array([1.,2.,3.])))
assert numba_result==14.
packages=['cadquery-ocp-novtk','cadquery-ocp-proxy','numpy','scipy','numba','llvmlite']
report={
    'schema':'osworld-cpu-cad-runtime-v1',
    'python':'/opt/osworld/eval-venvs/cad/bin/python',
    'versions':{name:metadata.version(name) for name in packages},
    'checks':{'boolean_difference_mm3':properties.Mass(),'numba_result':numba_result},
}
Path('/opt/osworld/cad-runtime.json').write_text(json.dumps(report,indent=2)+'\n')
print(json.dumps(report,indent=2))
PY
chown -R root:root "$CAD_VENV" /opt/osworld/cad-runtime.json
chmod -R a+rX,go-w "$CAD_VENV"
chmod 644 /opt/osworld/cad-runtime.json
rm -rf "$CAD_BUILD"
