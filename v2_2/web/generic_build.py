"""Provision a disposable Jammy server using the same playbook as AWS."""

import argparse
import os
from pathlib import Path
import subprocess
import tempfile

from build import ROOT, pack


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True)
    parser.add_argument("--port", type=int, default=22)
    parser.add_argument("--key", required=True)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if not args.host or args.host.startswith("-") or not args.key:
        parser.error("provide a host and its ubuntu SSH key")
    key = Path(args.key).expanduser().resolve()
    os.chdir(ROOT)
    with tempfile.TemporaryDirectory() as tmp:
        bundle = Path(tmp) / "web.tar.gz"
        pack(bundle)
        pub = Path(tmp) / "operator.pub"
        pub.write_bytes(subprocess.check_output(["ssh-keygen", "-y", "-f", key]))
        env = dict(os.environ, WEB_OPERATOR_PUBLIC_KEY=str(pub))
        play = [
            "ansible-playbook",
            "-i",
            "localhost,",
            "--syntax-check",
            "ansible/playbook.yml",
        ]
        subprocess.run(play, check=True, env=env)
        if args.check:
            return
        # Provisioning moves ubuntu away from UID 1000 and ends its sessions.
        # Use the same temporary account as the Packer build.
        ssh = ["ssh", "-p", str(args.port), "-i", str(key), "-o", "IdentitiesOnly=yes"]
        subprocess.run(
            [
                *ssh,
                "ubuntu@" + args.host,
                "sudo cloud-init status --wait && sudo bash -s",
            ],
            input=(ROOT / "packer/bootstrap.sh").read_bytes(),
            check=True,
        )
        with bundle.open("rb") as data:
            subprocess.run(
                [*ssh, "oswbuild@" + args.host, "umask 077 && cat >web.tar.gz"],
                stdin=data,
                check=True,
            )
        subprocess.run(
            [
                "ansible-playbook",
                "-i",
                "localhost,",
                "-c",
                "ssh",
                "-u",
                "oswbuild",
                "--private-key",
                str(key),
                "-e",
                "ansible_host=" + args.host,
                "-e",
                f"ansible_port={args.port}",
                "ansible/playbook.yml",
            ],
            env=env,
            check=True,
        )


if __name__ == "__main__":
    main()
