"""Build independent CPU images from a fresh official OSWorld v2.1 desktop."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit
import time
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parent
TOOLS = ROOT / "runtime/tools"
EDITIONS = ("cpu-small", "cpu-large")


def sources(edition):
    """Use an explicit allowlist even when building from a plain directory."""
    inputs = json.loads((ROOT / "inputs.json").read_text())
    names = inputs["shared"] + (inputs["large"] if edition == "cpu-large" else [])
    for name in names:
        path = ROOT / name
        if (
            not path.is_file()
            or path.resolve() != path
            or Path(name).is_absolute()
            or Path(name).parts[0] not in ("guest", "runtime")
        ):
            raise ValueError(f"Missing or unsafe build input: {name}")
        yield path, Path(name)


def assets(edition):
    def read(path):
        return json.loads((TOOLS / path).read_text())

    phone = read("base41_runtime/rental-manifest.json")["gnome_calls"]
    yield "phone", phone, phone["files"]["gnome-calls-42.0-runtime.tar.gz"]
    k = read("knossos_runtime/runtime.json")
    yield "knossos", k, k
    if edition == "cpu-large":
        jaam = read("base41_runtime/jaamsim-manifest.json")
        yield "jaamsim", jaam, jaam["files"]["runtime.tar.gz"]
        obs = read("obs_runtime/obs.json")["frontend"]
        yield "obs", obs, obs
        r = read("racecar_runtime/runtime.json")
        for key, item in r["archives"].items():
            yield "racecar/" + key, r["hf"], item


def download(meta, item):
    from huggingface_hub import hf_hub_download

    return Path(
        hf_hub_download(
            repo_type="dataset",
            repo_id=meta["repo_id"],
            revision=meta["revision"],
            filename=item["path"],
        )
    )


def location(entry):
    from huggingface_hub import get_hf_file_metadata, hf_hub_url

    name, meta, item = entry
    url = hf_hub_url(
        meta["repo_id"], item["path"], repo_type="dataset", revision=meta["revision"]
    )
    for attempt in range(4):
        try:
            target = get_hf_file_metadata(url, timeout=30).location
            break
        except Exception:
            if attempt == 3:
                raise RuntimeError(f"Could not resolve {name}") from None
            time.sleep(2**attempt)
    parsed = urlsplit(target)
    if parsed.scheme != "https" or not (parsed.hostname or "").endswith(
        (".hf.co", ".huggingface.co")
    ):
        raise ValueError(f"Unexpected asset host for {name}")
    return name, (target, item["sha256"], item.get("bytes", item.get("size_bytes")))


def bundle(edition, dest, *, direct=False):
    with tarfile.open(dest, "w", dereference=True) as archive:
        for src, name in sources(edition):
            archive.add(src, arcname=str(name), recursive=False)
        if direct:
            return
        for name, meta, item in assets(edition):
            src = download(meta, item)
            with src.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            if digest != item["sha256"] or src.stat().st_size != item.get(
                "bytes", item.get("size_bytes")
            ):
                raise ValueError(f"Corrupted asset {name}")
            archive.add(src, arcname="assets/" + name, recursive=False)


def run(*args):
    subprocess.run(args, cwd=ROOT, check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action", choices=("aws", "generic", "verify", "check", "probe")
    )
    parser.add_argument("edition", choices=EDITIONS)
    args = parser.parse_args()
    edition = args.edition
    if args.action == "probe":
        from cold import build_cold_script

        print(build_cold_script(edition))
        return
    if args.action == "check":
        list(sources(edition))
        list(assets(edition))
        run("ansible-playbook", "--syntax-check", "-i", "localhost,", "build.yml")
        run(
            "packer",
            "validate",
            "-var",
            f"edition={edition}",
            "-var",
            "builder_cidr=192.0.2.1/32",
            "-var",
            "desktop_password=fixture",
            "-var",
            "subnet_id=subnet-00000000000000000",
            "packer",
        )
        return
    if os.environ.get("OSWORLD_SSH_PASSWORD"):
        os.environ["PKR_VAR_desktop_password"] = os.environ["OSWORLD_SSH_PASSWORD"]
    if args.action != "generic":
        if os.environ.get("BUILDER_CIDR"):
            os.environ["PKR_VAR_builder_cidr"] = os.environ["BUILDER_CIDR"]
        cidr = ipaddress.IPv4Network(os.environ["PKR_VAR_builder_cidr"])
        if cidr.prefixlen != 32:
            parser.error("restrict builder SSH to one IPv4 /32")
        password = os.environ["PKR_VAR_desktop_password"]
        os.environ["PKR_VAR_subnet_id"] = os.environ["AWS_SUBNET_ID"]
        if args.action == "verify":
            from cold import verify

            verify(edition, str(cidr), password)
            return
    else:
        host = os.environ["CPU_BUILD_HOST"]
        if (
            not host
            or host.startswith("-")
            or any(
                c
                not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.-"
                for c in host
            )
        ):
            parser.error("CPU_BUILD_HOST must be a single SSH host")
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "cpu.tar"
        direct = args.action == "aws" and os.environ.get("HF_HUB_OFFLINE") != "1"
        os.environ["CPU_BUNDLE"] = str(path)
        os.environ.pop("CPU_DOWNLOADS", None)
        if direct:
            with ThreadPoolExecutor(4) as pool:
                locations = dict(pool.map(location, assets(edition)))
            manifest = Path(tmp) / "downloads.json"
            manifest.write_text(json.dumps(locations))
            os.environ["CPU_DOWNLOADS"] = str(manifest)
        bundle(edition, path, direct=direct)
        if args.action == "aws":
            os.environ["CPU_PYTHON"] = sys.executable
            run(
                "packer",
                "build",
                "-var",
                f"edition={edition}",
                "packer",
            )
        else:
            run(
                "ansible-playbook",
                "-i",
                host + ",",
                "-u",
                "user",
                "-e",
                f"edition={edition} cloud=generic",
                "build.yml",
            )


if __name__ == "__main__":
    main()
