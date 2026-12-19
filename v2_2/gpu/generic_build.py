"""Build OSWorld v2.2 GPU Heavy (300 GiB) on any non-AWS Ubuntu 22.04 GPU VM over SSH.

No AWS account, boto3, or Packer is required. Works on GCP, Azure, Alibaba Cloud,
Tencent Cloud, Huawei Cloud, OpenStack, KVM/QEMU, or bare-metal Linux VMs.

Example:
  python3 generic_build.py \
    --host 10.0.1.50 --user user --password osworld-public-evaluation \
    --profile-out generic-heavy-profile.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile

from build import signed
from inputs import ROOT, pins, stage


def _build_inventory(
    path: Path,
    *,
    host: str,
    user: str,
    port: int,
    key_file: str | None,
    password: str | None,
    sudo_password: str,
) -> None:
    parts = [host, f"ansible_user={user}", f"ansible_port={port}"]
    if key_file:
        parts.append(f"ansible_ssh_private_key_file={Path(key_file).expanduser()}")
    elif password:
        parts.append(f"ansible_password={password}")
    if sudo_password:
        parts.append(f"ansible_become_password={sudo_password}")
    path.write_text("[generic_desktop]\n" + " ".join(parts) + "\n", encoding="utf-8")
    path.chmod(0o600)


def _stage_local_cache(cache_dir: Path, target_assets: Path) -> set[str]:
    """Copy verified archives from a local offline cache directory into the upload tree."""
    cached: set[str] = set()
    for name, (_, want_sha, want_size) in pins().items():
        cand = cache_dir / name
        if not cand.is_file():
            cand = cache_dir / Path(name).name
        if not cand.is_file():
            continue
        if cand.stat().st_size != want_size:
            continue
        h = hashlib.sha256()
        with cand.open("rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(chunk)
        if h.hexdigest() != want_sha:
            continue
        dst = target_assets / name
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(cand, dst)
        cached.add(name)
    return cached


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--host", required=True, help="Target Ubuntu 22.04 VM IP/hostname"
    )
    parser.add_argument("--user", default="user")
    parser.add_argument("--port", type=int, default=22)
    parser.add_argument("--key", default="", help="SSH private key path")
    parser.add_argument(
        "--password",
        default=os.getenv("OSWORLD_SSH_PASSWORD", ""),
        help="SSH password if not using --key",
    )
    parser.add_argument(
        "--sudo-password",
        default=os.getenv(
            "OSWORLD_SUDO_PASSWORD",
            os.getenv("OSWORLD_SSH_PASSWORD", "osworld-public-evaluation"),
        ),
    )
    parser.add_argument(
        "--cloud",
        choices=("generic", "qemu", "aws"),
        default="generic",
        help="generic preserves the target cloud's cloud-init, networking, and NTP",
    )
    parser.add_argument(
        "--local-cache-dir",
        default="",
        help="Optional local directory with pre-downloaded verified archives",
    )
    parser.add_argument(
        "--skip-expand",
        action="store_true",
        help="Skip partition expansion if the root filesystem is already >= 300 GiB",
    )
    parser.add_argument(
        "--skip-seal",
        action="store_true",
        help="Leave the VM unsealed for interactive inspection before final snapshot",
    )
    parser.add_argument(
        "--profile-out",
        default="",
        help="Optional path to write a cloud-agnostic capability profile JSON after build",
    )
    parser.add_argument(
        "--check", action="store_true", help="Validate inputs and syntax only"
    )
    args = parser.parse_args()

    os.chdir(ROOT)
    gib = 300
    env = dict(os.environ)
    env["ANSIBLE_HOST_KEY_CHECKING"] = "False"
    env["ANSIBLE_SSH_TRANSFER_METHOD"] = "sftp"
    env["PKR_VAR_desktop_password"] = args.sudo_password

    subprocess.run(
        [
            "ansible-playbook",
            "-i",
            "localhost,",
            "--syntax-check",
            "ansible/desktop.yml",
        ],
        check=True,
        env=env,
    )

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        tree = tmp_path / "stage"
        stage(tree)

        cached: set[str] = set()
        if args.local_cache_dir:
            cached = _stage_local_cache(
                Path(args.local_cache_dir).expanduser(),
                tree / "assets",
            )
            print(
                f"Pre-staged {len(cached)} verified archives from local cache",
                flush=True,
            )

        urls = {k: v for k, v in signed().items() if k not in cached}
        print(f"Authenticated downloads remaining: {len(urls)}", flush=True)
        signed_file = tree / "signed.json"
        signed_file.write_text(json.dumps(urls), encoding="utf-8")
        signed_file.chmod(0o600)

        if args.check:
            print("Generic build check passed.")
            return

        bundle = tmp_path / "runtime.tar.gz"
        with tarfile.open(bundle, "w:gz") as tar:
            tar.add(tree, arcname=".")

        inventory = tmp_path / "inventory.ini"
        _build_inventory(
            inventory,
            host=args.host,
            user=args.user,
            port=args.port,
            key_file=args.key or None,
            password=args.password or None,
            sudo_password=args.sudo_password,
        )

        # Upload bundle via Ansible copy (avoids sshpass dependency for password auth)
        upload_play = tmp_path / "upload.yml"
        upload_play.write_text(
            f"""---
- name: Upload reviewed v2.2 GPU Heavy runtime bundle
  hosts: all
  gather_facts: false
  tasks:
    - name: Copy bundle to /tmp/v22-upload
      ansible.builtin.copy:
        src: "{bundle}"
        dest: /tmp/v22-upload
        mode: "0600"
""",
            encoding="utf-8",
        )
        subprocess.run(
            ["ansible-playbook", "-i", str(inventory), str(upload_play)],
            check=True,
            env=env,
        )

        extra = {
            "gib": gib,
            "target_cloud": args.cloud,
            "skip_expand": args.skip_expand,
            "skip_seal": args.skip_seal,
        }
        subprocess.run(
            [
                "ansible-playbook",
                "-i",
                str(inventory),
                "ansible/desktop.yml",
                "--extra-vars",
                json.dumps(extra),
            ],
            check=True,
            env=env,
        )

        if args.profile_out:
            gen_cmd = [
                os.environ.get("PYTHON", "python3"),
                str(ROOT / "profile_gen.py"),
                "--host",
                args.host,
                "--user",
                args.user,
                "--port",
                str(args.port),
                "--cloud",
                args.cloud,
                "--out",
                args.profile_out,
            ]
            if args.key:
                gen_cmd.extend(["--key-file", args.key])
            elif args.password:
                gen_cmd.extend(["--password", args.password])
            subprocess.run(gen_cmd, check=True)


if __name__ == "__main__":
    main()
