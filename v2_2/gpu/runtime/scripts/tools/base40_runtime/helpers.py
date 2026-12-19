"""Helpers and fail-closed validators for Base 40 FlightGear + APT provisioning."""

from __future__ import annotations

import argparse
from collections.abc import Iterable, Mapping, Sequence
import hashlib
import importlib
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Any

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_FG_APP_KEY = "flightgear-2024.1.7-linux-amd64.AppImage"
_FG_DATA_KEY = "FlightGear-2024.1.7-data.txz"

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


def _load_base39_apt_guard() -> Any:
    guard_path = (
        Path(__file__).resolve().parents[1] / "offline_desktop_runtime/apt_guard.py"
    )
    spec = importlib.util.spec_from_file_location("base39_apt_guard_shared", guard_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Unable to load Base 39 apt_guard from {guard_path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def check_apt_simulate(
    spec: Mapping[str, Any],
    simulate_output: str,
    held_packages: Iterable[str],
) -> dict[str, Any]:
    """Fail closed if APT would remove any package or touch any held/protected package."""
    guard = _load_base39_apt_guard()
    return guard.validate_apt_simulate(
        simulate_output,
        held_packages,
        spec.get("protected_holds", []),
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


def build_flightgear_receipt(
    manifest: Mapping[str, Any],
    *,
    root_override: Path | None = None,
) -> dict[str, Any]:
    """Build the /opt/osworld/flightgear-runtime.json payload matching task_3_022."""
    files = manifest["files"]
    app_entry = files[_FG_APP_KEY]
    data_entry = files[_FG_DATA_KEY]
    for name, entry in ((_FG_APP_KEY, app_entry), (_FG_DATA_KEY, data_entry)):
        if not _SHA256_RE.match(str(entry["sha256"])):
            raise ValueError(f"Invalid sha256 in FlightGear manifest for {name}")
        if not isinstance(entry["bytes"], int) or entry["bytes"] <= 0:
            raise ValueError(f"Invalid byte size in FlightGear manifest for {name}")

    root_path = Path(root_override or manifest["install_root"])
    appdir_path = root_path / manifest["appdir_relpath"]
    apprun_path = root_path / manifest["apprun_relpath"]
    fgdata_path = root_path / manifest["fgdata_relpath"]

    return {
        "schema": "osworld-flightgear-runtime-v1",
        "version": str(manifest["version"]),
        "root": str(root_path),
        "appdir": str(appdir_path),
        "apprun": str(apprun_path),
        "fgdata": str(fgdata_path),
        "appimage_sha256": str(app_entry["sha256"]),
        "fgdata_sha256": str(data_entry["sha256"]),
        "hf_source": {
            "repo_id": str(manifest["repo_id"]),
            "repo_type": str(manifest["repo_type"]),
            "revision": str(manifest["revision"]),
        },
        "files": {
            _FG_APP_KEY: {
                "path": str(app_entry["path"]),
                "bytes": int(app_entry["bytes"]),
                "sha256": str(app_entry["sha256"]),
            },
            _FG_DATA_KEY: {
                "path": str(data_entry["path"]),
                "bytes": int(data_entry["bytes"]),
                "sha256": str(data_entry["sha256"]),
            },
        },
    }


def _check_owner_readonly(path: Path, expected_uid: int, label: str) -> None:
    if path.is_symlink() or not path.exists():
        raise ValueError(f"Invalid preinstalled FlightGear {label}: {path}")
    st = path.stat()
    if st.st_uid != expected_uid or (st.st_mode & 0o022) != 0:
        raise ValueError(
            f"Preinstalled FlightGear {label} must be owned by uid {expected_uid} "
            f"and not group/world writable: {path}"
        )


def validate_flightgear_runtime(
    root: Path,
    receipt: Path,
    manifest: Mapping[str, Any],
    *,
    expected_uid: int = 0,
) -> dict[str, str]:
    """Validate preinstalled FlightGear tree with task_3_022's exact invariants."""
    root = Path(root)
    receipt = Path(receipt)
    _check_owner_readonly(root, expected_uid, "root")
    _check_owner_readonly(receipt, expected_uid, "receipt")
    if not root.is_dir() or not receipt.is_file():
        raise ValueError("Preinstalled FlightGear root/receipt types are invalid")

    resolved_root = root.resolve()
    data = json.loads(receipt.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Preinstalled FlightGear receipt must be a JSON object")
    if Path(data["root"]).resolve() != resolved_root:
        raise ValueError("Preinstalled FlightGear receipt root mismatch")

    expected_app_sha = manifest["files"][_FG_APP_KEY]["sha256"]
    expected_data_sha = manifest["files"][_FG_DATA_KEY]["sha256"]
    if (
        data.get("appimage_sha256") != expected_app_sha
        or data.get("fgdata_sha256") != expected_data_sha
    ):
        raise ValueError(
            "Preinstalled FlightGear receipt checksums do not match manifest"
        )

    apprun = Path(data["apprun"])
    if not apprun.is_file():
        raise ValueError("Preinstalled FlightGear AppRun not found")
    resolved_apprun = apprun.resolve()
    if not resolved_apprun.is_relative_to(resolved_root):
        raise ValueError("Preinstalled FlightGear AppRun escapes runtime root")
    _check_owner_readonly(resolved_apprun, expected_uid, "AppRun")
    if not os.access(resolved_apprun, os.X_OK):
        raise ValueError("Preinstalled FlightGear AppRun is not executable")

    fgdata = Path(data["fgdata"])
    if not fgdata.is_dir():
        raise ValueError("Preinstalled FlightGear FGData directory not found")
    resolved_fgdata = fgdata.resolve()
    if not resolved_fgdata.is_relative_to(resolved_root):
        raise ValueError("Preinstalled FlightGear FGData escapes runtime root")
    _check_owner_readonly(resolved_fgdata, expected_uid, "FGData")

    for rel_file in manifest.get("required_fgdata_files", ["Airports/apt.dat.gz"]):
        if not (resolved_fgdata / rel_file).is_file():
            raise ValueError(f"Preinstalled FlightGear FGData missing file: {rel_file}")
    for rel_dir in manifest.get("required_fgdata_dirs", ["Video"]):
        if not (resolved_fgdata / rel_dir).is_dir():
            raise ValueError(f"Preinstalled FlightGear FGData missing dir: {rel_dir}")

    return {
        "root": str(resolved_root),
        "receipt": str(receipt.resolve()),
        "apprun": str(resolved_apprun),
        "fgdata": str(resolved_fgdata),
        "appimage_sha256": expected_app_sha,
        "fgdata_sha256": expected_data_sha,
    }


def verify_preserved_distro_python() -> dict[str, Any]:
    """Verify Base 39 Ubuntu 22.04 distro Python 3.10 packages remain intact."""
    for mod_name in PRESERVED_DISTRO_IMPORTS:
        importlib.import_module(mod_name)
    return {
        "python": sys.executable,
        "verified_distro_imports": list(PRESERVED_DISTRO_IMPORTS),
    }


def _run(cmd: list[str]) -> str:
    return subprocess.check_output(cmd, text=True).strip()


def write_base40_receipt(
    spec_dir: Path,
    fg_receipt_path: Path,
    base40_receipt_path: Path,
) -> dict[str, Any]:
    """Inspect live installed Base 40 state and write /opt/osworld/base40-flightgear-apt-runtime.json."""
    apt_spec = json.loads((spec_dir / "apt-packages.json").read_text(encoding="utf-8"))
    all_apt = sorted(set(apt_spec["pinned_and_held"]) | set(apt_spec["ensure_present"]))
    apt_versions = dict(
        line.split("\t", 1)
        for line in _run(
            ["dpkg-query", "-W", "-f=${Package}\t${Version}\n", *all_apt]
        ).splitlines()
        if "\t" in line
    )

    st = os.statvfs("/")
    payload = {
        "schema": "osworld-gpu-base40-flightgear-apt-v1",
        "apt_packages": apt_versions,
        "flightgear_runtime_receipt": str(fg_receipt_path),
        "flightgear_runtime_receipt_sha256": sha256_file(fg_receipt_path),
        "root_fs_gib": {
            "total": round((st.f_blocks * st.f_frsize) / (1024**3), 2),
            "used": round(((st.f_blocks - st.f_bfree) * st.f_frsize) / (1024**3), 2),
            "avail": round((st.f_bavail * st.f_frsize) / (1024**3), 2),
        },
    }
    base40_receipt_path.parent.mkdir(parents=True, exist_ok=True)
    base40_receipt_path.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return payload


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_sim = sub.add_parser("check-simulate")
    p_sim.add_argument("--spec", type=Path, required=True)
    p_sim.add_argument("--simulate-file", type=Path, required=True)
    p_sim.add_argument("--holds-file", type=Path, required=True)

    p_verify_archive = sub.add_parser("verify-archive")
    p_verify_archive.add_argument("--manifest", type=Path, required=True)
    p_verify_archive.add_argument("--name", required=True)
    p_verify_archive.add_argument("--path", type=Path, required=True)

    p_fg_receipt = sub.add_parser("write-flightgear-receipt")
    p_fg_receipt.add_argument("--manifest", type=Path, required=True)
    p_fg_receipt.add_argument("--target", type=Path, required=True)
    p_fg_receipt.add_argument("--root", type=Path, default=None)

    p_fg_val = sub.add_parser("validate-flightgear")
    p_fg_val.add_argument("--manifest", type=Path, required=True)
    p_fg_val.add_argument("--root", type=Path, required=True)
    p_fg_val.add_argument("--receipt", type=Path, required=True)
    p_fg_val.add_argument("--expected-uid", type=int, default=0)

    sub.add_parser("verify-distro-python")

    p_b40 = sub.add_parser("write-base40-receipt")
    p_b40.add_argument("--spec-dir", type=Path, required=True)
    p_b40.add_argument("--fg-receipt", type=Path, required=True)
    p_b40.add_argument("--target", type=Path, required=True)

    args = parser.parse_args(argv)

    if args.cmd == "check-simulate":
        spec = json.loads(args.spec.read_text(encoding="utf-8"))
        sim_text = args.simulate_file.read_text(encoding="utf-8")
        held_lines = [
            line.strip()
            for line in args.holds_file.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        result = check_apt_simulate(spec, sim_text, held_lines)
        print(json.dumps(result, indent=2))
        if not result["ok"]:
            for violation in result["violations"]:
                print(f"ERROR: {violation}", file=sys.stderr)
            return 1
        return 0

    if args.cmd == "verify-archive":
        manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
        entry = manifest["files"][args.name]
        verify_archive_file(args.path, int(entry["bytes"]), str(entry["sha256"]))
        print(f"verified {args.name}: {entry['bytes']} bytes sha256={entry['sha256']}")
        return 0

    if args.cmd == "write-flightgear-receipt":
        manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
        payload = build_flightgear_receipt(manifest, root_override=args.root)
        args.target.parent.mkdir(parents=True, exist_ok=True)
        args.target.write_text(
            json.dumps(payload, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        return 0

    if args.cmd == "validate-flightgear":
        manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
        validated = validate_flightgear_runtime(
            args.root,
            args.receipt,
            manifest,
            expected_uid=args.expected_uid,
        )
        print(json.dumps(validated, indent=2, sort_keys=True))
        return 0

    if args.cmd == "verify-distro-python":
        print(json.dumps(verify_preserved_distro_python(), indent=2, sort_keys=True))
        return 0

    if args.cmd == "write-base40-receipt":
        payload = write_base40_receipt(args.spec_dir, args.fg_receipt, args.target)
        print(json.dumps(payload, indent=2, sort_keys=True))
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
