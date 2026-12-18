"""Extract and validate the CPU GNOME Calls and JaamSim runtimes."""

from __future__ import annotations

import argparse
from collections.abc import Mapping, Sequence
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import tarfile
from typing import Any

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_JAAMSIM_ARCHIVE_KEY = "runtime.tar.gz"
_RENTAL_PHONE_ARCHIVE_KEY = "gnome-calls-42.0-runtime.tar.gz"


def _check_owner_readonly(
    path: Path, expected_uid: int, label: str, *, runtime_name: str
) -> None:
    if path.is_symlink() or not path.exists():
        raise ValueError(f"Invalid preinstalled {runtime_name} {label}: {path}")
    st = path.stat()
    if st.st_uid != expected_uid or (st.st_mode & 0o022) != 0:
        raise ValueError(
            f"Preinstalled {runtime_name} {label} must be owned by uid {expected_uid} "
            f"and not group/world writable: {path}"
        )


def safe_extract_tar_gz(
    archive_path: Path,
    dest_dir: Path,
    *,
    required_prefix: str | None = None,
) -> int:
    """Safely extract regular files and directories from a .tar.gz archive."""
    dest_root = dest_dir.resolve()
    dest_root.mkdir(parents=True, exist_ok=True)
    extracted = 0
    with tarfile.open(archive_path, "r:gz") as tf:
        members = tf.getmembers()
        for member in members:
            raw_name = member.name.strip()
            if not raw_name or raw_name in {".", "./"}:
                continue
            rel = PurePosixPath(raw_name)
            if (
                rel.is_absolute()
                or ".." in rel.parts
                or not (member.isfile() or member.isdir())
            ):
                raise ValueError(f"Unsafe archive member: {member.name}")
            if required_prefix is not None and rel.parts[0] != required_prefix:
                raise ValueError(
                    f"Archive member {member.name!r} outside required prefix {required_prefix!r}"
                )
        for member in members:
            raw_name = member.name.strip()
            if not raw_name or raw_name in {".", "./"}:
                continue
            rel = PurePosixPath(raw_name)
            target = (dest_root / Path(*rel.parts)).resolve()
            if target != dest_root and not target.is_relative_to(dest_root):
                raise ValueError(f"Archive member escapes destination: {member.name}")
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                src = tf.extractfile(member)
                if src is None:
                    raise ValueError(
                        f"Missing payload for archive member: {member.name}"
                    )
                with src, target.open("wb") as out_fh:
                    for chunk in iter(lambda: src.read(1024 * 1024), b""):
                        out_fh.write(chunk)
                os.chmod(target, 0o755 if (member.mode & 0o111) else 0o644)
                extracted += 1
    return extracted


def build_jaamsim_receipt(
    manifest: Mapping[str, Any],
    *,
    root_override: Path | None = None,
    launcher_override: Path | None = None,
) -> dict[str, Any]:
    """Build the /opt/osworld/jaamsim-runtime.json payload for task_3_085."""
    archive_entry = manifest["files"][_JAAMSIM_ARCHIVE_KEY]
    if not _SHA256_RE.match(str(archive_entry["sha256"])):
        raise ValueError("Invalid sha256 in JaamSim manifest")
    if not isinstance(archive_entry["bytes"], int) or archive_entry["bytes"] <= 0:
        raise ValueError("Invalid byte size in JaamSim manifest")

    root_path = Path(root_override or manifest["install_root"])
    java_path = root_path / manifest["java_relpath"]
    jar_path = root_path / manifest["jar_relpath"]
    launcher_path = Path(launcher_override or manifest["launcher_path"])

    return {
        "schema": "osworld-jaamsim-runtime-v1",
        "version": str(manifest["version"]),
        "root": str(root_path),
        "java_bin": str(java_path),
        "jaamsim_jar": str(jar_path),
        "launcher": str(launcher_path),
        "archive_sha256": str(archive_entry["sha256"]),
        "archive_bytes": int(archive_entry["bytes"]),
        "hf_source": {
            "repo_id": str(manifest["repo_id"]),
            "repo_type": str(manifest["repo_type"]),
            "revision": str(manifest["revision"]),
        },
        "files": {
            _JAAMSIM_ARCHIVE_KEY: {
                "path": str(archive_entry["path"]),
                "bytes": int(archive_entry["bytes"]),
                "sha256": str(archive_entry["sha256"]),
            }
        },
    }


def validate_jaamsim_runtime(
    root: Path,
    receipt: Path,
    manifest: Mapping[str, Any],
    *,
    launcher: Path | None = None,
    expected_uid: int = 0,
) -> dict[str, Any]:
    """Validate preinstalled isolated JaamSim 2026-08 + OpenJDK 21 JRE tree."""
    root = Path(root)
    receipt = Path(receipt)
    _check_owner_readonly(root, expected_uid, "root", runtime_name="JaamSim")
    _check_owner_readonly(receipt, expected_uid, "receipt", runtime_name="JaamSim")
    if not root.is_dir() or not receipt.is_file():
        raise ValueError("Preinstalled JaamSim root/receipt types are invalid")

    resolved_root = root.resolve()
    data = json.loads(receipt.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Preinstalled JaamSim receipt must be a JSON object")
    if Path(data["root"]).resolve() != resolved_root:
        raise ValueError("Preinstalled JaamSim receipt root mismatch")

    archive_entry = manifest["files"][_JAAMSIM_ARCHIVE_KEY]
    expected_sha = str(archive_entry["sha256"])
    if data.get("archive_sha256") != expected_sha:
        raise ValueError(
            "Preinstalled JaamSim receipt checksum does not match manifest"
        )
    if data.get("version") != str(manifest["version"]):
        raise ValueError("Preinstalled JaamSim receipt version does not match manifest")

    java_bin = Path(data["java_bin"])
    if not java_bin.is_file():
        raise ValueError("Preinstalled JaamSim private java binary not found")
    resolved_java = java_bin.resolve()
    if not resolved_java.is_relative_to(resolved_root):
        raise ValueError("Preinstalled JaamSim java binary escapes runtime root")
    _check_owner_readonly(
        resolved_java, expected_uid, "java_bin", runtime_name="JaamSim"
    )
    if not os.access(resolved_java, os.X_OK):
        raise ValueError("Preinstalled JaamSim java binary is not executable")

    jar_path = Path(data["jaamsim_jar"])
    if not jar_path.is_file():
        raise ValueError("Preinstalled JaamSim JAR not found")
    resolved_jar = jar_path.resolve()
    if not resolved_jar.is_relative_to(resolved_root):
        raise ValueError("Preinstalled JaamSim JAR escapes runtime root")
    _check_owner_readonly(
        resolved_jar, expected_uid, "jaamsim_jar", runtime_name="JaamSim"
    )

    launcher_path = Path(launcher or data["launcher"])
    if not launcher_path.is_file():
        raise ValueError("Preinstalled JaamSim launcher not found")
    _check_owner_readonly(
        launcher_path, expected_uid, "launcher", runtime_name="JaamSim"
    )
    if not os.access(launcher_path, os.X_OK):
        raise ValueError("Preinstalled JaamSim launcher is not executable")

    return {
        "root": str(resolved_root),
        "receipt": str(receipt.resolve()),
        "java_bin": str(resolved_java),
        "jaamsim_jar": str(resolved_jar),
        "launcher": str(launcher_path.resolve()),
        "version": str(manifest["version"]),
        "archive_sha256": expected_sha,
    }


def build_rental_phone_receipt(
    manifest: Mapping[str, Any],
    *,
    root_override: Path | None = None,
) -> dict[str, Any]:
    """Build /opt/osworld/rental-phone-runtime.json for preinstalled GNOME Calls 42.0."""
    gc = manifest["gnome_calls"]
    archive_entry = gc["files"][_RENTAL_PHONE_ARCHIVE_KEY]
    if not _SHA256_RE.match(str(archive_entry["sha256"])):
        raise ValueError("Invalid sha256 in rental phone manifest")
    if not isinstance(archive_entry["bytes"], int) or archive_entry["bytes"] <= 0:
        raise ValueError("Invalid byte size in rental phone manifest")

    root_path = Path(root_override or gc["install_root"])
    return {
        "schema": "osworld-rental-phone-runtime-v1",
        "version": str(gc["version"]),
        "root": str(root_path),
        "binary": str(root_path / gc["binary_relpath"]),
        "launcher": str(root_path / gc["launcher_relpath"]),
        "archive_sha256": str(archive_entry["sha256"]),
        "archive_bytes": int(archive_entry["bytes"]),
        "hf_source": {
            "repo_id": str(gc["repo_id"]),
            "repo_type": str(gc["repo_type"]),
            "revision": str(gc["revision"]),
        },
        "files": {
            _RENTAL_PHONE_ARCHIVE_KEY: {
                "path": str(archive_entry["path"]),
                "bytes": int(archive_entry["bytes"]),
                "sha256": str(archive_entry["sha256"]),
            }
        },
    }


def check_rental_phone_shared_libs(root: Path) -> list[str]:
    """Check ELF targets under /opt/rental-phone with ldd and return missing libs."""
    root = Path(root)
    env = dict(os.environ, LD_LIBRARY_PATH=str(root / "lib"))
    targets = [root / "bin/gnome-calls"]
    lib_root = root / "lib"
    if lib_root.is_dir():
        targets.extend(
            sorted(
                p for p in lib_root.rglob("*.so*") if p.is_file() and not p.is_symlink()
            )
        )
    missing: list[str] = []
    for target in targets:
        if not target.is_file():
            missing.append(f"{target}: missing file")
            continue
        with target.open("rb") as fh:
            if fh.read(4) != b"\x7fELF":
                continue
        proc = subprocess.run(
            ["ldd", str(target)], env=env, text=True, capture_output=True, check=False
        )
        out = (proc.stdout or "") + (proc.stderr or "")
        if proc.returncode != 0 and "not a dynamic executable" not in out:
            missing.append(f"{target}: ldd failed ({proc.returncode})")
            continue
        for line in out.splitlines():
            if "=> not found" in line:
                missing.append(f"{target}: {line.strip()}")
    return missing


def validate_rental_phone_runtime(
    root: Path,
    receipt: Path,
    manifest: Mapping[str, Any],
    *,
    expected_uid: int = 0,
    check_ldd: bool = False,
) -> dict[str, Any]:
    """Validate preinstalled /opt/rental-phone tree and receipt."""
    gc = manifest["gnome_calls"]
    root = Path(root)
    receipt = Path(receipt)
    _check_owner_readonly(root, expected_uid, "root", runtime_name="rental-phone")
    _check_owner_readonly(receipt, expected_uid, "receipt", runtime_name="rental-phone")
    if not root.is_dir() or not receipt.is_file():
        raise ValueError("Preinstalled rental-phone root/receipt types are invalid")

    resolved_root = root.resolve()
    data = json.loads(receipt.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Preinstalled rental-phone receipt must be a JSON object")
    if Path(data["root"]).resolve() != resolved_root:
        raise ValueError("Preinstalled rental-phone receipt root mismatch")

    archive_entry = gc["files"][_RENTAL_PHONE_ARCHIVE_KEY]
    expected_sha = str(archive_entry["sha256"])
    if data.get("archive_sha256") != expected_sha:
        raise ValueError(
            "Preinstalled rental-phone receipt checksum does not match manifest"
        )
    if data.get("version") != str(gc["version"]):
        raise ValueError(
            "Preinstalled rental-phone receipt version does not match manifest"
        )

    for key in ("binary", "launcher"):
        p = Path(data[key])
        if not p.is_file():
            raise ValueError(f"Preinstalled rental-phone {key} not found: {p}")
        resolved_p = p.resolve()
        if not resolved_p.is_relative_to(resolved_root):
            raise ValueError(f"Preinstalled rental-phone {key} escapes runtime root")
        _check_owner_readonly(
            resolved_p, expected_uid, key, runtime_name="rental-phone"
        )
        if not os.access(resolved_p, os.X_OK):
            raise ValueError(f"Preinstalled rental-phone {key} is not executable")

    missing_libs: list[str] = []
    if check_ldd:
        missing_libs = check_rental_phone_shared_libs(resolved_root)
        if missing_libs:
            raise ValueError(
                "Preinstalled rental-phone missing shared libraries: "
                + "; ".join(missing_libs[:5])
            )

    return {
        "root": str(resolved_root),
        "receipt": str(receipt.resolve()),
        "binary": str(Path(data["binary"]).resolve()),
        "launcher": str(Path(data["launcher"]).resolve()),
        "version": str(gc["version"]),
        "archive_sha256": expected_sha,
        "missing_libs": missing_libs,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_extract = sub.add_parser("safe-extract-tar")
    p_extract.add_argument("--archive", type=Path, required=True)
    p_extract.add_argument("--dest", type=Path, required=True)
    p_extract.add_argument("--required-prefix", default=None)

    p_jaam_receipt = sub.add_parser("write-jaamsim-receipt")
    p_jaam_receipt.add_argument("--manifest", type=Path, required=True)
    p_jaam_receipt.add_argument("--target", type=Path, required=True)
    p_jaam_receipt.add_argument("--root", type=Path, default=None)
    p_jaam_receipt.add_argument("--launcher", type=Path, default=None)

    p_jaam_val = sub.add_parser("validate-jaamsim")
    p_jaam_val.add_argument("--manifest", type=Path, required=True)
    p_jaam_val.add_argument("--root", type=Path, required=True)
    p_jaam_val.add_argument("--receipt", type=Path, required=True)
    p_jaam_val.add_argument("--launcher", type=Path, default=None)
    p_jaam_val.add_argument("--expected-uid", type=int, default=0)

    p_rp_receipt = sub.add_parser("write-rental-phone-receipt")
    p_rp_receipt.add_argument("--manifest", type=Path, required=True)
    p_rp_receipt.add_argument("--target", type=Path, required=True)
    p_rp_receipt.add_argument("--root", type=Path, default=None)

    p_rp_val = sub.add_parser("validate-rental-phone")
    p_rp_val.add_argument("--manifest", type=Path, required=True)
    p_rp_val.add_argument("--root", type=Path, required=True)
    p_rp_val.add_argument("--receipt", type=Path, required=True)
    p_rp_val.add_argument("--expected-uid", type=int, default=0)
    p_rp_val.add_argument("--check-ldd", action="store_true")

    args = parser.parse_args(argv)

    if args.cmd == "safe-extract-tar":
        count = safe_extract_tar_gz(
            args.archive, args.dest, required_prefix=args.required_prefix
        )
        print(f"extracted {count} files from {args.archive.name} into {args.dest}")
        return 0

    if args.cmd == "write-jaamsim-receipt":
        manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
        payload = build_jaamsim_receipt(
            manifest, root_override=args.root, launcher_override=args.launcher
        )
        args.target.parent.mkdir(parents=True, exist_ok=True)
        args.target.write_text(
            json.dumps(payload, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        return 0

    if args.cmd == "validate-jaamsim":
        manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
        validated = validate_jaamsim_runtime(
            args.root,
            args.receipt,
            manifest,
            launcher=args.launcher,
            expected_uid=args.expected_uid,
        )
        print(json.dumps(validated, indent=2, sort_keys=True))
        return 0

    if args.cmd == "write-rental-phone-receipt":
        manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
        payload = build_rental_phone_receipt(manifest, root_override=args.root)
        args.target.parent.mkdir(parents=True, exist_ok=True)
        args.target.write_text(
            json.dumps(payload, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        return 0

    if args.cmd == "validate-rental-phone":
        manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
        validated = validate_rental_phone_runtime(
            args.root,
            args.receipt,
            manifest,
            expected_uid=args.expected_uid,
            check_ldd=args.check_ldd,
        )
        print(json.dumps(validated, indent=2, sort_keys=True))
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
