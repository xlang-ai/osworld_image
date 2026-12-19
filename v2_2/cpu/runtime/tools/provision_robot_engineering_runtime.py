#!/usr/bin/env python3
"""Install the native CAD/PCB/physics runtime on a clean Base32 image builder.

Run as root with robot_engineering_runtime/ beside this script. No task inputs,
evaluators, submissions or model credentials are installed. Application and
Python dependencies are isolated in /opt/osworld/task3-047-runtime.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import urllib.request

HERE = Path(__file__).resolve().parent / "robot_engineering_runtime"
ROOT = Path("/opt/osworld/task3-047-runtime")
UV = "/home/user/.local/bin/uv"
KICAD = {
    "url": "https://mirrors.mit.edu/kicad/appimage/stable/kicad-10.0.7-x86_64-lite.AppImage.tar",
    "bytes": 307956224,
    "sha256": "3c6067b03e2e6eb7b3e17f63f6d57c2937a19c39d585edd0c0a8d0bebaec8969",
}
SPICE = {
    "version": "36+ds-1ubuntu0.1",
    "url": "https://archive.ubuntu.com/ubuntu/pool/universe/n/ngspice/ngspice_36+ds-1ubuntu0.1_amd64.deb",
    "bytes": 2352208,
    "sha256": "8cc35b76ab30b64d7a2ef90a326d9d056b5b2da8917b97e319875adea882a558",
}


def run(*args: str, **kwargs):
    print("Running:", args[0], flush=True)
    return subprocess.run(args, check=True, text=True, timeout=1800, **kwargs)


def download(pin: dict, path: Path):
    print("Downloading:", path.name, flush=True)
    with (
        urllib.request.urlopen(pin["url"], timeout=120) as response,
        path.open("wb") as stream,
    ):
        shutil.copyfileobj(response, stream)
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    if path.stat().st_size != pin["bytes"] or digest.hexdigest() != pin["sha256"]:
        raise RuntimeError("Downloaded application differs from pin: " + path.name)


def wrapper(name: str, text: str):
    path = ROOT / "bin" / name
    path.write_text("#!/bin/sh\n" + text + "\n")
    path.chmod(0o755)


def main():
    if os.geteuid() != 0:
        raise PermissionError("Run as root on the image builder")
    # These are immutable applications/interpreters inherited from Base32.
    freecad = Path("/home/user/.local/share/osworld-apps/freecad-1.1.4")
    python = Path("/opt/osworld/eval-venvs/dreamsim/bin/python").resolve()
    version = subprocess.check_output(
        [str(python), "-I", "-c", "import platform;print(platform.python_version())"],
        text=True,
    ).strip()
    if version != "3.12.14":
        raise RuntimeError("Base interpreter must be CPython 3.12.14")
    if (ROOT / "runtime.json").is_file():
        print((ROOT / "runtime.json").read_text().strip(), flush=True)
        return
    if ROOT.exists():
        shutil.rmtree(ROOT)
    ROOT.mkdir()
    (ROOT / "bin").mkdir()
    print(
        "Copying native FreeCAD and standalone CPython from the base image", flush=True
    )
    shutil.copytree(freecad, ROOT / "freecad", symlinks=True)
    shutil.copytree(
        python.parents[1],
        ROOT / "python",
        symlinks=True,
        ignore=shutil.ignore_patterns("site-packages", "weights", "__pycache__"),
    )
    run(
        str(ROOT / "python/bin/python3.12"),
        "-I",
        "-m",
        "venv",
        "--without-pip",
        str(ROOT / "venv"),
    )
    run(
        UV,
        "pip",
        "install",
        "--python",
        str(ROOT / "venv/bin/python"),
        "--require-hashes",
        "--only-binary",
        ":all:",
        "-r",
        str(HERE / "requirements.lock"),
    )
    run(UV, "pip", "check", "--python", str(ROOT / "venv/bin/python"))
    shutil.copyfile(HERE / "requirements.lock", ROOT / "requirements.lock")
    with tempfile.TemporaryDirectory(
        prefix="osworld-robot-image-", dir="/var/tmp"
    ) as work:
        work = Path(work)
        archive = work / "kicad.tar"
        download(KICAD, archive)
        with tarfile.open(archive) as tar:
            for item in tar:
                if (
                    item.name.startswith("/")
                    or ".." in Path(item.name).parts
                    or not (item.isfile() or item.isdir())
                ):
                    raise ValueError("Unexpected KiCad archive member")
            tar.extractall(work)
        app = next(work.rglob("*.AppImage"))
        app.chmod(0o755)
        run(str(app), "--appimage-extract", cwd=work, stdout=subprocess.DEVNULL)
        extracted = next(
            p
            for p in (work / "AppDir", work / "squashfs-root")
            if (p / "AppRun").is_file()
        )
        shutil.move(extracted, ROOT / "kicad")
        package = work / "ngspice.deb"
        download(SPICE, package)
        run("dpkg-deb", "-x", str(package), str(ROOT / "ngspice"))
    for name in (
        "kicad-cli",
        "kicad",
        "pcbnew",
        "eeschema",
        "gerbview",
        "kicad-python",
    ):
        command = "python3.11" if name == "kicad-python" else name
        wrapper(name, f'exec {ROOT}/kicad/AppRun {command} "$@"')
    for name, argument in (("freecad", ""), ("freecad-python", " python")):
        wrapper(
            name,
            f'export PYTHONPATH={ROOT}/freecad/usr/lib\nexec {ROOT}/freecad/AppRun{argument} "$@"',
        )
    initialization = ROOT / "ngspice/usr/share/ngspice/scripts/spinit"
    initialization.write_text(
        initialization.read_text().replace(
            "/usr/lib/x86_64-linux-gnu/ngspice/",
            str(ROOT / "ngspice/usr/lib/x86_64-linux-gnu/ngspice") + "/",
        )
    )
    wrapper(
        "ngspice",
        f'export SPICE_LIB_DIR={ROOT}/ngspice/usr/share/ngspice\nexec {ROOT}/ngspice/usr/bin/ngspice "$@"',
    )
    shutil.copyfile(HERE / "robot-check", ROOT / "bin/robot-check")
    (ROOT / "bin/robot-check").chmod(0o755)
    metadata = {
        "root": str(ROOT),
        "freecad": "1.1.4",
        "kicad": "10.0.7",
        "python": "3.12.14",
        "mujoco": "3.4.0",
        "coacd": "1.0.14",
        "matplotlib": "3.10.7",
        "pandas": "2.3.3",
        "reportlab": "4.4.4",
        "pip": "25.2",
        "kicad_archive": KICAD,
        "ngspice": SPICE,
    }
    (ROOT / "runtime.json").write_text(json.dumps(metadata, indent=2) + "\n")
    # Preserve Base32 user group memberships (including docker and lxd) so
    # shared EDA, meeting and workplace container tasks continue to work.
    for path in (ROOT, *ROOT.rglob("*")):
        if not path.is_symlink():
            path.chmod(path.stat().st_mode & ~0o022)
    run("python3", "-I", "-B", str(HERE / "configure_desktop.py"))
    print(json.dumps(metadata), flush=True)


if __name__ == "__main__":
    main()
