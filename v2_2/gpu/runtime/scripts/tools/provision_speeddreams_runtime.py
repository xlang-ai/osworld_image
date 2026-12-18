"""Install the locked Speed Dreams runtime before baking a private Ubuntu AMI."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
from zipfile import ZipFile


FILES = {
    "engine": "speed-dreams-2.4.2-jammy.deb",
    "base_data": "speed-dreams-data-2.4.2.deb",
    "track": "nordschleife.zip",
    "car": "mpa12-murasama.zip",
    "virtualgl": "virtualgl_3.1.5_amd64.deb",
}


def digest(path):
    result = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(chunk)
    return result.hexdigest()


def verify_assets(assets, lock):
    for key, name in FILES.items():
        source = assets / name
        expected = lock[key]
        if source.stat().st_size != expected["size_bytes"]:
            raise ValueError(f"Wrong asset size: {name}")
        if digest(source) != expected["sha256"]:
            raise ValueError(f"Wrong asset checksum: {name}")


def extract_archive(source, destination):
    with ZipFile(source) as archive:
        for entry in archive.infolist():
            path = Path(entry.filename)
            if path.is_absolute() or ".." in path.parts:
                raise ValueError("Archive escapes destination")
            if stat.S_ISLNK(entry.external_attr >> 16):
                raise ValueError("Archive contains a symlink")
            if path.parts and path.parts[0] != source.stem:
                raise ValueError("Unexpected archive root")
        archive.extractall(destination)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--assets-dir", type=Path, required=True)
    parser.add_argument("--content-lock", type=Path, required=True)
    parser.add_argument("--receipt", type=Path, required=True)
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    lock = json.loads(args.content_lock.read_text())
    verify_assets(args.assets_dir, lock)
    if args.verify_only:
        print("All pinned assets verified")
        return
    if os.geteuid() != 0:
        raise ValueError("Installation requires root")
    env = dict(os.environ, DEBIAN_FRONTEND="noninteractive")
    subprocess.run(["apt-get", "update", "-qq"], check=True, env=env)
    subprocess.run(
        [
            "apt-get",
            "install",
            "-y",
            "--no-upgrade",
            str((args.assets_dir / FILES["base_data"]).resolve()),
            str((args.assets_dir / FILES["engine"]).resolve()),
            str((args.assets_dir / FILES["virtualgl"]).resolve()),
            "mesa-utils",
            "xdotool",
            "wmctrl",
        ],
        check=True,
        env=env,
    )
    data = Path("/usr/share/games/speed-dreams-2")
    for key, relative in (("track", "tracks/road"), ("car", "cars/models")):
        target = data / relative
        target.mkdir(parents=True, exist_ok=True)
        extract_archive(args.assets_dir / FILES[key], target)
    packages = subprocess.check_output(
        ["dpkg-query", "-W", "-f=${binary:Package}\t${Version}\n"], text=True
    )
    args.receipt.parent.mkdir(parents=True, exist_ok=True)
    args.receipt.with_suffix(".packages.tsv").write_text(packages)
    args.receipt.write_text(
        json.dumps(
            {
                "content_lock_sha256": digest(args.content_lock),
                "assets": {
                    key: {"filename": name, "sha256": digest(args.assets_dir / name)}
                    for key, name in FILES.items()
                },
                "packages_sha256": digest(args.receipt.with_suffix(".packages.tsv")),
                "binary": "/usr/games/speed-dreams-2",
                "data_dir": str(data),
            },
            indent=2,
        )
        + "\n"
    )
    print("Runtime installed; cold-boot desktop and save/evaluate acceptance required")


if __name__ == "__main__":
    main()
