"""Helpers and fail-closed validators for Base 41 runtime provisioning (Godot 4.7.2-stable, legacy gnome-calls cleanup, GNOME Calls 42.0, rental Docker images, and isolated JaamSim 2026-08)."""

from __future__ import annotations

import argparse
from collections.abc import Iterable, Mapping, Sequence
import hashlib
import importlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from typing import Any

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_DEBIAN_PKG_RE = re.compile(r"^[a-z0-9][a-z0-9+.-]*$")
_GODOT_ARCHIVE_KEY = "godot-runtime.tar.zst"
_JAAMSIM_ARCHIVE_KEY = "runtime.tar.gz"
_RENTAL_PHONE_ARCHIVE_KEY = "gnome-calls-42.0-runtime.tar.gz"
LEGACY_GNOME_CALLS_ABSENT_PATHS: tuple[str, ...] = (
    "/usr/bin/gnome-calls",
    "/etc/xdg/autostart/org.gnome.Calls-daemon.desktop",
    "/usr/share/dbus-1/services/org.gnome.Calls.service",
    "/usr/share/applications/org.gnome.Calls.desktop",
)

PRESERVED_DISTRO_IMPORTS: tuple[str, ...] = (
    "geopandas",
    "rasterio",
    "fiona",
    "shapely",
    "pyproj",
    "scipy",
    "PIL.Image",
    "PIL.ImageTk",
)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_archive_file(path: Path, expected_bytes: int, expected_sha256: str) -> None:
    if not path.is_file():
        raise FileNotFoundError(f"Missing archive: {path}")
    actual_bytes = path.stat().st_size
    if actual_bytes != expected_bytes:
        raise ValueError(
            f"Size mismatch for {path.name}: got {actual_bytes}, expected {expected_bytes}"
        )
    actual_sha = sha256_file(path)
    if actual_sha != expected_sha256:
        raise ValueError(
            f"SHA-256 mismatch for {path.name}: got {actual_sha}, expected {expected_sha256}"
        )


_SPEEDDREAMS_MODULES = {
    "lib/librobottools.so": (
        93528,
        "d9bb6eca543224a6d51885d862fef6123fdd5d012a3dd752497bc0a281fd56f7",
    ),
    "modules/racing/standardgame.so": (
        272536,
        "68a307b235e5b40e47eff4c50edd479d9953620e4ff0dd28860dd6cf21424f75",
    ),
}


def install_speeddreams_modules(
    assets: Path, library_root: Path, receipt: Path
) -> dict[str, Any]:
    """Stage the Base 41 modules for the inherited Speed Dreams 2.4.2 runtime."""
    destinations = [library_root / path for path in _SPEEDDREAMS_MODULES]
    for destination in destinations:
        if not destination.is_file():
            raise FileNotFoundError(
                f"Missing inherited Speed Dreams module: {destination}"
            )

    with tempfile.TemporaryDirectory(
        prefix=".osworld-speeddreams-", dir=library_root
    ) as tmp:
        stage = Path(tmp)
        modules = []
        for relative_path, (size, digest) in _SPEEDDREAMS_MODULES.items():
            destination = library_root / relative_path
            staged = stage / destination.name
            shutil.copyfile(assets / destination.name, staged)
            verify_archive_file(staged, size, digest)
            staged.chmod(0o755)
            modules.append((staged, destination, digest))

        # Resolve the patched modules together before replacing the installed pair.
        link_env = os.environ | {"LD_LIBRARY_PATH": f"{stage}:{library_root / 'lib'}"}
        for staged, _, _ in modules:
            check = subprocess.run(
                ["ldd", str(staged)],
                env=link_env,
                text=True,
                capture_output=True,
                check=False,
            )
            if check.returncode or "not found" in check.stdout:
                raise ValueError(
                    f"Unresolved Speed Dreams dependencies for {staged.name}: "
                    f"{check.stdout}{check.stderr}"
                )
        for staged, destination, _ in modules:
            staged.replace(destination)

    payload = {
        "version": "finish-and-assists-v1",
        "module_sha256": {str(path): digest for _, path, digest in modules},
    }
    receipt.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    receipt.chmod(0o644)
    return payload


def count_regular_files(root: Path) -> int:
    total = 0
    for dirpath, _dirnames, filenames in os.walk(root, followlinks=False):
        base = Path(dirpath)
        for name in filenames:
            entry = base / name
            if not entry.is_symlink() and entry.is_file():
                total += 1
    return total


def build_godot_receipt(
    manifest: Mapping[str, Any],
    *,
    root_override: Path | None = None,
) -> dict[str, Any]:
    """Build the /opt/osworld/godot-runtime.json payload matching task_3_099."""
    archive_entry = manifest["files"][_GODOT_ARCHIVE_KEY]
    if not _SHA256_RE.match(str(archive_entry["sha256"])):
        raise ValueError("Invalid sha256 in Godot manifest")
    if not isinstance(archive_entry["bytes"], int) or archive_entry["bytes"] <= 0:
        raise ValueError("Invalid byte size in Godot manifest")
    if not isinstance(archive_entry["files"], int) or archive_entry["files"] <= 0:
        raise ValueError("Invalid file count in Godot manifest")

    root_path = Path(root_override or manifest["install_root"])
    binary_path = root_path / manifest["binary_relpath"]
    templates_path = root_path / manifest["templates_relpath"]
    docs_path = root_path / manifest["docs_relpath"]

    return {
        "schema": "osworld-godot-runtime-v1",
        "version": str(manifest["version"]),
        "template_version": str(manifest["template_version"]),
        "root": str(root_path),
        "binary": str(binary_path),
        "export_templates": str(templates_path),
        "docs": str(docs_path),
        "archive_sha256": str(archive_entry["sha256"]),
        "archive_bytes": int(archive_entry["bytes"]),
        "archive_files": int(archive_entry["files"]),
        "symlinks": [str(p) for p in manifest.get("symlinks", [])],
        "hf_source": {
            "repo_id": str(manifest["repo_id"]),
            "repo_type": str(manifest["repo_type"]),
            "revision": str(manifest["revision"]),
        },
        "files": {
            _GODOT_ARCHIVE_KEY: {
                "path": str(archive_entry["path"]),
                "bytes": int(archive_entry["bytes"]),
                "sha256": str(archive_entry["sha256"]),
                "files": int(archive_entry["files"]),
            }
        },
    }


def _check_owner_readonly(
    path: Path, expected_uid: int, label: str, *, runtime_name: str = "Godot"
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


def validate_rental_docker_images(
    manifest: Mapping[str, Any],
    inspected_ids: Mapping[str, str],
) -> dict[str, Any]:
    """Verify every pinned task_2_020 Docker image tag matches its allowed digest set."""
    bundles = manifest["offline_images"]["bundles"]
    verified_images: dict[str, str] = {}
    bundle_summaries: dict[str, dict[str, Any]] = {}
    missing: list[str] = []
    mismatched: list[str] = []

    for bundle_name, bundle in bundles.items():
        if not _SHA256_RE.match(str(bundle["sha256"])):
            raise ValueError(f"Invalid sha256 in rental bundle {bundle_name!r}")
        if not isinstance(bundle["bytes"], int) or bundle["bytes"] <= 0:
            raise ValueError(f"Invalid byte size in rental bundle {bundle_name!r}")
        bundle_tags: list[str] = []
        for tag, allowed_ids in bundle["images"].items():
            actual = (inspected_ids.get(tag) or "").strip()
            if not actual:
                missing.append(tag)
            elif actual not in set(allowed_ids):
                mismatched.append(f"{tag}={actual}")
            else:
                verified_images[tag] = actual
                bundle_tags.append(tag)
        bundle_summaries[bundle_name] = {
            "path": str(bundle["path"]),
            "bytes": int(bundle["bytes"]),
            "sha256": str(bundle["sha256"]),
            "revision": str(bundle["revision"]),
            "tags": sorted(bundle_tags),
        }

    if missing or mismatched:
        raise ValueError(
            "Rental Docker image verification failed: "
            f"missing={sorted(missing)}, mismatched={sorted(mismatched)}"
        )

    return {
        "schema": "osworld-rental-docker-images-v1",
        "image_count": len(verified_images),
        "images": verified_images,
        "bundles": bundle_summaries,
    }


def validate_godot_runtime(
    root: Path,
    receipt: Path,
    manifest: Mapping[str, Any],
    *,
    expected_uid: int = 0,
    check_file_count: bool = True,
) -> dict[str, Any]:
    """Validate preinstalled Godot tree with task_3_099's exact invariants."""
    root = Path(root)
    receipt = Path(receipt)
    _check_owner_readonly(root, expected_uid, "root")
    _check_owner_readonly(receipt, expected_uid, "receipt")
    if not root.is_dir() or not receipt.is_file():
        raise ValueError("Preinstalled Godot root/receipt types are invalid")

    resolved_root = root.resolve()
    data = json.loads(receipt.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Preinstalled Godot receipt must be a JSON object")
    if Path(data["root"]).resolve() != resolved_root:
        raise ValueError("Preinstalled Godot receipt root mismatch")

    archive_entry = manifest["files"][_GODOT_ARCHIVE_KEY]
    expected_sha = str(archive_entry["sha256"])
    expected_files = int(archive_entry["files"])
    if data.get("archive_sha256") != expected_sha:
        raise ValueError("Preinstalled Godot receipt checksum does not match manifest")
    if data.get("version") != str(manifest["version"]) or data.get(
        "template_version"
    ) != str(manifest["template_version"]):
        raise ValueError("Preinstalled Godot receipt version does not match manifest")

    binary = Path(data["binary"])
    if not binary.is_file():
        raise ValueError("Preinstalled Godot binary not found")
    resolved_binary = binary.resolve()
    if not resolved_binary.is_relative_to(resolved_root):
        raise ValueError("Preinstalled Godot binary escapes runtime root")
    _check_owner_readonly(resolved_binary, expected_uid, "binary")
    if not os.access(resolved_binary, os.X_OK):
        raise ValueError("Preinstalled Godot binary is not executable")

    templates = Path(data["export_templates"])
    if not templates.is_dir():
        raise ValueError("Preinstalled Godot export_templates directory not found")
    resolved_templates = templates.resolve()
    if not resolved_templates.is_relative_to(resolved_root):
        raise ValueError("Preinstalled Godot export_templates escapes runtime root")
    _check_owner_readonly(resolved_templates, expected_uid, "export_templates")

    for rel_file in manifest.get(
        "required_template_files", ["linux_release.x86_64", "linux_debug.x86_64"]
    ):
        tpl_file = resolved_templates / rel_file
        if not tpl_file.is_file():
            raise ValueError(f"Preinstalled Godot missing export template: {rel_file}")
        _check_owner_readonly(tpl_file, expected_uid, f"template {rel_file}")

    docs = Path(data["docs"])
    if not docs.is_dir():
        raise ValueError("Preinstalled Godot docs directory not found")
    resolved_docs = docs.resolve()
    if not resolved_docs.is_relative_to(resolved_root):
        raise ValueError("Preinstalled Godot docs escapes runtime root")
    _check_owner_readonly(resolved_docs, expected_uid, "docs")
    if not any(resolved_docs.iterdir()):
        raise ValueError("Preinstalled Godot docs directory is empty")

    actual_files = count_regular_files(resolved_root)
    if check_file_count and actual_files != expected_files:
        raise ValueError(
            f"Preinstalled Godot file count mismatch: got {actual_files}, expected {expected_files}"
        )

    return {
        "root": str(resolved_root),
        "receipt": str(receipt.resolve()),
        "binary": str(resolved_binary),
        "export_templates": str(resolved_templates),
        "docs": str(resolved_docs),
        "version": str(manifest["version"]),
        "template_version": str(manifest["template_version"]),
        "archive_sha256": expected_sha,
        "files": actual_files,
    }


def verify_preserved_distro_python() -> dict[str, Any]:
    """Verify Base 39/40 Ubuntu 22.04 distro Python 3.10 packages remain intact."""
    for mod_name in PRESERVED_DISTRO_IMPORTS:
        importlib.import_module(mod_name)
    return {
        "python": sys.executable,
        "verified_distro_imports": list(PRESERVED_DISTRO_IMPORTS),
    }


def parse_dpkg_depends(raw_depends: str) -> list[str]:
    """Parse dpkg Pre-Depends/Depends expressions into sorted unique package names."""
    pkgs: set[str] = set()
    for clause in re.split(r"[,|]", raw_depends or ""):
        token = re.sub(r"\([^)]*\)", "", clause).strip()
        if not token:
            continue
        name = token.split(":", 1)[0].strip()
        if name and _DEBIAN_PKG_RE.match(name):
            pkgs.add(name)
    return sorted(pkgs)


def validate_apt_purge_simulate(
    simulate_output: str,
    target_package: str,
    *,
    protected_holds: Iterable[str] = (),
) -> dict[str, Any]:
    """Fail closed unless `apt-get remove --purge --simulate` ONLY purges target_package."""
    holds = {p.strip() for p in protected_holds if p.strip()} - {target_package}
    purged: list[str] = []
    removed: list[str] = []
    installed: list[str] = []
    configured: list[str] = []
    errors: list[str] = []

    for raw_line in (simulate_output or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("E:"):
            errors.append(line)
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        action, pkg = parts[0], parts[1].split(":", 1)[0]
        if action == "Purg":
            purged.append(pkg)
        elif action == "Remv":
            removed.append(pkg)
        elif action == "Inst":
            installed.append(pkg)
        elif action == "Conf":
            configured.append(pkg)

    if errors:
        raise ValueError(f"APT purge simulation reported errors: {errors}")
    if installed or configured:
        raise ValueError(
            "APT purge simulation unexpectedly installs/configures packages: "
            f"inst={installed}, conf={configured}"
        )
    unexpected_removed = sorted(set(removed) - {target_package})
    unexpected_purged = sorted(set(purged) - {target_package})
    if unexpected_removed or unexpected_purged:
        raise ValueError(
            f"APT purge simulation would touch packages other than {target_package!r}: "
            f"removed={unexpected_removed}, purged={unexpected_purged}"
        )
    touched_holds = sorted((set(purged) | set(removed)) & holds)
    if touched_holds:
        raise ValueError(
            f"APT purge simulation would touch protected held packages: {touched_holds}"
        )
    if target_package not in purged:
        raise ValueError(
            f"APT purge simulation did not plan to purge {target_package!r}: "
            f"purged={purged}, removed={removed}"
        )
    return {
        "target": target_package,
        "purged": sorted(set(purged)),
        "removed": sorted(set(removed)),
    }


def validate_preserved_holds(
    pre_holds: Iterable[str],
    post_holds: Iterable[str],
    *,
    unheld_package: str,
) -> dict[str, Any]:
    """Verify APT hold set changed solely by unholding unheld_package."""
    pre_set = {p.strip() for p in pre_holds if p.strip()}
    post_set = {p.strip() for p in post_holds if p.strip()}
    expected = pre_set - {unheld_package}
    missing = sorted(expected - post_set)
    added = sorted(post_set - expected)
    if missing or added:
        raise ValueError(
            f"APT hold drift detected after unholding {unheld_package!r}: "
            f"missing={missing}, added={added}"
        )
    return {
        "unheld": unheld_package,
        "preserved_holds_count": len(post_set),
    }


def build_gnome_calls_cleanup_summary(
    *,
    removed_version: str,
    preserved_manual_deps: Iterable[str],
) -> dict[str, Any]:
    """Build structured receipt data for legacy distro gnome-calls removal."""
    deps = sorted({p.strip() for p in preserved_manual_deps if p.strip()})
    return {
        "removed_package": "gnome-calls",
        "removed_version": removed_version.strip(),
        "already_absent": not bool(removed_version.strip()),
        "preserved_deps_count": len(deps),
        "preserved_deps": deps,
        "verified_absent_paths": list(LEGACY_GNOME_CALLS_ABSENT_PATHS),
    }


def write_base41_receipt(
    base40_receipt_path: Path,
    godot_receipt_path: Path,
    base41_receipt_path: Path,
    *,
    gnome_calls_cleanup_path: Path | None = None,
    jaamsim_receipt_path: Path | None = None,
    rental_phone_receipt_path: Path | None = None,
    rental_docker_receipt_path: Path | None = None,
    speeddreams_receipt_path: Path | None = None,
) -> dict[str, Any]:
    """Write cumulative /opt/osworld/base41-runtime.json chaining on Base 40."""
    if not base40_receipt_path.is_file():
        raise FileNotFoundError(f"Missing Base 40 receipt: {base40_receipt_path}")
    if not godot_receipt_path.is_file():
        raise FileNotFoundError(f"Missing Godot receipt: {godot_receipt_path}")

    godot_data = json.loads(godot_receipt_path.read_text(encoding="utf-8"))
    components: dict[str, Any] = {
        "godot": {
            "version": str(godot_data["version"]),
            "template_version": str(godot_data["template_version"]),
            "root": str(godot_data["root"]),
            "receipt": str(godot_receipt_path),
            "receipt_sha256": sha256_file(godot_receipt_path),
        }
    }
    if gnome_calls_cleanup_path is not None:
        if not gnome_calls_cleanup_path.is_file():
            raise FileNotFoundError(
                f"Missing gnome-calls cleanup summary: {gnome_calls_cleanup_path}"
            )
        components["gnome_calls_cleanup"] = json.loads(
            gnome_calls_cleanup_path.read_text(encoding="utf-8")
        )
    if jaamsim_receipt_path is not None:
        if not jaamsim_receipt_path.is_file():
            raise FileNotFoundError(f"Missing JaamSim receipt: {jaamsim_receipt_path}")
        jaamsim_data = json.loads(jaamsim_receipt_path.read_text(encoding="utf-8"))
        components["jaamsim"] = {
            "version": str(jaamsim_data["version"]),
            "root": str(jaamsim_data["root"]),
            "launcher": str(jaamsim_data["launcher"]),
            "receipt": str(jaamsim_receipt_path),
            "receipt_sha256": sha256_file(jaamsim_receipt_path),
        }
    if rental_phone_receipt_path is not None:
        if not rental_phone_receipt_path.is_file():
            raise FileNotFoundError(
                f"Missing rental-phone receipt: {rental_phone_receipt_path}"
            )
        rp_data = json.loads(rental_phone_receipt_path.read_text(encoding="utf-8"))
        components["rental_phone"] = {
            "version": str(rp_data["version"]),
            "root": str(rp_data["root"]),
            "binary": str(rp_data["binary"]),
            "receipt": str(rental_phone_receipt_path),
            "receipt_sha256": sha256_file(rental_phone_receipt_path),
        }
    if rental_docker_receipt_path is not None:
        if not rental_docker_receipt_path.is_file():
            raise FileNotFoundError(
                f"Missing rental Docker receipt: {rental_docker_receipt_path}"
            )
        rd_data = json.loads(rental_docker_receipt_path.read_text(encoding="utf-8"))
        components["rental_docker_images"] = {
            "image_count": int(rd_data["image_count"]),
            "bundles": sorted(rd_data["bundles"].keys()),
            "receipt": str(rental_docker_receipt_path),
            "receipt_sha256": sha256_file(rental_docker_receipt_path),
        }
    if speeddreams_receipt_path is not None:
        data = json.loads(speeddreams_receipt_path.read_text(encoding="utf-8"))
        components["speeddreams_official_race"] = {
            "version": data["version"],
            "receipt": str(speeddreams_receipt_path),
            "receipt_sha256": sha256_file(speeddreams_receipt_path),
        }
    st = os.statvfs("/")
    payload = {
        "schema": "osworld-gpu-base41-runtime-v1",
        "parent_receipt": str(base40_receipt_path),
        "parent_receipt_sha256": sha256_file(base40_receipt_path),
        "components": components,
        "root_fs_gib": {
            "total": round((st.f_blocks * st.f_frsize) / (1024**3), 2),
            "used": round(((st.f_blocks - st.f_bfree) * st.f_frsize) / (1024**3), 2),
            "avail": round((st.f_bavail * st.f_frsize) / (1024**3), 2),
        },
    }
    base41_receipt_path.parent.mkdir(parents=True, exist_ok=True)
    base41_receipt_path.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return payload


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_verify_archive = sub.add_parser("verify-archive")
    p_verify_archive.add_argument("--manifest", type=Path, required=True)
    p_verify_archive.add_argument("--name", required=True)
    p_verify_archive.add_argument("--path", type=Path, required=True)

    p_verify_nested = sub.add_parser("verify-file-entry")
    p_verify_nested.add_argument("--manifest", type=Path, required=True)
    p_verify_nested.add_argument("--section", required=True)
    p_verify_nested.add_argument("--name", required=True)
    p_verify_nested.add_argument("--path", type=Path, required=True)

    p_extract = sub.add_parser("safe-extract-tar")
    p_extract.add_argument("--archive", type=Path, required=True)
    p_extract.add_argument("--dest", type=Path, required=True)
    p_extract.add_argument("--required-prefix", default=None)

    p_godot_receipt = sub.add_parser("write-godot-receipt")
    p_godot_receipt.add_argument("--manifest", type=Path, required=True)
    p_godot_receipt.add_argument("--target", type=Path, required=True)
    p_godot_receipt.add_argument("--root", type=Path, default=None)

    p_godot_val = sub.add_parser("validate-godot")
    p_godot_val.add_argument("--manifest", type=Path, required=True)
    p_godot_val.add_argument("--root", type=Path, required=True)
    p_godot_val.add_argument("--receipt", type=Path, required=True)
    p_godot_val.add_argument("--expected-uid", type=int, default=0)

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

    p_rd_val = sub.add_parser("validate-rental-docker-images")
    p_rd_val.add_argument("--manifest", type=Path, required=True)
    p_rd_val.add_argument("--target", type=Path, required=True)

    sub.add_parser("verify-distro-python")

    p_parse_deps = sub.add_parser("parse-depends")
    p_parse_deps.add_argument("--raw", required=True)

    p_purge_sim = sub.add_parser("check-purge-simulate")
    p_purge_sim.add_argument("--target", required=True)
    p_purge_sim.add_argument("--simulate-file", type=Path, required=True)
    p_purge_sim.add_argument("--holds-file", type=Path, required=True)

    p_holds = sub.add_parser("check-preserved-holds")
    p_holds.add_argument("--pre-holds-file", type=Path, required=True)
    p_holds.add_argument("--post-holds-file", type=Path, required=True)
    p_holds.add_argument("--unheld", required=True)

    p_calls_summary = sub.add_parser("write-gnome-calls-cleanup-summary")
    p_calls_summary.add_argument("--removed-version", default="")
    p_calls_summary.add_argument("--target", type=Path, required=True)
    p_calls_summary.add_argument("preserved_deps", nargs="*")

    p_sd = sub.add_parser("install-speeddreams-modules")
    p_sd.add_argument("--assets", type=Path, required=True)
    p_sd.add_argument("--library-root", type=Path, required=True)
    p_sd.add_argument("--target", type=Path, required=True)

    p_b41 = sub.add_parser("write-base41-receipt")
    p_b41.add_argument("--base40-receipt", type=Path, required=True)
    p_b41.add_argument("--godot-receipt", type=Path, required=True)
    p_b41.add_argument("--gnome-calls-cleanup", type=Path, default=None)
    p_b41.add_argument("--jaamsim-receipt", type=Path, default=None)
    p_b41.add_argument("--rental-phone-receipt", type=Path, default=None)
    p_b41.add_argument("--rental-docker-receipt", type=Path, default=None)
    p_b41.add_argument("--speeddreams-receipt", type=Path)
    p_b41.add_argument("--target", type=Path, required=True)

    args = parser.parse_args(argv)

    if args.cmd == "verify-archive":
        manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
        entry = manifest["files"][args.name]
        verify_archive_file(args.path, int(entry["bytes"]), str(entry["sha256"]))
        print(f"verified {args.name}: {entry['bytes']} bytes sha256={entry['sha256']}")
        return 0

    if args.cmd == "verify-file-entry":
        manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
        section = manifest[args.section]
        if "files" in section and args.name in section["files"]:
            entry = section["files"][args.name]
        else:
            entry = section["bundles"][args.name]
        verify_archive_file(args.path, int(entry["bytes"]), str(entry["sha256"]))
        print(
            f"verified {args.section}/{args.name}: {entry['bytes']} bytes sha256={entry['sha256']}"
        )
        return 0

    if args.cmd == "safe-extract-tar":
        count = safe_extract_tar_gz(
            args.archive, args.dest, required_prefix=args.required_prefix
        )
        print(f"extracted {count} files from {args.archive.name} into {args.dest}")
        return 0

    if args.cmd == "write-godot-receipt":
        manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
        payload = build_godot_receipt(manifest, root_override=args.root)
        args.target.parent.mkdir(parents=True, exist_ok=True)
        args.target.write_text(
            json.dumps(payload, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        return 0

    if args.cmd == "validate-godot":
        manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
        validated = validate_godot_runtime(
            args.root,
            args.receipt,
            manifest,
            expected_uid=args.expected_uid,
        )
        print(json.dumps(validated, indent=2, sort_keys=True))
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

    if args.cmd == "validate-rental-docker-images":
        manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
        inspected: dict[str, str] = {}
        for bundle in manifest["offline_images"]["bundles"].values():
            for tag in bundle["images"]:
                proc = subprocess.run(
                    ["docker", "image", "inspect", "--format", "{{.Id}}", tag],
                    text=True,
                    capture_output=True,
                    check=False,
                )
                if proc.returncode == 0 and proc.stdout.strip():
                    inspected[tag] = proc.stdout.strip()
        payload = validate_rental_docker_images(manifest, inspected)
        args.target.parent.mkdir(parents=True, exist_ok=True)
        args.target.write_text(
            json.dumps(payload, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        print(json.dumps(payload, indent=2, sort_keys=True))
        return 0

    if args.cmd == "verify-distro-python":
        print(json.dumps(verify_preserved_distro_python(), indent=2, sort_keys=True))
        return 0

    if args.cmd == "parse-depends":
        for pkg in parse_dpkg_depends(args.raw):
            print(pkg)
        return 0

    if args.cmd == "check-purge-simulate":
        holds = args.holds_file.read_text(encoding="utf-8").splitlines()
        result = validate_apt_purge_simulate(
            args.simulate_file.read_text(encoding="utf-8"),
            args.target,
            protected_holds=holds,
        )
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0

    if args.cmd == "check-preserved-holds":
        result = validate_preserved_holds(
            args.pre_holds_file.read_text(encoding="utf-8").splitlines(),
            args.post_holds_file.read_text(encoding="utf-8").splitlines(),
            unheld_package=args.unheld,
        )
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0

    if args.cmd == "write-gnome-calls-cleanup-summary":
        payload = build_gnome_calls_cleanup_summary(
            removed_version=args.removed_version,
            preserved_manual_deps=args.preserved_deps,
        )
        args.target.parent.mkdir(parents=True, exist_ok=True)
        args.target.write_text(
            json.dumps(payload, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        return 0

    if args.cmd == "install-speeddreams-modules":
        payload = install_speeddreams_modules(
            args.assets, args.library_root, args.target
        )
        print(json.dumps(payload, indent=2, sort_keys=True))
        return 0

    if args.cmd == "write-base41-receipt":
        payload = write_base41_receipt(
            args.base40_receipt,
            args.godot_receipt,
            args.target,
            gnome_calls_cleanup_path=args.gnome_calls_cleanup,
            jaamsim_receipt_path=args.jaamsim_receipt,
            rental_phone_receipt_path=args.rental_phone_receipt,
            rental_docker_receipt_path=args.rental_docker_receipt,
            speeddreams_receipt_path=args.speeddreams_receipt,
        )
        print(json.dumps(payload, indent=2, sort_keys=True))
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
