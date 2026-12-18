"""Launch the image's repaired OBS Studio on the desktop user's display.

Installed by scripts/tools/provision_obs_runtime.sh (base 24) as
/usr/local/bin/osworld-obs and used by the OBS desktop entry. It runs the
system Flatpak com.obsproject.Studio with the root-owned overlay whose only
change is the a11y1 frontend (`bin/obs`), connected to the user's existing
AT-SPI bus so the official CUA can read native Qt widgets. Arguments are passed
to OBS. Run it as the desktop user, not as root.
"""

from __future__ import annotations

import ast
import os
from pathlib import Path
import subprocess
import sys

APP = "com.obsproject.Studio"
APP_PATH = Path("/opt/osworld/obs-32.2.2-a11y1/obs-app")


def desktop_environment() -> dict[str, str]:
    uid = os.getuid()
    return {
        **os.environ,
        "DISPLAY": os.environ.get("DISPLAY", ":0"),
        "XAUTHORITY": f"/run/user/{uid}/gdm/Xauthority",
        "XDG_RUNTIME_DIR": f"/run/user/{uid}",
        "DBUS_SESSION_BUS_ADDRESS": f"unix:path=/run/user/{uid}/bus",
        "LIBGL_ALWAYS_SOFTWARE": "1",
    }


def accessibility_address(env: dict[str, str]) -> str:
    result = subprocess.run(
        [
            "gdbus",
            "call",
            "--session",
            "--dest",
            "org.a11y.Bus",
            "--object-path",
            "/org/a11y/bus",
            "--method",
            "org.a11y.Bus.GetAddress",
        ],
        env=env,
        check=True,
        capture_output=True,
        text=True,
        timeout=15,
    )
    try:
        address = ast.literal_eval(result.stdout.strip())[0]
    except (ValueError, SyntaxError, IndexError, TypeError) as exc:
        raise RuntimeError("The accessibility bus returned an invalid address") from exc
    prefix = f"unix:path=/run/user/{os.getuid()}/at-spi/"
    if not isinstance(address, str) or not address.startswith(prefix):
        raise RuntimeError("OBS needs the desktop user's own accessibility bus")
    return address


def command(address: str, arguments: list[str]) -> list[str]:
    socket = address.removeprefix("unix:path=").split(",", 1)[0]
    return [
        "flatpak",
        "run",
        "--system",
        "--parent-pid=1",
        "--parent-share-pids",
        "--filesystem=" + str(Path(socket).parent),
        "--app-path=" + str(APP_PATH),
        "--command=env",
        APP,
        "AT_SPI_BUS_ADDRESS=" + address,
        "QT_ACCESSIBILITY=1",
        "QT_LINUX_ACCESSIBILITY_ALWAYS_ON=1",
        "QT_QPA_PLATFORMTHEME=generic",
        "NO_AT_BRIDGE=0",
        "/app/bin/obs",
        *arguments,
    ]


def main() -> None:
    if os.getuid() == 0:
        raise SystemExit("Run OBS as the desktop user, not root")
    if not (APP_PATH / "bin/obs").is_file():
        raise SystemExit("The repaired OBS overlay is missing: " + str(APP_PATH))
    env = desktop_environment()
    argv = command(accessibility_address(env), sys.argv[1:])
    os.chdir(Path.home())
    os.execvpe(argv[0], argv, env)


if __name__ == "__main__":
    main()
