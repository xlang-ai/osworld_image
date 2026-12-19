"""Verify an image-built metric environment against the host's pinned manifest."""

import argparse
import hashlib
import json
from pathlib import Path

ROOT = Path("/opt/osworld/eval-venvs/dreamsim")
# Published with the image, outside the measured tree; its sha256 is pinned in
# the shared environment profile as dreamsim_runtime_manifest_sha256.
MANIFEST = "/opt/osworld/eval-venvs/dreamsim.manifest.json"


def digest(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def inventory(root):
    result = {}
    for p in sorted(Path(root).rglob("*")):
        if p.is_symlink() and p.is_dir():
            if not p.resolve().is_relative_to(Path(root).resolve()):
                raise ValueError("Directory link escapes metric runtime")
            link = str(p.readlink())
            result[p.relative_to(root).as_posix()] = {
                "sha256": hashlib.sha256(link.encode()).hexdigest(),
                "link": link,
            }
            continue
        if p.is_file():
            result[p.relative_to(root).as_posix()] = {
                "sha256": digest(p),
                "link": str(p.readlink()) if p.is_symlink() else None,
            }
        elif p.is_symlink():
            raise ValueError("Broken runtime link")
    return result


def validate_manifest(manifest):
    if (
        manifest.get("root") != str(ROOT)
        or manifest.get("schema") != "metric-runtime-1"
    ):
        raise ValueError("Unsupported metric runtime location/schema")
    files = manifest.get("files", {})
    if (
        not files
        or "bin/python" not in files
        or not any(p.startswith("weights/") for p in files)
    ):
        raise ValueError("Runtime manifest must include interpreter and weights")
    for name, entry in files.items():
        if (
            Path(name).is_absolute()
            or ".." in Path(name).parts
            or not isinstance(entry, dict)
        ):
            raise ValueError("Unsafe runtime manifest path")
        checksum = entry.get("sha256", "")
        if len(checksum) != 64 or any(c not in "0123456789abcdef" for c in checksum):
            raise ValueError("Invalid runtime hash")
    return manifest


def verify(manifest, root=ROOT):
    validate_manifest(manifest)
    actual = inventory(root)
    expected = manifest["files"]
    filtered = {
        k: v
        for k, v in actual.items()
        if k in expected or not ("__pycache__" in Path(k).parts and k.endswith(".pyc"))
    }
    if filtered != expected:
        raise ValueError("Metric runtime inventory changed; refuse evaluation")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Image-builder runtime inventory; run after provisioning and offline inference smoke"
    )
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    # Store the expected manifest on the controller, outside the measured tree.
    manifest = {
        "schema": "metric-runtime-1",
        "root": str(ROOT),
        "files": inventory(ROOT),
    }
    validate_manifest(manifest)
    with args.output.open("x") as target:
        json.dump(manifest, target, indent=2)
