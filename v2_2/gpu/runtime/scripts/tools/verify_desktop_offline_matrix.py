#!/usr/bin/env python3
"""Functional smoke verification for Base 39 offline desktop GPU images."""

from __future__ import annotations

import argparse
from collections.abc import Callable, Mapping, Sequence
import json
import os
from pathlib import Path
import subprocess
from typing import Any

Runner = Callable[..., subprocess.CompletedProcess[str]]

DEFAULT_SPEC_DIR = Path(__file__).resolve().parent / "offline_desktop_runtime"
DEFAULT_EVAL_VENVS_ROOT = Path("/opt/osworld/eval-venvs")
DEFAULT_LUANTI_ROOT = Path("/opt/osworld/luanti")

EVAL_VENV_SMOKE_PROBES: dict[str, str] = {
    "cad": "import OCP, pye57, pyquaternion",
    "common": "import openpyxl, pypdf, pptx, fitz, docx, PIL, pandas, scipy, yaml, bs4, lxml, httpx",
    "task3_013_viewer": "import moderngl, aiohttp, numpy, PIL",
    "task3_017": "import torch, cv2, faster_whisper, rapidocr_onnxruntime; assert '+cpu' in torch.__version__ or not torch.cuda.is_available(); assert float((torch.ones(4,4)@torch.ones(4,4)).sum())==64.0",
    "task3_025": "import torch, torchvision, lpips, matplotlib; assert '+cpu' in torch.__version__ or not torch.cuda.is_available(); assert float((torch.ones(2,2)@torch.ones(2,2)).sum())==8.0",
    "task3_033": "import numpy, PIL, scipy, huggingface_hub",
    "task3_037_analysis": "import cv2, numba, scipy, numpy as np; assert cv2.connectedComponentsWithStats(np.ones((4,4),dtype=np.uint8))[0]==2",
}


def run_cmd(
    argv: Sequence[str], *, timeout: int = 120, as_user: str | None = None
) -> subprocess.CompletedProcess[str]:
    cmd = (
        ["runuser", "-u", as_user, "--", *argv]
        if as_user and os.geteuid() == 0
        else list(argv)
    )
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def check_docker_daemon_json(
    docker_spec: Mapping[str, Any], daemon_path: Path = Path("/etc/docker/daemon.json")
) -> tuple[bool, str]:
    if not daemon_path.is_file():
        return False, f"Missing {daemon_path}"
    try:
        actual = json.loads(daemon_path.read_text(encoding="utf-8"))
    except Exception as exc:
        return False, f"Invalid JSON in {daemon_path}: {exc}"
    required = docker_spec["daemon_json"]
    if actual.get("storage-driver") == "overlay2":
        return False, "storage-driver='overlay2' conflicts with containerd image store"
    actual_features = actual.get("features") or {}
    for key, expected in (required.get("features") or {}).items():
        if actual_features.get(key) != expected:
            return False, f"features.{key}={actual_features.get(key)!r} != {expected!r}"
    actual_regs = set(actual.get("insecure-registries") or [])
    missing = [r for r in required["insecure-registries"] if r not in actual_regs]
    if missing:
        return False, f"Missing insecure-registries: {missing}"
    if actual.get("log-driver") != required["log-driver"]:
        return False, f"log-driver={actual.get('log-driver')!r}"
    return True, f"containerd-snapshotter=true, {len(actual_regs)} insecure-registries"


def check_docker_images(
    docker_spec: Mapping[str, Any], runner: Runner = run_cmd
) -> tuple[bool, str]:
    failures: list[str] = []
    for ref in docker_spec["remove_images"]:
        if runner(["docker", "image", "inspect", ref], timeout=20).returncode == 0:
            failures.append(f"retired EDA image still present: {ref}")

    fuxa_ref = docker_spec["pull_images"]["fuxa"]
    smoke = runner(
        ["docker", "run", "--rm", "--network", "none", fuxa_ref, "node", "-v"],
        timeout=60,
    )
    if smoke.returncode != 0 or not smoke.stdout.strip().startswith("v"):
        failures.append(f"fuxa --network none failed: {smoke.stderr.strip()[:120]}")

    for group in ("preserved_workplace_images", "preserved_meeting_images"):
        for label, ref in docker_spec[group].items():
            if runner(["docker", "image", "inspect", ref], timeout=20).returncode != 0:
                failures.append(f"missing {group}.{label}: {ref}")

    ok_msg = f"FUXA --network none ({smoke.stdout.strip()}), EDA absent, preserved OK"
    return (not failures, "; ".join(failures) or ok_msg)


def check_eval_venvs(
    *,
    user: str | None = "user",
    venvs_root: Path = DEFAULT_EVAL_VENVS_ROOT,
    runner: Runner = run_cmd,
) -> tuple[bool, str]:
    failures: list[str] = []
    for name, snippet in EVAL_VENV_SMOKE_PROBES.items():
        venv_dir = venvs_root / name
        py = venv_dir / "bin/python"
        if not py.is_file():
            failures.append(f"missing venv python: {py}")
            continue
        st = venv_dir.stat()
        if st.st_mode & 0o022:
            failures.append(f"venv writable by group/other: {venv_dir}")
        if os.geteuid() == 0 and st.st_uid != 0:
            failures.append(f"venv not root-owned: {venv_dir}")
        res = runner([str(py), "-I", "-B", "-c", snippet], timeout=300, as_user=user)
        if res.returncode != 0:
            failures.append(f"{name}: {res.stderr.strip()[:180]}")
    ok_msg = f"{len(EVAL_VENV_SMOKE_PROBES)} read-only eval venvs OK as user={user!r}"
    return (not failures, "; ".join(failures) or ok_msg)


def check_luanti(
    *,
    user: str | None = "user",
    luanti_root: Path = DEFAULT_LUANTI_ROOT,
    runner: Runner = run_cmd,
) -> tuple[bool, str]:
    failures: list[str] = []
    game_dir = luanti_root / "share/luanti/games/mineclonia"
    if not game_dir.is_dir():
        failures.append(f"missing Mineclonia game dir: {game_dir}")
    for binary in ("luanti", "luantiserver"):
        res = runner(
            [str(luanti_root / "bin" / binary), "--version"], timeout=30, as_user=user
        )
        out = (res.stdout or "") + (res.stderr or "")
        if res.returncode != 0 or "luajit" not in out.lower():
            failures.append(f"{binary} probe failed: {out.strip()[:120]}")
    return (not failures, "; ".join(failures) or "Luanti + LuaJIT + Mineclonia OK")


def check_disk_budget(
    min_free_gib: float, root: str = "/", statvfs_fn: Callable[[str], Any] = os.statvfs
) -> tuple[bool, str]:
    st = statvfs_fn(root)
    gib = 1024**3
    total = (st.f_blocks * st.f_frsize) / gib
    avail = (st.f_bavail * st.f_frsize) / gib
    used = ((st.f_blocks - st.f_bfree) * st.f_frsize) / gib
    if avail < min_free_gib:
        return False, f"Root free {avail:.1f} GiB < required {min_free_gib:.1f} GiB"
    return True, f"total={total:.1f} GiB, used={used:.1f} GiB, avail={avail:.1f} GiB"


def check_gpu_probes(
    *, user: str | None = "user", runner: Runner = run_cmd
) -> tuple[bool, str]:
    failures: list[str] = []
    smi = runner(
        ["nvidia-smi", "--query-gpu=name,driver_version", "--format=csv,noheader"],
        timeout=30,
    )
    if smi.returncode != 0 or not smi.stdout.strip():
        failures.append(f"nvidia-smi failed: {smi.stderr.strip()[:120]}")

    openmm = "import openmm; assert 'CUDA' in [openmm.Platform.getPlatform(i).getName() for i in range(openmm.Platform.getNumPlatforms())]"
    mgl = "import moderngl; c=moderngl.create_standalone_context(backend='egl'); print(c.info.get('GL_RENDERER')); c.release()"
    for label, venv, code in (
        ("biopharma OpenMM CUDA", "biopharma", openmm),
        ("openfe OpenMM CUDA", "openfe", openmm),
        ("moderngl EGL", "task3_013_viewer", mgl),
    ):
        py = f"/opt/osworld/eval-venvs/{venv}/bin/python"
        res = runner([py, "-I", "-B", "-c", code], timeout=60, as_user=user)
        if res.returncode != 0:
            failures.append(f"{label} failed: {res.stderr.strip()[:120]}")

    vgl = runner(
        "env DISPLAY=:0 /opt/VirtualGL/bin/vglrun -d egl glxinfo -B".split(),
        timeout=60,
        as_user=user,
    )
    out = vgl.stdout
    if (
        vgl.returncode
        or "OpenGL renderer string" not in out
        or "llvmpipe" in out.lower()
    ):
        failures.append(f"VirtualGL EGL failed: {(vgl.stderr or out).strip()[:120]}")
    ok_msg = f"OpenMM CUDA, moderngl EGL, VirtualGL EGL OK ({smi.stdout.strip()})"
    return (not failures, "; ".join(failures) or ok_msg)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--spec-dir", type=Path, default=DEFAULT_SPEC_DIR)
    parser.add_argument("--user", default="user")
    parser.add_argument("--min-free-gib", type=float, default=65.0)
    parser.add_argument("--require-gpu", action="store_true")
    parser.add_argument("--json-out", type=Path, default=None)
    args = parser.parse_args(argv)

    docker_spec = json.loads(
        (args.spec_dir / "docker-config.json").read_text(encoding="utf-8")
    )
    checks: list[tuple[str, Callable[[], tuple[bool, str]]]] = [
        ("docker_daemon_json", lambda: check_docker_daemon_json(docker_spec)),
        ("docker_images", lambda: check_docker_images(docker_spec)),
        ("eval_venvs", lambda: check_eval_venvs(user=args.user)),
        ("luanti", lambda: check_luanti(user=args.user)),
        ("disk_budget", lambda: check_disk_budget(args.min_free_gib)),
    ]
    if args.require_gpu:
        checks.append(("gpu_probes", lambda: check_gpu_probes(user=args.user)))

    results: list[dict[str, Any]] = []
    all_ok = True
    for name, fn in checks:
        try:
            passed, detail = fn()
        except Exception as exc:
            passed, detail = False, f"{type(exc).__name__}: {exc}"
        results.append({"name": name, "passed": passed, "detail": detail})
        print(f"[{'PASS' if passed else 'FAIL'}] {name:20s}: {detail}")
        all_ok = all_ok and passed

    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(
            json.dumps({"ok": all_ok, "checks": results}, indent=2) + "\n",
            encoding="utf-8",
        )
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
