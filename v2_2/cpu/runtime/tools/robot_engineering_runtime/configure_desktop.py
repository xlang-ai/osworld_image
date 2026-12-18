"""Expose the native engineering tools in terminal and desktop sessions."""

import json
import os
from pathlib import Path
import pwd
import subprocess

ROOT = Path("/opt/osworld/task3-047-runtime")


def main():
    if os.geteuid() != 0:
        raise PermissionError("Run on the image builder as root")
    for tool in sorted((ROOT / "bin").iterdir()):
        entry = Path("/usr/local/bin") / tool.name
        # Preserve Base32's /usr/local/bin/ngspice -> /usr/local/bin/eda-tool
        # symlink for EDA tasks; the robotics environment prepends ROOT/bin to PATH directly.
        if entry.exists() or entry.is_symlink():
            if entry.resolve() != tool.resolve():
                continue
            entry.unlink()
        entry.symlink_to(tool)
    for name, label in (
        ("freecad", "FreeCAD Engineering"),
        ("kicad", "KiCad 10"),
        ("pcbnew", "KiCad PCB Editor"),
        ("eeschema", "KiCad Schematic Editor"),
    ):
        Path(
            "/usr/share/applications", "osworld-robot-" + name + ".desktop"
        ).write_text(
            "[Desktop Entry]\nType=Application\nName="
            + label
            + "\nExec="
            + str(ROOT / "bin" / name)
            + " %f\nTerminal=false\nCategories=Development;Engineering;\n"
        )
    user = pwd.getpwnam("user")
    settings = Path(user.pw_dir) / ".config/kicad/10.0"
    settings.mkdir(parents=True, exist_ok=True)
    updates = {
        "kicad_common.json": {
            "do_not_show_again": {
                "data_collection_prompt": True,
                "update_check_prompt": True,
            },
            "system": {"working_dir": user.pw_dir + "/Desktop"},
            "session": {"remember_open_files": False},
        },
        "kicad.json": {
            "system": {
                "first_run_shown": True,
                "check_for_kicad_updates": False,
                "file_history": [],
                "open_projects": [],
            },
            "pcm": {"check_for_updates": False},
        },
        "pcbnew.json": {"system": {"first_run_shown": True, "file_history": []}},
        "eeschema.json": {"system": {"first_run_shown": True, "file_history": []}},
        "gerbview.json": {"system": {"first_run_shown": True, "file_history": []}},
    }
    for name, sections in updates.items():
        path = settings / name
        value = json.loads(path.read_text()) if path.exists() else {}
        for section, changes in sections.items():
            value.setdefault(section, {}).update(changes)
        path.write_text(json.dumps(value, indent=2) + "\n")
        os.chown(path, user.pw_uid, user.pw_gid)
    for path in (settings, settings.parent, settings.parent.parent):
        os.chown(path, user.pw_uid, user.pw_gid)
    # Native KiCad 10 tables refer to its bundled, versioned tables. These
    # contain the real standard symbol and footprint libraries, not task data.
    for kind, template in (("fp", "fp-lib-table"), ("sym", "sym-lib-table")):
        path = settings / template
        path.write_text(
            f'({kind}_lib_table (version 7) (lib (name "KiCad") (type "Table") '
            f'(uri "{ROOT}/kicad/usr/share/kicad/template/{template}") '
            '(options "") (descr "KiCad Default Libraries")))\n'
        )
        os.chown(path, user.pw_uid, user.pw_gid)
    subprocess.run(
        [
            "runuser",
            "-u",
            "user",
            "--",
            "env",
            "HOME=" + user.pw_dir,
            "QT_QPA_PLATFORM=offscreen",
            str(ROOT / "bin/freecad-python"),
            "-c",
            "import FreeCAD; p=FreeCAD.ParamGet('User parameter:BaseApp/Preferences/Mod/Start'); "
            "p.SetBool('FirstStart2024',False); p.SetBool('ShowOnStartup',False); "
            "FreeCAD.ParamGet('User parameter:BaseApp/Preferences').RemGroup('RecentFiles'); "
            "FreeCAD.saveParameter()",
        ],
        check=True,
        timeout=180,
    )


if __name__ == "__main__":
    main()
