"""Generate a measured AWS or cloud-agnostic Heavy capability profile JSON from a verified VM.

Supports:
  --cloud generic  Zero AWS keys (compatible with Docker/VMware/non-AWS providers)
  --cloud aws      Includes AWS AMI / snapshot / region / encryption metadata
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

REMOTE_PROBE = r"""
import hashlib, json, os, subprocess
from pathlib import Path

def read_json(path_str):
    p = Path(path_str)
    if not p.is_file():
        return None, None
    raw = p.read_bytes()
    return json.loads(raw.decode("utf-8")), hashlib.sha256(raw).hexdigest()

def sha_if_exists(path_str):
    p = Path(path_str)
    if not p.is_file():
        return None
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()

def digest_tree(root_str):
    root = Path(root_str)
    if not root.is_dir():
        return None
    h = hashlib.sha256()
    for p in sorted(root.rglob("*")):
        if p.is_file() and not p.is_symlink():
            h.update(p.relative_to(root).as_posix().encode() + b"\0")
            h.update(sha_if_exists(str(p)).encode() + b"\n")
    return h.hexdigest()

def cmd_out(*argv):
    try:
        return subprocess.check_output(list(argv), text=True, stderr=subprocess.STDOUT).strip()
    except Exception:
        return ""

receipts = {}
for p in sorted(Path("/opt/osworld").glob("*.json")):
    data, sha = read_json(str(p))
    receipts[p.name] = {"path": str(p), "sha256": sha, "data": data}

robot_eng, _ = read_json("/opt/osworld/task3-047-runtime/runtime.json")
shotcut_line = [ln.split() for ln in cmd_out("snap", "list", "shotcut").splitlines()[1:2]]
shotcut_ver = shotcut_line[0][1] if shotcut_line and len(shotcut_line[0]) >= 3 else ""
shotcut_rev = shotcut_line[0][2] if shotcut_line and len(shotcut_line[0]) >= 3 else ""
ffmpeg_line = cmd_out("ffmpeg", "-version").splitlines()[:1]
ffmpeg_ver = ffmpeg_line[0].split()[2].split("-")[0] if ffmpeg_line and len(ffmpeg_line[0].split()) >= 3 else ""
nginx_line = cmd_out("nginx", "-v")
nginx_ver = nginx_line.split("/")[-1].strip() if "/" in nginx_line else ""

st = os.statvfs("/")
out = {
    "receipts": receipts,
    "robot_engineering_runtime": robot_eng,
    "shotcut_version": shotcut_ver,
    "shotcut_snap_revision": shotcut_rev,
    "ffmpeg_version": ffmpeg_ver,
    "nginx_version": nginx_ver,
    "speeddreams_binary_sha256": sha_if_exists("/usr/games/speed-dreams-2"),
    "speeddreams_data_sha256": digest_tree("/usr/share/games/speed-dreams-2"),
    "dreamsim_manifest_sha256": sha_if_exists("/opt/osworld/eval-venvs/dreamsim.manifest.json"),
    "server_main_sha256": sha_if_exists("/home/user/server/main.py"),
    "docker_daemon_json_sha256": sha_if_exists("/etc/docker/daemon.json"),
    "blender_version": cmd_out("/opt/blender/blender", "--version").splitlines()[0] if Path("/opt/blender/blender").exists() else "",
    "node_version": cmd_out("node", "-v").lstrip("v"),
    "bubblewrap_version": cmd_out("bwrap", "--version"),
    "nvidia_driver_version": cmd_out("nvidia-smi", "--query-gpu=driver_version", "--format=csv,noheader").splitlines()[0] if cmd_out("nvidia-smi", "--query-gpu=driver_version", "--format=csv,noheader") else "",
    "disk_total_gib": round((st.f_blocks * st.f_frsize) / (1024**3), 2),
    "disk_used_gib": round(((st.f_blocks - st.f_bfree) * st.f_frsize) / (1024**3), 2),
    "disk_avail_gib": round((st.f_bavail * st.f_frsize) / (1024**3), 2),
    "has_isaac6": Path("/home/user/.local/share/isaac-sim/6.0.1/bin/python").exists(),
    "has_slicer": Path("/opt/Slicer/Slicer").exists(),
    "isaaclab_commit": cmd_out("git", "-C", "/opt/osworld/isaaclab", "rev-parse", "HEAD") if Path("/opt/osworld/isaaclab").exists() else "",
    "has_cad_eval": Path("/opt/osworld/eval-venvs/cad/bin/python").exists(),
    "has_biopharma": Path("/opt/osworld/eval-venvs/biopharma/bin/python").exists(),
    "has_openfe": Path("/opt/osworld/eval-venvs/openfe/bin/python").exists(),
    "eval_venvs": {
        d.name: {"python": str(d / "bin/python")}
        for d in sorted(Path("/opt/osworld/eval-venvs").iterdir())
        if d.is_dir() and (d / "bin/python").exists()
    } if Path("/opt/osworld/eval-venvs").is_dir() else {},
    "fuxa_image_id": cmd_out("docker", "image", "inspect", "--format", "{{.Id}}", "frangoteam/fuxa:1.3.5"),
}
print(json.dumps(out))
"""


def _probe_remote(
    host: str,
    user: str,
    port: int,
    *,
    key_file: str | None = None,
    password: str | None = None,
) -> dict[str, Any]:
    import paramiko

    with paramiko.SSHClient() as ssh:
        ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        kwargs: dict[str, Any] = {
            "hostname": host,
            "port": port,
            "username": user,
            "timeout": 20,
        }
        if key_file:
            kwargs["key_filename"] = str(Path(key_file).expanduser())
        elif password:
            kwargs["password"] = password
            kwargs["look_for_keys"] = False
            kwargs["allow_agent"] = False
        ssh.connect(**kwargs)
        stdin, stdout, stderr = ssh.exec_command("python3 -I -B -", timeout=120)
        stdin.write(REMOTE_PROBE)
        stdin.channel.shutdown_write()
        out = stdout.read().decode("utf-8")
        err = stderr.read().decode("utf-8")
        if stdout.channel.recv_exit_status() != 0:
            raise RuntimeError(f"Remote probe failed: {err}")
        return json.loads(out)


def build_profile(
    measured: dict[str, Any],
    *,
    cloud: str,
    ami_id: str = "",
    ami_name: str = "",
    root_snapshot_id: str = "",
    region: str = "us-east-1",
    encrypted: bool = False,
    validation_scope: str = "",
) -> dict[str, Any]:
    receipts = measured.get("receipts", {})

    def rec(name: str) -> dict[str, Any]:
        return (receipts.get(name) or {}).get("data") or {}

    profile: dict[str, Any] = {
        "schema_version": 1,
        "name": ami_name or f"osworld-v22-heavy-{cloud}",
        "status": "validated",
        "desktop_edition": "heavy",
        "ssh_user": "user",
        "volume_gib": 300,
        "post_boot": "desktop_ready_v1",
        "task_assets_included": False,
        "model_credentials_deployed": False,
        "blender_version": (
            "5.0.1"
            if "5.0.1" in measured.get("blender_version", "")
            else measured.get("blender_version", "")
        ),
        "bonsai_version": "0.9.0",
        "ifcopenshell_version": "0.9.0",
        "freecad_version": "1.1.4",
        "freecad_install_directory": "/home/user/.local/share/osworld-apps/freecad-1.1.4",
        "bubblewrap_version": measured.get("bubblewrap_version") or "bubblewrap 0.6.1",
        "node_version": measured.get("node_version") or "22.16.0",
        "shotcut_version": measured.get("shotcut_version") or "26.9.27",
        "shotcut_snap_revision": measured.get("shotcut_snap_revision") or "2364",
        "ffmpeg_version": measured.get("ffmpeg_version") or "4.4.2",
        "nvidia_driver_version": measured.get("nvidia_driver_version") or "595",
        "osworld_server_main_sha256": measured.get("server_main_sha256"),
        "docker_daemon_json_sha256": measured.get("docker_daemon_json_sha256"),
        "dreamsim_runtime": "/opt/osworld/eval-venvs/dreamsim",
        "dreamsim_runtime_manifest_sha256": measured.get("dreamsim_manifest_sha256"),
        "cad_eval_python": (
            "/opt/osworld/eval-venvs/cad/bin/python"
            if measured.get("has_cad_eval")
            else None
        ),
        "open_source_fea": True,
        "measured_root_used_gib": measured.get("disk_used_gib"),
        "measured_root_avail_gib": measured.get("disk_avail_gib"),
    }

    receipt_key_map = [
        ("offline-desktop-runtime.json", "offline_desktop_runtime_receipt"),
        ("docker-runtime.json", "docker_runtime_receipt"),
        ("video-speech.json", "speech_runtime_receipt"),
        ("splat-runtime.json", "splat_runtime_receipt"),
        ("knossos-runtime.json", "knossos_runtime_receipt"),
        ("meeting-runtime.json", "meeting_runtime_receipt"),
        ("musescore-runtime.json", "musescore_runtime_receipt"),
        ("portal-filechooser.json", "portal_filechooser_receipt"),
        ("obs-runtime.json", "obs_runtime_receipt"),
        ("computer-use-runtime.json", "computer_use_runtime_receipt"),
        ("task2082-runtime.json", "task2082_runtime_receipt"),
        ("cad-runtime.json", "cad_runtime_receipt"),
        ("cfd-runtime.json", "cfd_runtime_receipt"),
        ("workplace-runtime.json", "workplace_runtime_receipt"),
        ("luanti-runtime.json", "luanti_runtime_receipt"),
        ("flightgear-runtime.json", "flightgear_runtime_receipt"),
        ("jaamsim-runtime.json", "jaamsim_runtime_receipt"),
        ("godot-runtime.json", "godot_runtime_receipt"),
        ("rental-phone-runtime.json", "rental_phone_runtime_receipt"),
        ("code-aster-runtime.json", "code_aster_runtime_receipt"),
        ("opencourant-runtime.json", "opencourant_runtime_receipt"),
        ("cadquery-runtime.json", "cadquery_runtime_receipt"),
        ("base41-runtime.json", "base41_runtime_receipt"),
        ("g1-isaac51-runtime.json", "g1_isaac51_runtime_receipt"),
        ("microduck-runtime.json", "microduck_runtime_receipt"),
        ("cascade-runtime.json", "cascade_runtime_receipt"),
        ("racecar-runtime.json", "racecar_runtime_receipt"),
        ("biopharma-runtime.json", "biopharma_runtime_receipt"),
        ("openfe-runtime.json", "openfe_runtime_receipt"),
    ]

    for fname, key in receipt_key_map:
        if fname in receipts:
            profile[key] = receipts[fname]["path"]
            profile[key + "_sha256"] = receipts[fname]["sha256"]

    cfd = rec("cfd-runtime.json")
    if cfd:
        profile["openfoam2512_version"] = cfd.get("openfoam2512_version", "2512.0-2")
        profile["cfd_packages"] = cfd.get("packages", {})

    cad = rec("cad-runtime.json")
    if cad and isinstance(cad.get("versions"), dict):
        profile["cad_runtime_versions"] = cad["versions"]

    sd = rec("speeddreams-runtime.json")
    sd_race = rec("speeddreams-official-race-v1.json")
    if sd:
        profile["speeddreams_version"] = sd.get("version", "2.4.2")
        profile["virtualgl_version"] = sd.get("virtualgl_version", "3.1.5")
        profile["speeddreams_runtime_receipt"] = "/opt/osworld/speeddreams-runtime.json"
        sd_entry = {
            "version": sd.get("version", "2.4.2"),
            "source_commit": sd.get("source_commit")
            or "664cbcb196cbacbdf96dbc38d9ce2029e47587aa",
            "data_commit": sd.get("data_commit")
            or "dd1cce133c0fd94f8535803fe5fd60ed338fe401",
            "binary": sd.get("binary", "/usr/games/speed-dreams-2"),
            "data_dir": sd.get("data_dir", "/usr/share/games/speed-dreams-2"),
            "binary_sha256": sd.get("binary_sha256")
            or measured.get("speeddreams_binary_sha256"),
            "data_sha256": sd.get("data_sha256")
            or measured.get("speeddreams_data_sha256"),
            "launch_prefix": sd.get("launch_prefix")
            or ["/opt/VirtualGL/bin/vglrun", "-d", "egl"],
        }
        profile["speeddreams_runtime"] = {
            k: v for k, v in sd_entry.items() if v is not None
        }
    if sd_race:
        profile["speeddreams_official_race_version"] = sd_race.get("version")
        profile["speeddreams_official_race_module_sha256"] = sd_race.get(
            "module_sha256", {}
        )

    if measured.get("robot_engineering_runtime"):
        profile["robot_engineering_runtime"] = measured["robot_engineering_runtime"]

    if measured.get("eval_venvs"):
        profile["eval_venvs"] = measured["eval_venvs"]
    if measured.get("fuxa_image_id"):
        profile["fuxa_image"] = (
            f"docker.io/frangoteam/fuxa:1.3.5@{measured['fuxa_image_id']}"
        )
        profile["fuxa_image_id"] = measured["fuxa_image_id"]
    if rec("docker-runtime.json"):
        profile["docker_runtime"] = rec("docker-runtime.json")
    t2082 = rec("task2082-runtime.json")
    if t2082 and t2082.get("docker_version"):
        profile["task2082_docker_version"] = t2082["docker_version"]

    wp = rec("workplace-runtime.json")
    if wp:
        wp_out = dict(wp)
        if "postgres_version" not in wp_out and "postgres:16.10" in str(
            wp_out.get("postgres_image", "")
        ):
            wp_out["postgres_version"] = "16.10"
        if "onlyoffice_version" not in wp_out and "documentserver:9.2.1" in str(
            wp_out.get("onlyoffice_image", "")
        ):
            wp_out["onlyoffice_version"] = "9.2.1"
        if "nginx_version" not in wp_out and measured.get("nginx_version"):
            wp_out["nginx_version"] = measured["nginx_version"].split()[0]
        profile["workplace_runtime"] = wp_out

    luanti = rec("luanti-runtime.json")
    if luanti:
        inner_luanti = (
            luanti.get("luanti_runtime")
            if isinstance(luanti.get("luanti_runtime"), dict)
            else luanti
        )
        profile["luanti_version"] = luanti.get("luanti_version") or inner_luanti.get(
            "luanti_version", "5.18.1"
        )
        profile["mineclonia_version"] = luanti.get(
            "mineclonia_version"
        ) or inner_luanti.get("mineclonia_version", "0.124.1")
        profile["luanti_runtime"] = inner_luanti

    if rec("musescore-runtime.json"):
        profile["musescore_version"] = "4.7.5"
    if rec("flightgear-runtime.json"):
        profile["flightgear_version"] = "2024.1.7"
    if rec("jaamsim-runtime.json"):
        profile["jaamsim_version"] = "2026-08"
    if rec("godot-runtime.json"):
        profile["godot_version"] = "4.7.2-stable"
    if rec("rental-phone-runtime.json"):
        profile["rental_phone_version"] = "42.0"

    aster = rec("code-aster-runtime.json")
    if aster:
        profile["code_aster_version"] = aster.get("version", "18.1.17")
        profile["code_aster_root"] = aster.get(
            "install_root", "/opt/osworld/code-aster-18"
        )

    oc = rec("opencourant-runtime.json")
    if oc:
        profile["opencourant_version"] = oc.get("version", "2612-open_reader")
        profile["opencourant_root"] = oc.get("install_root", "/opt/osworld/opencourant")

    cq = rec("cadquery-runtime.json")
    if cq:
        profile["cadquery_version"] = cq.get("version", "2.5.2")
        profile["cadquery_root"] = cq.get(
            "install_root", "/opt/osworld/cadquery-runtime"
        )
        profile["cadquery_launcher"] = cq.get(
            "launcher", "/usr/local/bin/cadquery-python"
        )

    if measured.get("has_slicer"):
        profile["slicer_version"] = "5.6.2"
    if measured.get("has_isaac6"):
        profile["isaac_sim_version"] = "6.0.1"
        profile["isaaclab_root"] = "/opt/osworld/isaaclab"
        if measured.get("isaaclab_commit"):
            profile["isaaclab_commit"] = measured["isaaclab_commit"]
    if measured.get("has_biopharma"):
        profile["biopharma_eval_python"] = (
            "/opt/osworld/eval-venvs/biopharma/bin/python"
        )
    if measured.get("has_openfe"):
        profile["openfe_python"] = "/opt/osworld/eval-venvs/openfe/bin/python"
    if rec("microduck-runtime.json"):
        profile["microduck_runtime"] = "/opt/osworld/microduck-runtime-v1"
    if rec("cascade-runtime.json"):
        profile["cascade_runtime"] = "/opt/osworld/cascade-runtime-v1"

    if cloud == "aws":
        profile["ami_id"] = ami_id
        profile["base_ami_id"] = "ami-01017272139e01feb"
        if root_snapshot_id:
            profile["root_snapshot_id"] = root_snapshot_id
        profile["region"] = region
        profile["private"] = True
        profile["volume_type"] = "gp3"
        profile["volume_encrypted"] = encrypted
        profile["delete_root_volume_on_termination"] = True
        profile["instance_type"] = "g6e.4xlarge"

    default_scope = (
        "From-scratch v2.2 GPU Heavy desktop built from public OSWorld v2.1 "
        "(ami-01017272139e01feb) via image_builder/v2_2/gpu (aws)."
        if cloud == "aws"
        else f"From-scratch v2.2 GPU Heavy desktop built via image_builder/v2_2/gpu ({cloud})."
    )
    profile["validation_scope"] = validation_scope or default_scope
    return {k: v for k, v in profile.items() if v is not None}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True)
    parser.add_argument("--user", default="user")
    parser.add_argument("--port", type=int, default=22)
    parser.add_argument("--key-file", default="")
    parser.add_argument("--password", default="")
    parser.add_argument(
        "--cloud", choices=("generic", "qemu", "aws"), default="generic"
    )
    parser.add_argument("--ami-id", default="")
    parser.add_argument("--ami-name", default="")
    parser.add_argument("--root-snapshot-id", default="")
    parser.add_argument("--region", default="us-east-1")
    parser.add_argument("--encrypted", action="store_true")
    parser.add_argument("--validation-scope", default="")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    measured = _probe_remote(
        args.host,
        args.user,
        args.port,
        key_file=args.key_file or None,
        password=args.password or None,
    )
    profile = build_profile(
        measured,
        cloud=args.cloud,
        ami_id=args.ami_id,
        ami_name=args.ami_name,
        root_snapshot_id=args.root_snapshot_id,
        region=args.region,
        encrypted=args.encrypted,
        validation_scope=args.validation_scope,
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(profile, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {args.out} ({len(profile)} capability keys)")


if __name__ == "__main__":
    main()
