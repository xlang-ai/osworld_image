# Native robot engineering image runtime

Run `scripts/tools/provision_robot_engineering_runtime.py` as root on a fresh
builder from Base 32 (`ami-0f0d54bd7a6a85d9f`). Place this directory beside that
script. The result is `/opt/osworld/task3-047-runtime`, owned by root.

The runtime contains FreeCAD 1.1.4, KiCad 10.0.7 with its Python 3.11 API,
CPython 3.12.14 with MuJoCo 3.4.0 and CoACD 1.0.14, and native ngspice 36 with
relocated XSPICE code models. FreeCAD and CPython are copied from the pinned
base image; KiCad/ngspice downloads have fixed sizes and SHA-256 pins. The
complete numerical environment uses `requirements.lock` with package hashes.
Recompile that lock deliberately from the fully pinned `requirements.in`.
The 39-package selection also includes Matplotlib 3.10.7, pandas 2.3.3,
ReportLab 4.4.4 and pip 25.2 for normal engineering plots, tables and reports.

Desktop entry points expose the native CAD/PCB applications. Existing
`/usr/local/bin` launchers inherited from Base 32 (notably
`/usr/local/bin/ngspice -> /usr/local/bin/eda-tool`) and `user`'s `docker`/`lxd`
group memberships are preserved for shared cumulative compatibility; task 3-047
invokes `/opt/osworld/task3-047-runtime/bin` directly. The `robot-check` entry
only dispatches to the active frozen task on `PATH`. No evaluator, task input,
example robot, agent output or model credential is baked into the image.

After provisioning, run `probe.py` as the desktop user with its authenticated
`DISPLAY`:

```bash
env DISPLAY=:0 XAUTHORITY=/run/user/1000/gdm/Xauthority \
  python3 -I -B scripts/tools/robot_engineering_runtime/probe.py
```

It exercises a real MuJoCo step and rendering, convex decomposition, native CAD
save/reopen/STEP, native PCB save/reopen/Gerber/drill, schematic netlist export,
XSPICE operation, the controller user namespace and actual CSV/PNG/PDF
generation (11 probes).
