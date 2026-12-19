"""Build the OSWorld v2.2 GPU Heavy (300 GiB) desktop AMI from OSWorld v2.1."""

import argparse
import concurrent.futures
import ipaddress
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from inputs import ROOT, pins, stage


class Redirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def _hf_token():
    token = os.environ.get("HF_TOKEN", "").strip()
    if token:
        return token
    token_path = os.environ.get("HF_TOKEN_PATH", "").strip()
    candidates = [
        (
            Path(token_path).expanduser()
            if token_path
            else Path.home() / ".cache/huggingface/token"
        )
    ]
    for path in candidates:
        if path.is_file():
            value = path.read_text(encoding="utf-8").strip()
            if value:
                return value
    return ""


def resolve(pair):
    name, (url, sha, size) = pair
    token = _hf_token()
    headers = {"Authorization": "Bearer " + token} if token else {}
    req = Request(url, headers=headers, method="HEAD")
    last_err = None
    for attempt in range(4):
        try:
            with build_opener(Redirect).open(req, timeout=40):
                pass
            break
        except HTTPError as e:
            if e.code in (302, 303, 307):
                loc = e.headers["Location"]
                u = urlsplit(loc)
                if (
                    u.scheme == "https"
                    and u.hostname
                    and u.hostname.endswith((".hf.co", ".huggingface.co"))
                ):
                    return name, (loc, sha, size)
            last_err = e
            break
        except (URLError, OSError) as e:
            last_err = e
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"No signed download for {name}: {last_err}")


def signed():
    endpoint = os.getenv("HF_ENDPOINT", "https://huggingface.co").rstrip("/")
    prefix = f"{endpoint}/datasets/"
    files = [(n, v) for n, v in pins().items() if v[0].startswith(prefix)]
    with concurrent.futures.ThreadPoolExecutor(5) as pool:
        return dict(pool.map(resolve, files))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--verify-only", action="store_true")
    parser.add_argument(
        "--cpu",
        action="store_true",
        help="With --verify-only, verify only the CPU-only cold clone.",
    )
    args = parser.parse_args()
    if args.cpu and not args.verify_only:
        parser.error("--cpu requires --verify-only")

    os.chdir(ROOT)
    if args.check:
        raw_cidr = os.environ.get("BUILDER_CIDR", "192.0.2.1/32")
        subnet_id = os.environ.get("AWS_SUBNET_ID", "subnet-00000000000000000")
        password = os.environ.get("OSWORLD_SSH_PASSWORD", "fixture")
    else:
        raw_cidr = os.environ["BUILDER_CIDR"]
        subnet_id = os.environ["AWS_SUBNET_ID"]
        password = os.environ["OSWORLD_SSH_PASSWORD"]

    cidr = ipaddress.ip_network(raw_cidr)
    if cidr.prefixlen != 32 or cidr.version != 4:
        raise ValueError("Provide a single IPv4 /32")

    os.environ.update(
        PKR_VAR_subnet_id=subnet_id,
        PKR_VAR_builder_cidr=str(cidr),
        PKR_VAR_desktop_password=password,
    )

    if args.verify_only:
        from cold import verify, verify_clone

        if args.cpu:
            verify_clone(str(cidr), password, cpu=True)
        else:
            verify(str(cidr), password)
        return

    with tempfile.TemporaryDirectory() as tmp:
        tree = Path(tmp) / "stage"
        stage(tree)
        urls = signed()
        print("Authenticated downloads:", len(urls), flush=True)
        f = tree / "signed.json"
        f.write_text(json.dumps(urls), encoding="utf-8")
        f.chmod(0o600)
        bundle = Path(tmp) / "runtime.tar.gz"
        with tarfile.open(bundle, "w:gz") as tar:
            tar.add(tree, arcname=".")
        os.environ["PKR_VAR_bundle"] = str(bundle)
        for key in ("HF_TOKEN", "OSWORLD_SSH_PASSWORD"):
            os.environ.pop(key, None)
        subprocess.run(["packer", "init", "packer"], check=True)
        subprocess.run(["packer", "validate", "packer"], check=True)
        if shutil.which("ansible-playbook"):
            subprocess.run(
                [
                    "ansible-playbook",
                    "-i",
                    "localhost,",
                    "--syntax-check",
                    "ansible/desktop.yml",
                ],
                check=True,
            )
        if args.check:
            return
        subprocess.run(
            ["packer", "build", "-color=false", "-on-error=cleanup", "packer"],
            check=True,
        )
        from cold import verify

        verify(str(cidr), password)


if __name__ == "__main__":
    main()
