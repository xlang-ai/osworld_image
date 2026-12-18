"""Export a self-contained v2.2 GPU Heavy builder tree for external repos."""

from __future__ import annotations

import argparse
from pathlib import Path
import shutil

import inputs

IGNORE = shutil.ignore_patterns(
    "__pycache__",
    "*.pyc",
    "manifest-*.json",
    "cold-*.json",
    "build",
    "manifests",
    "runtime",
)


def export(dest: Path) -> None:
    if dest.exists():
        raise ValueError(f"Destination already exists: {dest}")
    shutil.copytree(inputs.ROOT, dest, ignore=IGNORE)
    runtime = dest / "runtime"
    exported_names = []
    for line in (inputs.ROOT / "sources.sha256").read_text().splitlines():
        sha, name = line.split("  ", 1)
        src = inputs.resolve_source(name)
        if not src.is_file() or src.is_symlink() or inputs.digest(src) != sha:
            raise ValueError(f"Unreviewed source {name}")
        rel = (
            f"scripts/tools/{name.removeprefix('manifests/')}"
            if name.startswith("manifests/")
            else name
        )
        target = runtime / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, target)
        exported_names.append(rel)
    inputs.scrub_obs_requirements(runtime)
    lines = [
        f"{inputs.digest(runtime / rel)}  {rel}\n" for rel in sorted(exported_names)
    ]
    (dest / "sources.sha256").write_text("".join(lines), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "dest", type=Path, help="New output directory for standalone export"
    )
    args = parser.parse_args()
    export(args.dest)
    print(f"Exported standalone builder to {args.dest}")


if __name__ == "__main__":
    main()
