"""Build a private Web Companion on Ubuntu Server, then check a cold clone."""

import argparse
import hashlib
import ipaddress
import os
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile

from cold import verify

ROOT = Path(__file__).resolve().parent
MANIFEST = ROOT / "manifest-web.json"


def inputs():
    runtime = ROOT / "runtime"
    for subdir, lock in [("", "runtime.sha256"), ("evaluator", "evaluator.sha256")]:
        directory = runtime / subdir
        yield ROOT / lock, lock
        seen = set()
        for row in (ROOT / lock).read_text().splitlines():
            digest, name = row.split("  ", 1)
            path = directory / name
            if (
                path.is_symlink()
                or not path.resolve().is_relative_to(directory.resolve())
                or name in seen
                or not re.fullmatch(r"[a-f0-9]{64}", digest)
                or hashlib.sha256(path.read_bytes()).hexdigest() != digest
            ):
                raise ValueError(f"Invalid locked input {name}")
            seen.add(name)
            yield path, str(Path(subdir) / name)
        if not seen:
            raise ValueError(f"Empty lock {lock}")


def pack(bundle):
    with tarfile.open(bundle, "w:gz") as tar:
        for path, name in inputs():
            tar.add(path, arcname=name, recursive=False)
        for script in ("verify_evaluators.sh", "cold.sh"):
            tar.add(ROOT / "ansible" / script, arcname=script)


def settings():
    cidr = ipaddress.ip_network(os.environ["BUILDER_CIDR"])
    if cidr.version != 4 or cidr.prefixlen != 32:
        raise ValueError("Provide one IPv4 /32 for SSH")
    mirror = os.getenv("WEB_CACHE_MIRROR", "")
    if mirror and not re.fullmatch(
        r"[a-z0-9][a-z0-9.-]*(:[0-9]+)?(/[a-z0-9._-]+)*", mirror
    ):
        raise ValueError("Use registry host[:port][/prefix] without credentials")
    return os.environ["AWS_SUBNET_ID"], str(cidr)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--check", action="store_true")
    modes.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    os.chdir(ROOT)
    subnet, cidr = settings()
    key = Path(os.environ["WEB_OPERATOR_PRIVATE_KEY"]).expanduser().resolve()
    with tempfile.TemporaryDirectory() as tmp:
        bundle = Path(tmp) / "web.tar.gz"
        pack(bundle)
        pub = Path(tmp) / "operator.pub"
        pub.write_bytes(subprocess.check_output(["ssh-keygen", "-y", "-f", key]))
        os.environ.update(
            WEB_OPERATOR_PUBLIC_KEY=str(pub),
            PKR_VAR_bundle=str(bundle),
            PKR_VAR_subnet_id=subnet,
            PKR_VAR_builder_cidr=cidr,
        )
        if not args.verify_only:
            subprocess.run(["packer", "init", "packer"], check=True)
            subprocess.run(["packer", "validate", "packer"], check=True)
            subprocess.run(
                [
                    "ansible-playbook",
                    "-i",
                    "localhost,",
                    "--syntax-check",
                    "ansible/playbook.yml",
                ],
                check=True,
            )
            if args.check:
                return
            subprocess.run(
                ["packer", "build", "-color=false", "-on-error=cleanup", "packer"],
                check=True,
            )
        verify(MANIFEST, subnet, cidr, str(key), bundle)


if __name__ == "__main__":
    main()
