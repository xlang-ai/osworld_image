import hashlib
import json
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys

root = Path("/var/tmp/v22")
ed = runpy.run_path(str(root / "edition.py"))
snaps = ed["verify"]()

for interpreter in [
    "/home/user/.local/share/isaac-sim/6.0.1/bin/python",
    "/opt/osworld/cascade-runtime-v1/venv/bin/python",
    "/opt/osworld/microduck-runtime-v1/venv/bin/python",
]:
    probe = "import torch; assert torch.ones(1, device='cuda').item() == 1"
    if "isaac-sim" in interpreter:
        probe += "; import importlib.metadata as m; assert m.version('isaacsim') == '6.0.1.0'; print(m.version('isaaclab'))"
    else:
        probe += "; import mujoco; ctx=mujoco.GLContext(32,32); ctx.make_current(); ctx.free()"
    subprocess.run(
        [
            "runuser",
            "-u",
            "user",
            "--",
            "env",
            "MUJOCO_GL=egl",
            interpreter,
            "-I",
            "-B",
            "-c",
            probe,
        ],
        check=True,
    )

for env in ["biopharma", "openfe"]:
    subprocess.run(
        [
            "runuser",
            "-u",
            "user",
            "--",
            f"/opt/osworld/eval-venvs/{env}/bin/python",
            "-I",
            "-B",
            "-c",
            "import openmm; openmm.Platform.getPlatformByName('CUDA')",
        ],
        check=True,
    )

ed["require"](
    [
        "/opt/Slicer-5.6.2-linux-amd64/Slicer",
        "/opt/Slicer/Slicer",
        "/usr/local/bin/Slicer",
        "/usr/local/share/applications/slicer-5.6.2.desktop",
        "/opt/Slicer/slicer.org/Extensions-32448",
        "/usr/bin/minecraft-launcher",
        "/opt/osworld/cadquery-runtime.json",
        "/opt/osworld/code-aster-runtime.json",
        "/opt/osworld/opencourant-runtime.json",
        "/opt/osworld/speeddreams-official-race-v1.json",
        "/opt/osworld/workplace-runtime.json",
        "/opt/osworld/codex-remote/venv/bin/python",
        "/etc/cloud/cloud.cfg.d/99-disable-network-config.cfg",
        "/etc/netplan/50-osworld-dhcp.yaml",
        "/etc/systemd/system/systemd-networkd-wait-online.service.d/10-any-interface.conf",
        "/etc/modules-load.d/osworld-uinput.conf",
        "/etc/udev/rules.d/60-osworld-uinput.rules",
        "/etc/systemd/system/nvidia-persistenced.service.d/10-require-gpu.conf",
        "/etc/X11/xorg.conf.d/10-dummy.conf",
        "/usr/share/vulkan/icd.d/lvp_icd.x86_64.json",
    ]
)

if ed["run"]("node", "-v").strip() != "v22.16.0":
    raise RuntimeError("Expected Node.js v22.16.0")
if not shutil.which("certutil"):
    raise RuntimeError("Missing certutil (libnss3-tools)")
if (
    "config: disabled"
    not in Path("/etc/cloud/cloud.cfg.d/99-disable-network-config.cfg").read_text()
):
    raise RuntimeError("Missing cloud-init network disable config")
netplan_files = sorted(p.name for p in Path("/etc/netplan").glob("*.yaml"))
if netplan_files != ["50-osworld-dhcp.yaml"]:
    raise RuntimeError(f"Unexpected /etc/netplan files: {netplan_files}")
netplan_text = Path("/etc/netplan/50-osworld-dhcp.yaml").read_text()
for needle in ('name: "e*"', "dhcp4: true", "dhcp-identifier: mac", "optional: true"):
    if needle not in netplan_text:
        raise RuntimeError(f"Missing {needle!r} in 50-osworld-dhcp.yaml")
if (
    "--any --timeout=15"
    not in Path(
        "/etc/systemd/system/systemd-networkd-wait-online.service.d/10-any-interface.conf"
    ).read_text()
):
    raise RuntimeError("Missing systemd-networkd-wait-online timeout drop-in")
persistenced_dropin = Path(
    "/etc/systemd/system/nvidia-persistenced.service.d/10-require-gpu.conf"
).read_text()
if (
    "ExecCondition=" not in persistenced_dropin
    or "0x10de" not in persistenced_dropin
    or "/sys/bus/pci/devices/*/vendor" not in persistenced_dropin
):
    raise RuntimeError("Missing nvidia-persistenced PCI GPU ExecCondition drop-in")
if "--seal" not in sys.argv:
    for unit in ("systemd-networkd-wait-online", "nvidia-persistenced"):
        if subprocess.run(["systemctl", "is-failed", "--quiet", unit]).returncode == 0:
            raise RuntimeError(f"{unit} entered failed state on cold boot")
if "dummy" not in Path("/etc/X11/xorg.conf.d/10-dummy.conf").read_text():
    raise RuntimeError("Missing dummy Xorg driver config")
xorg_conf = Path("/etc/X11/xorg.conf")
if not xorg_conf.exists():
    raise RuntimeError("Missing /etc/X11/xorg.conf")
xorg_text = xorg_conf.read_text()
for needle in ('Option "AutoAddGPU" "false"', 'Option "AutoBindGPU" "false"'):
    if needle not in xorg_text:
        raise RuntimeError(f"Missing {needle!r} in /etc/X11/xorg.conf")
for cfg in [xorg_conf, *sorted(Path("/etc/X11/xorg.conf.d").glob("*.conf"))]:
    cfg_text = cfg.read_text()
    if re.search(r'Driver\s+"(?:nvidia|modesetting)"', cfg_text, re.IGNORECASE):
        raise RuntimeError(f"Unexpected nvidia/modesetting Xorg driver in {cfg}")
if ed["run"]("curl", "-fsS", "http://127.0.0.1:5000/platform").strip() != "Linux":
    raise RuntimeError("OSWorld server unavailable")
gpu = ed["run"](
    "nvidia-smi", "--query-gpu=name,driver_version", "--format=csv,noheader"
).strip()
subprocess.run(
    [
        "python3",
        str(root / "scripts/tools/verify_desktop_offline_matrix.py"),
        "--require-gpu",
        "--min-free-gib",
        "65",
    ],
    check=True,
)


def fingerprint(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1048576), b""):
            h.update(block)
    return h.hexdigest()


runtime = Path("/opt/osworld")
paths = [p for p in runtime.glob("*.json") if p != ed["RECEIPT"]] + [
    runtime / "eval-venvs/dreamsim.manifest.json",
    Path("/etc/docker/daemon.json"),
    Path("/home/user/server/main.py"),
]
hashes = {str(p): fingerprint(p) for p in sorted(paths)}
if (
    "--seal" not in sys.argv
    and json.loads(ed["RECEIPT"].read_text())["files"] != hashes
):
    raise RuntimeError("Cold-start runtime receipts differ from the sealed image")
evidence = dict(
    files=hashes,
    dreamsim_runtime_manifest_sha256=hashes[
        str(runtime / "eval-venvs/dreamsim.manifest.json")
    ],
    edition="heavy",
    gpu=gpu,
    active_snaps=snaps,
)
if "--seal" in sys.argv:
    ed["RECEIPT"].write_text(json.dumps(evidence, indent=2))
print(json.dumps(evidence))
