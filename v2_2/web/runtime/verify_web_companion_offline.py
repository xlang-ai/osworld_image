#!/usr/bin/env python3
"""Fail-closed verification suite for Web Companion v1 headless CPU AMI.

Runs both on the Builder (V2: --section base / all) and on fresh offline
cold clones (V3: --section clone-offline --require-offline) without internet.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable, Mapping, Sequence
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import urllib.request
from typing import Any

DEFAULT_SPEC_DIR = Path(__file__).resolve().parent / "web_companion_runtime"


def _load_l0_lock(spec_dir: Path):
    spec = importlib.util.spec_from_file_location(
        "web_companion_l0_lock", spec_dir / "l0_lock.py"
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run_cmd(
    argv: Sequence[str],
    *,
    timeout: int = 120,
    as_user: str | None = None,
    env: Mapping[str, str] | None = None,
    input_text: str | None = None,
) -> subprocess.CompletedProcess[str]:
    cmd = list(argv)
    if as_user and os.geteuid() == 0:
        cmd = ["runuser", "-u", as_user, "--", *cmd]
    full_env = dict(os.environ)
    if env:
        full_env.update(env)
    return subprocess.run(
        cmd,
        input=input_text,
        capture_output=True,
        text=True,
        timeout=timeout,
        env=full_env,
    )


def check_cloud_init_purged(
    runner: Callable[..., subprocess.CompletedProcess[str]] = run_cmd,
    *,
    etc_cloud: Path = Path("/etc/cloud"),
    var_cloud: Path = Path("/var/lib/cloud"),
    dhcp_network: Path = Path("/etc/systemd/network/10-ec2-dhcp.network"),
) -> tuple[bool, str]:
    failures: list[str] = []
    ci = runner(
        ["dpkg-query", "-W", "-f=${db:Status-Abbrev}", "cloud-init"], timeout=15
    )
    if ci.returncode == 0 and len(ci.stdout) >= 2 and ci.stdout[1] == "i":
        failures.append("cloud-init package is still installed")
    for path in (etc_cloud, var_cloud):
        if path.exists():
            failures.append(f"cloud-init residual path still exists: {path}")
    if not dhcp_network.is_file():
        failures.append(f"missing systemd-networkd EC2 DHCP config: {dhcp_network}")
    else:
        content = dhcp_network.read_text(encoding="utf-8")
        if (
            "DHCP=ipv4" not in content
            or "Name=en* eth* ens*" not in content
            or "UseHostname=no" not in content
        ):
            failures.append(f"unexpected content in {dhcp_network}")

    for unit in ("systemd-networkd.service", "systemd-resolved.service"):
        en = runner(["systemctl", "is-enabled", unit], timeout=15)
        if en.returncode != 0 or en.stdout.strip() != "enabled":
            failures.append(f"{unit} not enabled ({en.stdout.strip()!r})")

    if failures:
        return False, "; ".join(failures)
    return (
        True,
        "cloud-init purged, 10-ec2-dhcp.network present, networkd/resolved enabled",
    )


def check_ssh_hostkeys_and_grow_tools(
    runner: Callable[..., subprocess.CompletedProcess[str]] = run_cmd,
    *,
    hostkeys_unit: Path = Path("/etc/systemd/system/osworld-ssh-hostkeys.service"),
    authorized_keys: Path = Path("/home/user/.ssh/authorized_keys"),
    runtime_dir: Path = Path("/run/user/1000"),
    user: str = "user",
) -> tuple[bool, str]:
    failures: list[str] = []
    if not hostkeys_unit.is_file():
        failures.append(f"missing {hostkeys_unit}")
    else:
        txt = hostkeys_unit.read_text(encoding="utf-8")
        if (
            "ssh-keygen -A" not in txt
            or "ConditionPathExistsGlob=!/etc/ssh/ssh_host_*_key" not in txt
            or "ssh.service" not in txt
        ):
            failures.append(
                f"{hostkeys_unit} missing ssh-keygen -A, ConditionPathExistsGlob, or ssh.service"
            )
    en = runner(["systemctl", "is-enabled", "osworld-ssh-hostkeys.service"], timeout=15)
    if en.returncode != 0 or en.stdout.strip() != "enabled":
        failures.append(
            f"osworld-ssh-hostkeys.service not enabled ({en.stdout.strip()!r})"
        )

    uid_res = runner(["id", "-u", user], timeout=10)
    gid_res = runner(["id", "-g", user], timeout=10)
    if uid_res.returncode != 0 or uid_res.stdout.strip() != "1000":
        failures.append(f"expected {user} uid=1000, got {uid_res.stdout.strip()!r}")
    if gid_res.returncode != 0 or gid_res.stdout.strip() != "1000":
        failures.append(f"expected {user} gid=1000, got {gid_res.stdout.strip()!r}")

    linger_res = runner(
        ["loginctl", "show-user", user, "-p", "Linger", "--value"], timeout=15
    )
    if linger_res.returncode != 0 or linger_res.stdout.strip() != "yes":
        failures.append(
            f"expected loginctl Linger=yes for {user}, got {linger_res.stdout.strip()!r}"
        )
    if not runtime_dir.is_dir():
        failures.append(f"missing systemd user runtime dir: {runtime_dir}")

    if not authorized_keys.is_file() or authorized_keys.stat().st_size == 0:
        failures.append(f"missing or empty operator authorized_keys: {authorized_keys}")

    for tool in ("growpart", "resize2fs"):
        if shutil.which(tool) is None:
            failures.append(f"missing root-grow tool on PATH: {tool}")

    if failures:
        return False, "; ".join(failures)
    return (
        True,
        "uid/gid=1000 + linger + /run/user/1000, osworld-ssh-hostkeys enabled, authorized_keys & growpart/resize2fs OK",
    )


def check_ufw_inactive(
    runner: Callable[..., subprocess.CompletedProcess[str]] = run_cmd,
) -> tuple[bool, str]:
    if shutil.which("ufw") is None:
        return True, "ufw not installed (inactive)"
    status = runner(["ufw", "status"], timeout=15)
    out = (status.stdout or "") + (status.stderr or "")
    enabled = runner(["systemctl", "is-enabled", "ufw.service"], timeout=15)
    is_enabled = enabled.stdout.strip() == "enabled"
    if status.returncode == 0 and "Status: inactive" in out and not is_enabled:
        return True, "ufw inactive and service disabled"
    return (
        False,
        f"ufw must be inactive & disabled (rc={status.returncode}, out={out.strip()!r}, enabled={enabled.stdout.strip()!r})",
    )


def check_headless_pure(
    apt_spec: Mapping[str, Any],
    runner: Callable[..., subprocess.CompletedProcess[str]] = run_cmd,
    *,
    wait_dropin: Path = Path(
        "/etc/systemd/system/osworld.service.d/10-wait-for-display.conf"
    ),
    urlopen_fn: Callable[..., Any] = urllib.request.urlopen,
) -> tuple[bool, str]:
    failures: list[str] = []

    for pkg in apt_spec["forbidden_packages"]:
        res = runner(["dpkg-query", "-W", "-f=${db:Status-Abbrev}", pkg], timeout=15)
        if res.returncode == 0 and len(res.stdout) >= 2 and res.stdout[1] == "i":
            failures.append(f"forbidden package installed: {pkg}")

    if wait_dropin.exists():
        failures.append(
            f"X11 wait drop-in must not exist on headless companion: {wait_dropin}"
        )

    exec_pre = runner(
        ["systemctl", "show", "osworld", "-p", "ExecStartPre", "--value"], timeout=15
    )
    if exec_pre.stdout.strip():
        failures.append(
            f"osworld.service must have empty ExecStartPre, got {exec_pre.stdout.strip()!r}"
        )

    active = runner(["systemctl", "is-active", "osworld.service"], timeout=15)
    if active.returncode != 0 or active.stdout.strip() != "active":
        failures.append(f"osworld.service not active ({active.stdout.strip()!r})")

    try:
        with urlopen_fn("http://127.0.0.1:5000/platform", timeout=5) as resp:
            code = getattr(resp, "status", 200)
            if code != 200:
                failures.append(f"/platform returned HTTP {code}")
    except Exception as exc:
        failures.append(f"http://127.0.0.1:5000/platform unreachable: {exc}")

    nginx_en = runner(["systemctl", "is-enabled", "nginx.service"], timeout=15)
    nginx_act = runner(["systemctl", "is-active", "nginx.service"], timeout=15)
    if nginx_en.stdout.strip() == "enabled" or nginx_act.stdout.strip() == "active":
        failures.append(
            f"nginx must be disabled/inactive (enabled={nginx_en.stdout.strip()!r}, active={nginx_act.stdout.strip()!r})"
        )

    for gui_proc in ("Xorg", "gdm3", "gnome-shell"):
        pg = runner(["pgrep", "-x", gui_proc], timeout=10)
        if pg.returncode == 0:
            failures.append(f"unexpected GUI process running: {gui_proc}")

    if failures:
        return False, "; ".join(failures)
    return (
        True,
        "pure headless (0 forbidden pkgs, 0 GUI procs, osworld:5000 HTTP 200, nginx disabled)",
    )


def check_apt_packages(
    apt_spec: Mapping[str, Any],
    runner: Callable[..., subprocess.CompletedProcess[str]] = run_cmd,
) -> tuple[bool, str]:
    pkgs = sorted(apt_spec["pinned_and_held"])
    res = runner(
        ["dpkg-query", "-W", "-f=${db:Status-Abbrev}\t${Package}\t${Version}\n", *pkgs],
        timeout=30,
    )
    installed: dict[str, str] = {}
    for line in res.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) == 3 and len(parts[0]) >= 2 and parts[0][1] == "i":
            installed[parts[1]] = parts[2]
    failures: list[str] = []
    for pkg, expected in apt_spec["pinned_and_held"].items():
        actual = installed.get(pkg)
        if actual != expected:
            failures.append(f"{pkg}={actual!r} (expected {expected!r})")
    if failures:
        return False, "; ".join(failures)
    return True, f"All {len(installed)} pinned Web Companion APT packages verified"


def check_docker_daemon_and_runtime(
    docker_spec: Mapping[str, Any],
    *,
    user: str | None = "user",
    daemon_path: Path = Path("/etc/docker/daemon.json"),
    runner: Callable[..., subprocess.CompletedProcess[str]] = run_cmd,
) -> tuple[bool, str]:
    if not daemon_path.is_file():
        return False, f"Missing {daemon_path}"
    try:
        actual = json.loads(daemon_path.read_text(encoding="utf-8"))
    except Exception as exc:
        return False, f"Invalid JSON in {daemon_path}: {exc}"

    required = docker_spec["daemon_json"]
    if actual.get("storage-driver") == "overlay2":
        return (
            False,
            "storage-driver='overlay2' conflicts with Docker 29 containerd-snapshotter",
        )
    for k, v in (required.get("features") or {}).items():
        if (actual.get("features") or {}).get(k) != v:
            return (
                False,
                f"features.{k}={(actual.get('features') or {}).get(k)!r} != {v!r}",
            )
    actual_regs = set(actual.get("insecure-registries") or [])
    missing = [r for r in required["insecure-registries"] if r not in actual_regs]
    if missing:
        return False, f"Missing insecure-registries: {missing}"
    if actual.get("log-driver") != required["log-driver"]:
        return (
            False,
            f"log-driver={actual.get('log-driver')!r} != {required['log-driver']!r}",
        )

    info = runner(
        [
            "docker",
            "info",
            "--format",
            "{{.Driver}}|{{.DriverStatus}}|{{.ServerVersion}}",
        ],
        timeout=30,
        as_user=user,
    )
    if info.returncode != 0:
        return False, f"docker info as {user!r} failed: {info.stderr.strip()[:160]}"
    parts = info.stdout.strip().split("|")
    if (
        len(parts) < 3
        or parts[0] != "overlayfs"
        or "io.containerd.snapshotter.v1" not in parts[1]
    ):
        return False, f"Unexpected Docker driver/status: {info.stdout.strip()!r}"

    for sub in (["docker", "compose", "version"], ["docker", "buildx", "version"]):
        r = runner(sub, timeout=20, as_user=user)
        if r.returncode != 0:
            return False, f"{' '.join(sub)} failed: {r.stderr.strip()[:120]}"

    return (
        True,
        f"Docker {parts[2]} overlayfs/containerd-snapshotter + compose/buildx + {len(actual_regs)} insecure-registries OK",
    )


def check_l0_images(
    spec_dir: Path,
    lockfile: Path,
    *,
    registry_override: str = "",
    user: str | None = "user",
    runner: Callable[..., subprocess.CompletedProcess[str]] = run_cmd,
) -> tuple[bool, str]:
    mod = _load_l0_lock(spec_dir)
    lock = mod.normalize_l0_lock(json.loads(lockfile.read_text(encoding="utf-8")))
    failures: list[str] = []
    for entry in lock["images"]:
        pull_ref = mod.resolve_pull_ref(entry, registry_override)
        insp = runner(
            ["docker", "image", "inspect", pull_ref], timeout=30, as_user=user
        )
        if insp.returncode != 0:
            # Fallback to first canonical_tag if image was tagged without registry prefix.
            found = False
            for ctag in entry["canonical_tags"]:
                alt = runner(
                    ["docker", "image", "inspect", ctag], timeout=30, as_user=user
                )
                if alt.returncode == 0:
                    insp = alt
                    found = True
                    break
            if not found:
                failures.append(f"{entry['name']}: missing image ({pull_ref})")
                continue
        try:
            obj = json.loads(insp.stdout)[0]
        except Exception as exc:
            failures.append(f"{entry['name']}: invalid inspect JSON ({exc})")
            continue
        ok, detail = mod.verify_inspected_image(entry, obj)
        if not ok:
            failures.append(detail)
        expected_cfg = str(entry.get("config_id") or "")
        if expected_cfg and not mod.extract_config_id(obj) and os.geteuid() == 0:
            ctr_res = runner(
                ["ctr", "-n", "moby", "content", "get", entry["digest"]],
                timeout=20,
            )
            if ctr_res.returncode != 0 or not ctr_res.stdout.strip():
                failures.append(
                    f"{entry['name']}: failed to inspect OCI manifest via ctr for config_id "
                    f"(rc={ctr_res.returncode}): {ctr_res.stderr.strip()[:160]}"
                )
            else:
                try:
                    manifest = json.loads(ctr_res.stdout)
                    got_cfg = str(((manifest.get("config") or {}).get("digest")) or "")
                    if got_cfg != expected_cfg:
                        failures.append(
                            f"{entry['name']}: manifest config_id mismatch ({got_cfg!r} != {expected_cfg!r})"
                        )
                except Exception as exc:
                    failures.append(f"{entry['name']}: invalid manifest JSON ({exc})")
        for ctag in entry["canonical_tags"]:
            t_res = runner(
                ["docker", "image", "inspect", ctag], timeout=20, as_user=user
            )
            if t_res.returncode != 0:
                failures.append(f"{entry['name']}: missing canonical tag {ctag}")

    if failures:
        return False, "; ".join(failures)
    return (
        True,
        f"All {len(lock['images'])} L0 images verified with byte-exact diff_ids",
    )


def check_npc_stdlib(
    *,
    user: str | None = "user",
    runner: Callable[..., subprocess.CompletedProcess[str]] = run_cmd,
) -> tuple[bool, str]:
    res = runner(
        [
            "/usr/bin/python3",
            "-I",
            "-B",
            "-c",
            "import http.server, json, ssl, subprocess, threading, urllib.request; print('ok')",
        ],
        timeout=30,
        as_user=user,
    )
    if res.returncode != 0 or res.stdout.strip() != "ok":
        return False, f"python3 stdlib probe failed: {res.stderr.strip()[:160]}"
    return True, "system python3 stdlib ready for headless NPC server"


def check_phase_server_and_user_systemd(
    *,
    user: str | None = "user",
    venv_dir: Path = Path("/opt/osworld/codex-remote/venv"),
    runtime_dir: Path = Path("/run/user/1000"),
    require_root_owned: bool | None = None,
    runner: Callable[..., subprocess.CompletedProcess[str]] = run_cmd,
) -> tuple[bool, str]:
    failures: list[str] = []
    phase_python = venv_dir / "bin/python"
    if not phase_python.is_file() or not os.access(phase_python, os.X_OK):
        failures.append(
            f"missing or non-executable PHASE_SERVER_PYTHON: {phase_python}"
        )
    else:
        check_root = (
            os.geteuid() == 0 if require_root_owned is None else require_root_owned
        )
        if check_root:
            for path in (venv_dir, phase_python):
                st = path.stat()
                if st.st_uid != 0:
                    failures.append(f"{path} must be owned by root (uid={st.st_uid})")
                if st.st_mode & 0o022:
                    failures.append(
                        f"{path} must not be group/world-writable (mode={oct(st.st_mode)})"
                    )
        imp = runner(
            [
                str(phase_python),
                "-I",
                "-B",
                "-c",
                "import fastapi, httpx, uvicorn, pydantic; print('ok')",
            ],
            timeout=30,
            as_user=user,
        )
        if imp.returncode != 0 or imp.stdout.strip() != "ok":
            failures.append(
                f"PHASE_SERVER_PYTHON import probe failed (rc={imp.returncode}): {imp.stderr.strip()[:160]}"
            )

    bus_path = runtime_dir / "bus"
    if not bus_path.is_socket():
        failures.append(f"missing user D-Bus socket: {bus_path}")
    else:
        srun = runner(
            [
                "env",
                f"XDG_RUNTIME_DIR={runtime_dir}",
                f"DBUS_SESSION_BUS_ADDRESS=unix:path={bus_path}",
                "systemd-run",
                "--user",
                "--wait",
                "--",
                "true",
            ],
            timeout=30,
            as_user=user,
        )
        if srun.returncode != 0:
            failures.append(
                f"systemd-run --user failed (rc={srun.returncode}): {srun.stderr.strip()[:160]}"
            )

    if failures:
        return False, "; ".join(failures)
    return (
        True,
        f"{phase_python} imports (fastapi/httpx/uvicorn/pydantic) + {bus_path} + systemd-run --user OK",
    )


def check_hostname_and_sudo_clean(
    *,
    expected_hostname: str = "osworld-web-companion",
    user: str | None = "user",
    sudo_password: str | None = None,
    hostname_path: Path = Path("/etc/hostname"),
    hosts_path: Path = Path("/etc/hosts"),
    runner: Callable[..., subprocess.CompletedProcess[str]] = run_cmd,
) -> tuple[bool, str]:
    failures: list[str] = []
    if not hostname_path.is_file():
        failures.append(f"missing {hostname_path}")
    else:
        file_hn = hostname_path.read_text(encoding="utf-8").strip()
        if file_hn != expected_hostname:
            failures.append(
                f"{hostname_path} is {file_hn!r} (expected {expected_hostname!r})"
            )

    live_hn = runner(["hostname"], timeout=10)
    if live_hn.returncode != 0 or live_hn.stdout.strip() != expected_hostname:
        failures.append(
            f"live hostname is {live_hn.stdout.strip()!r} (expected {expected_hostname!r})"
        )

    if not hosts_path.is_file():
        failures.append(f"missing {hosts_path}")
    else:
        has_localhost = False
        has_companion = False
        for raw in hosts_path.read_text(encoding="utf-8").splitlines():
            line = raw.split("#", 1)[0].strip()
            if not line:
                continue
            tokens = line.split()
            if len(tokens) < 2:
                continue
            ip, names = tokens[0], set(tokens[1:])
            if ip == "127.0.0.1" and "localhost" in names:
                has_localhost = True
            if ip == "127.0.1.1" and expected_hostname in names:
                has_companion = True
        if not has_localhost:
            failures.append(f"{hosts_path} missing '127.0.0.1 localhost'")
        if not has_companion:
            failures.append(f"{hosts_path} missing '127.0.1.1 {expected_hostname}'")

    getent = runner(["getent", "hosts", expected_hostname], timeout=10)
    if getent.returncode != 0 or not getent.stdout.strip().startswith("127.0.1.1"):
        failures.append(
            f"getent hosts {expected_hostname} unexpected: rc={getent.returncode} out={getent.stdout.strip()!r}"
        )

    pw = (
        os.environ.get("OSWORLD_USER_PASSWORD", "osworld-public-evaluation")
        if sudo_password is None
        else sudo_password
    )
    sudo_res = runner(
        ["sudo", "-S", "-k", "-p", "", "true"],
        timeout=15,
        as_user=user,
        input_text=f"{pw}\n",
    )
    if sudo_res.returncode != 0:
        failures.append(
            f"sudo -S -k -p '' true failed as {user!r} (rc={sudo_res.returncode}): {sudo_res.stderr.strip()[:160]}"
        )
    elif sudo_res.stderr or sudo_res.stdout:
        failures.append(
            f"sudo produced unexpected output (stdout={sudo_res.stdout!r}, stderr={sudo_res.stderr!r})"
        )

    if failures:
        return False, "; ".join(failures)
    return (
        True,
        f"hostname={expected_hostname}, /etc/hosts 127.0.1.1 mapped, sudo stderr empty",
    )


def check_disk_budget(
    min_free_gib: float,
    root: str = "/",
    statvfs_fn: Callable[[str], Any] = os.statvfs,
) -> tuple[bool, str]:
    st = statvfs_fn(root)
    total = (st.f_blocks * st.f_frsize) / (1024**3)
    avail = (st.f_bavail * st.f_frsize) / (1024**3)
    used = ((st.f_blocks - st.f_bfree) * st.f_frsize) / (1024**3)
    if avail < min_free_gib:
        return (
            False,
            f"Root free space {avail:.1f} GiB < required {min_free_gib:.1f} GiB (used={used:.1f}, total={total:.1f})",
        )
    return True, f"total={total:.1f} GiB, used={used:.1f} GiB, avail={avail:.1f} GiB"


def check_clone_identity(
    runner: Callable[..., subprocess.CompletedProcess[str]] = run_cmd,
    *,
    machine_id_path: Path = Path("/etc/machine-id"),
    ssh_dir: Path = Path("/etc/ssh"),
) -> tuple[bool, str]:
    if not machine_id_path.is_file():
        return False, f"Missing {machine_id_path}"
    mid = machine_id_path.read_text(encoding="utf-8").strip()
    if len(mid) != 32 or any(c not in "0123456789abcdef" for c in mid):
        return False, f"Invalid /etc/machine-id: {mid!r}"
    missing_keys = [
        k
        for k in ("rsa", "ecdsa", "ed25519")
        if not (ssh_dir / f"ssh_host_{k}_key.pub").is_file()
    ]
    if missing_keys:
        return False, f"Missing regenerated SSH host keys: {missing_keys}"
    ssh_act = runner(["systemctl", "is-active", "ssh.service"], timeout=15)
    if ssh_act.returncode != 0 or ssh_act.stdout.strip() != "active":
        return False, f"ssh.service not active ({ssh_act.stdout.strip()!r})"
    failed = runner(["systemctl", "--failed", "--no-legend", "--plain"], timeout=15)
    failed_units = [l.strip() for l in failed.stdout.splitlines() if l.strip()]
    if failed_units:
        return False, f"Failed systemd units: {failed_units}"
    return (
        True,
        f"machine-id={mid}, SSH host keys (rsa/ecdsa/ed25519) + sshd active, 0 failed units",
    )


def check_aws_ntp(
    runner: Callable[..., subprocess.CompletedProcess[str]] = run_cmd,
    *,
    ntp_dropin: Path = Path("/etc/systemd/timesyncd.conf.d/osworld-aws-ntp.conf"),
    chrony_dropin: Path = Path("/etc/chrony/conf.d/osworld-aws-ntp.conf"),
    chrony_conf: Path = Path("/etc/chrony/chrony.conf"),
    require_sync: bool = False,
) -> tuple[bool, str]:
    """Verify AWS Link-Local NTP (169.254.169.123) config and active time sync."""
    failures: list[str] = []
    if not ntp_dropin.is_file():
        failures.append(f"missing AWS NTP drop-in: {ntp_dropin}")
    else:
        body = ntp_dropin.read_text(encoding="utf-8")
        if "NTP=169.254.169.123" not in body or "FallbackNTP=" not in body:
            failures.append(f"unexpected content in {ntp_dropin}")

    chrony_act = runner(["systemctl", "is-active", "chrony.service"], timeout=15)
    ts_act = runner(["systemctl", "is-active", "systemd-timesyncd.service"], timeout=15)
    using_chrony = chrony_act.returncode == 0 and chrony_act.stdout.strip() == "active"
    using_timesyncd = ts_act.returncode == 0 and ts_act.stdout.strip() == "active"

    if not using_chrony and not using_timesyncd:
        failures.append(
            f"no active NTP daemon (chrony={chrony_act.stdout.strip()!r}, timesyncd={ts_act.stdout.strip()!r})"
        )

    if using_chrony:
        if (
            not chrony_dropin.is_file()
            or "169.254.169.123" not in chrony_dropin.read_text(encoding="utf-8")
        ):
            failures.append(
                f"missing AWS Link-Local NTP chrony drop-in: {chrony_dropin}"
            )
        if chrony_conf.is_file():
            for line in chrony_conf.read_text(encoding="utf-8").splitlines():
                stripped = line.strip()
                if (
                    stripped
                    and not stripped.startswith("#")
                    and stripped.startswith("pool ")
                ):
                    failures.append(
                        f"public NTP pool still active in {chrony_conf}: {stripped!r}"
                    )

    daemon_name = "chrony" if using_chrony else "systemd-timesyncd"
    sync_detail = f"{daemon_name} active"
    if require_sync:
        td = runner(
            ["timedatectl", "show", "-p", "NTPSynchronized", "--value"], timeout=15
        )
        synced = td.stdout.strip()
        if synced != "yes":
            failures.append(f"NTPSynchronized={synced!r} (expected 'yes')")
        if using_chrony:
            src = runner(["chronyc", "-n", "sources"], timeout=15)
            if src.returncode != 0 or "169.254.169.123" not in src.stdout:
                failures.append(
                    f"chronyc -n sources missing 169.254.169.123: {src.stdout.strip()[:160]!r}"
                )
            sync_detail = f"chrony synced to 169.254.169.123 (NTPSynchronized={synced})"
        else:
            ts = runner(
                ["timedatectl", "show-timesync", "-p", "ServerAddress", "--value"],
                timeout=15,
            )
            srv = ts.stdout.strip()
            if srv and srv != "169.254.169.123":
                failures.append(f"unexpected NTP ServerAddress={srv!r}")
            sync_detail = f"timesyncd NTPSynchronized={synced}, ServerAddress={srv or '169.254.169.123'}"

    if failures:
        return False, "; ".join(failures)
    return True, f"AWS Link-Local NTP 169.254.169.123 OK ({sync_detail})"


def check_no_credentials(
    *,
    user: str = "user",
    paths: Sequence[Path] | None = None,
) -> tuple[bool, str]:
    """Fail closed if any AWS, Docker registry, or model credential exists on disk."""
    candidates = (
        list(paths)
        if paths is not None
        else [
            Path("/root/.docker/config.json"),
            Path(f"/home/{user}/.docker/config.json"),
            Path("/home/ubuntu/.docker/config.json"),
            Path("/root/.aws"),
            Path(f"/home/{user}/.aws"),
            Path("/home/ubuntu/.aws"),
            Path("/root/.codex/auth.json"),
            Path(f"/home/{user}/.codex/auth.json"),
            Path("/root/.claude"),
            Path(f"/home/{user}/.claude"),
            Path("/root/.gemini"),
            Path(f"/home/{user}/.gemini"),
            Path("/root/.cache/huggingface/token"),
            Path(f"/home/{user}/.cache/huggingface/token"),
        ]
    )
    leaks = [str(p) for p in candidates if p.exists()]
    if paths is None:
        tmp_dir = Path("/tmp")
        if tmp_dir.is_dir():
            for pattern in ("web-docker-auth*", "relay-docker-auth*"):
                for match in sorted(tmp_dir.glob(pattern)):
                    leaks.append(str(match))
    if leaks:
        return False, f"Credential artifacts present: {leaks}"
    return True, f"0 credential artifacts across {len(candidates)} checked paths"


def check_offline_isolation(
    *,
    urlopen_fn: Callable[..., Any] = urllib.request.urlopen,
) -> tuple[bool, str]:
    """Verify offline isolation: IMDS and public HTTPS egress must be blocked."""
    leaks: list[str] = []
    for label, url in (
        ("IMDS", "http://169.254.169.254/latest/meta-data/"),
        ("public-ip-https", "https://1.1.1.1/"),
        ("public-host-https", "https://pypi.org/simple/"),
    ):
        try:
            with urlopen_fn(url, timeout=5):
                leaks.append(f"{label} unexpectedly reachable ({url})")
        except Exception:
            pass
    if leaks:
        return False, "; ".join(leaks)
    return (
        True,
        "IMDS, https://1.1.1.1/, and https://pypi.org/simple/ all unreachable (offline confirmed)",
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--section",
        choices=("base", "images", "clone-offline", "all"),
        default="all",
    )
    parser.add_argument("--spec-dir", type=Path, default=DEFAULT_SPEC_DIR)
    parser.add_argument("--lockfile", type=Path, default=None)
    parser.add_argument("--registry-override", default="")
    parser.add_argument("--user", default="user")
    parser.add_argument("--min-free-gib", type=float, default=40.0)
    parser.add_argument("--require-offline", action="store_true")
    parser.add_argument("--json-out", type=Path, default=None)
    args = parser.parse_args(argv)

    apt_spec = json.loads(
        (args.spec_dir / "apt-packages.json").read_text(encoding="utf-8")
    )
    docker_spec = json.loads(
        (args.spec_dir / "docker-config.json").read_text(encoding="utf-8")
    )

    checks: list[tuple[str, Callable[[], tuple[bool, str]]]] = []
    if args.section in ("base", "all", "clone-offline"):
        checks.extend(
            [
                ("cloud_init_purged", check_cloud_init_purged),
                ("ssh_hostkeys_unit", check_ssh_hostkeys_and_grow_tools),
                ("ufw_inactive", check_ufw_inactive),
                ("headless_pure", lambda: check_headless_pure(apt_spec)),
                ("apt_packages", lambda: check_apt_packages(apt_spec)),
                (
                    "docker_daemon_and_runtime",
                    lambda: check_docker_daemon_and_runtime(
                        docker_spec, user=args.user
                    ),
                ),
                ("npc_stdlib_ready", lambda: check_npc_stdlib(user=args.user)),
                (
                    "phase_server_and_user_systemd",
                    lambda: check_phase_server_and_user_systemd(user=args.user),
                ),
                (
                    "hostname_and_sudo_clean",
                    lambda: check_hostname_and_sudo_clean(user=args.user),
                ),
                (
                    "aws_ntp",
                    lambda: check_aws_ntp(
                        require_sync=(args.section == "clone-offline")
                    ),
                ),
                ("disk_budget", lambda: check_disk_budget(args.min_free_gib)),
            ]
        )
    if args.section in ("images", "all", "clone-offline") and args.lockfile is not None:
        checks.append(
            (
                "l0_images_diff_ids",
                lambda: check_l0_images(
                    args.spec_dir,
                    args.lockfile,
                    registry_override=args.registry_override,
                    user=args.user,
                ),
            )
        )
    if args.section == "clone-offline":
        checks.append(("clone_identity", check_clone_identity))
        checks.append(("no_credentials", lambda: check_no_credentials(user=args.user)))
    if args.require_offline or args.section == "clone-offline":
        checks.append(("offline_isolation", check_offline_isolation))

    results: list[dict[str, Any]] = []
    all_ok = True
    for name, fn in checks:
        try:
            passed, detail = fn()
        except Exception as exc:
            passed, detail = False, f"{type(exc).__name__}: {exc}"
        results.append({"name": name, "passed": passed, "detail": detail})
        status = "PASS" if passed else "FAIL"
        print(f"[{status}] {name:26s}: {detail}")
        if not passed:
            all_ok = False

    report = {"ok": all_ok, "section": args.section, "checks": results}
    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
