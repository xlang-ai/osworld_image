# Cascade collection runtime

`provision_cascade_runtime.sh` installs the 122 pinned packages in
`requirements.lock.txt` into `/opt/osworld/cascade-runtime-v1/venv` while building
an image from Base 28. It uses the existing standalone CPython 3.12.14 interpreter
from DreamSim, without inheriting or modifying DreamSim's site-packages. The
runtime occupies about 8.4 GiB and includes MuJoCo 3.3.7, LeRobot 0.4.4 and PyTorch
2.10.0 with CUDA 12.8 libraries.

The root-owned, read-only receipt `/opt/osworld/cascade-runtime.json` records the
installed package versions and dependency-lock hash. The image profile and task
pin that receipt. Task setup consumes the preinstalled environment; it does not
create a venv or install packages. Robot meshes, scenes, task code, recordings,
solution data and model credentials are not part of this runtime.

Qualify a fresh image clone with CUDA compute and finite-gradient updates,
MuJoCo EGL rendering, and task setup plus official LeRobot recording/loading.
These checks establish runtime compatibility, not twelve-catch task solvability.
