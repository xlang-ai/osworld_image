#!/usr/bin/env bash
# Pull pinned L0 base OCI images into the Web Companion v1 Docker 29 containerd
# image store strictly by immutable @sha256 digest without rebuilding or
# squashing, verify byte-exact RootFS.Layers (diff_ids) against
# base-images.lock.json, and write /opt/osworld/web-companion-runtime.json.
#
# Usage (as root on the Web Companion builder after provision_web_companion_base.sh):
#   sudo bash scripts/tools/provision_web_companion_images.sh \
#     --lockfile /path/to/base-images.lock.json \
#     [--registry ghcr.io/xlang-ai] \
#     [--docker-config /tmp/web-docker-auth] \
#     [--min-free-gib 40]
set -euo pipefail

[ "$(id -u)" -eq 0 ] || { echo "run as root" >&2; exit 1; }

TOOLS_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
SPEC_DIR="${TOOLS_DIR}/web_companion_runtime"
L0_LOCK_HELPER="${SPEC_DIR}/l0_lock.py"
VERIFY_SCRIPT="${TOOLS_DIR}/verify_web_companion_offline.py"

BASE_RECEIPT="/opt/osworld/web-companion-base.json"
DOCKER_RECEIPT="/opt/osworld/docker-runtime.json"
RUNTIME_RECEIPT="/opt/osworld/web-companion-runtime.json"
DESKTOP_USER="user"

LOCKFILE=""
REGISTRY_OVERRIDE=""
DOCKER_CONFIG_DIR="${DOCKER_CONFIG:-}"
MIN_FREE_GIB="40"

while [ "$#" -gt 0 ]; do
  case "$1" in
    --lockfile)
      LOCKFILE="${2:-}"
      shift 2
      ;;
    --registry)
      REGISTRY_OVERRIDE="${2:-}"
      shift 2
      ;;
    --docker-config)
      DOCKER_CONFIG_DIR="${2:-}"
      shift 2
      ;;
    --min-free-gib)
      MIN_FREE_GIB="${2:-}"
      shift 2
      ;;
    *)
      echo "Unknown argument: $1" >&2
      exit 2
      ;;
  esac
done

test -n "$LOCKFILE" && test -f "$LOCKFILE" || {
  echo "Missing required --lockfile <base-images.lock.json>" >&2
  exit 1
}
test -f "$BASE_RECEIPT" || {
  echo "Missing $BASE_RECEIPT; run provision_web_companion_base.sh first" >&2
  exit 1
}
test -f "$DOCKER_RECEIPT" || { echo "Missing $DOCKER_RECEIPT" >&2; exit 1; }
test -f "$L0_LOCK_HELPER" || { echo "Missing $L0_LOCK_HELPER" >&2; exit 1; }
test -f "$VERIFY_SCRIPT" || { echo "Missing $VERIFY_SCRIPT" >&2; exit 1; }

exec > >(tee -a /var/log/osworld-web-companion-images-provision.log) 2>&1

scrub_registry_creds() {
  unset DOCKER_CONFIG || true
  rm -rf \
    /root/.docker/config.json \
    /home/ubuntu/.docker/config.json \
    "/home/${DESKTOP_USER}/.docker/config.json" \
    /root/.aws \
    /home/ubuntu/.aws \
    "/home/${DESKTOP_USER}/.aws" \
    /tmp/web-docker-auth* \
    /tmp/relay-docker-auth*
  case "${DOCKER_CONFIG_DIR:-}" in
    /run/web-docker-auth-web|/tmp/web-docker-auth*)
      rm -rf -- "$DOCKER_CONFIG_DIR"
      ;;
  esac
}
trap scrub_registry_creds EXIT

export PYTHONDONTWRITEBYTECODE=1
if [ -n "$DOCKER_CONFIG_DIR" ]; then
  export DOCKER_CONFIG="$DOCKER_CONFIG_DIR"
fi

echo "=== [1/4] Validating L0 lockfile ${LOCKFILE} ==="
python3 -I -B "$L0_LOCK_HELPER" validate-lock --lockfile "$LOCKFILE" >/dev/null

echo "=== [2/4] Pulling L0 base images by immutable digest (zero rebuild / zero squash) ==="
python3 -I -B - "$L0_LOCK_HELPER" "$LOCKFILE" "$REGISTRY_OVERRIDE" <<'PY'
import importlib.util
import json
from pathlib import Path
import subprocess
import sys

helper_path = Path(sys.argv[1])
lock_path = Path(sys.argv[2])
reg_override = sys.argv[3]

spec = importlib.util.spec_from_file_location("l0_lock", helper_path)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

lock = mod.normalize_l0_lock(json.loads(lock_path.read_text(encoding="utf-8")))
for entry in lock["images"]:
    pull_ref = mod.resolve_pull_ref(entry, reg_override)
    print(f"--- Pulling {entry['name']}: {pull_ref} ---", flush=True)
    subprocess.run(
        ["docker", "pull", "--platform", "linux/amd64", pull_ref],
        check=True,
    )
    insp_raw = subprocess.check_output(["docker", "image", "inspect", pull_ref], text=True)
    insp_list = json.loads(insp_raw)
    if not insp_list:
        raise RuntimeError(f"docker image inspect returned empty for {pull_ref}")
    ok, detail = mod.verify_inspected_image(entry, insp_list[0])
    if not ok:
        raise RuntimeError(f"L0 diff_ids verification FAILED: {detail}")
    print(f"OK: {detail}", flush=True)

    for ctag in entry["canonical_tags"]:
        subprocess.run(["docker", "tag", pull_ref, ctag], check=True)
        print(f"Tagged: {ctag}", flush=True)
PY

# Drop temporary registry auth env and scrub Docker/AWS credential artifacts
# immediately after pulls finish so verification probes never see them.
scrub_registry_creds

echo "=== [3/4] Updating ${DOCKER_RECEIPT} and writing ${RUNTIME_RECEIPT} ==="
python3 -I -B - "$L0_LOCK_HELPER" "$LOCKFILE" "$REGISTRY_OVERRIDE" "$BASE_RECEIPT" "$DOCKER_RECEIPT" "$RUNTIME_RECEIPT" <<'PY'
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys

helper_path = Path(sys.argv[1])
lock_path = Path(sys.argv[2])
reg_override = sys.argv[3]
base_receipt_path = Path(sys.argv[4])
docker_receipt_path = Path(sys.argv[5])
runtime_receipt_path = Path(sys.argv[6])

spec = importlib.util.spec_from_file_location("l0_lock", helper_path)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

lock = mod.normalize_l0_lock(json.loads(lock_path.read_text(encoding="utf-8")))
base_receipt = json.loads(base_receipt_path.read_text(encoding="utf-8"))
docker_receipt = json.loads(docker_receipt_path.read_text(encoding="utf-8"))

def resolve_config_id(entry, insp):
    cfg = mod.extract_config_id(insp)
    if cfg:
        return cfg
    try:
        raw_manifest = subprocess.check_output(
            ["ctr", "-n", "moby", "content", "get", entry["digest"]],
            text=True,
            stderr=subprocess.DEVNULL,
        )
        manifest = json.loads(raw_manifest)
        cfg = str(((manifest.get("config") or {}).get("digest")) or "").strip()
        if cfg:
            return cfg
    except Exception:
        pass
    return ""

l0_summary = {}
for entry in lock["images"]:
    pull_ref = mod.resolve_pull_ref(entry, reg_override)
    insp = json.loads(subprocess.check_output(["docker", "image", "inspect", pull_ref], text=True))[0]
    ok, detail = mod.verify_inspected_image(entry, insp)
    if not ok:
        raise RuntimeError(detail)
    observed_cfg = resolve_config_id(entry, insp)
    expected_cfg = str(entry.get("config_id") or "")
    if expected_cfg and observed_cfg != expected_cfg:
        raise RuntimeError(
            f"{entry['name']}: OCI manifest config_id mismatch: got {observed_cfg!r}, expected {expected_cfg!r}"
        )
    l0_summary[entry["name"]] = {
        "repository": entry["repository"],
        "tag": entry["tag"],
        "digest": entry["digest"],
        "config_id": observed_cfg or expected_cfg,
        "image_id": insp.get("Id"),
        "platform": entry["platform"],
        "diff_ids": entry["diff_ids"],
        "canonical_tags": entry["canonical_tags"],
        "size_bytes": insp.get("Size"),
    }

docker_receipt["l0_images"] = l0_summary
docker_receipt_path.write_text(
    json.dumps(docker_receipt, indent=2, sort_keys=True) + "\n",
    encoding="utf-8",
)
docker_receipt_sha = hashlib.sha256(docker_receipt_path.read_bytes()).hexdigest()

stat = os.statvfs("/")
payload = {
    "schema": "osworld-web-companion-runtime-v1",
    "phase_server_python": base_receipt["phase_server_python"],
    "osworld_server_commit": base_receipt["osworld_server_commit"],
    "osworld_server_main_sha256": base_receipt["osworld_server_main_sha256"],
    "base_receipt": str(base_receipt_path),
    "base_receipt_sha256": hashlib.sha256(base_receipt_path.read_bytes()).hexdigest(),
    "docker_runtime_receipt": str(docker_receipt_path),
    "docker_runtime_receipt_sha256": docker_receipt_sha,
    "l0_images": l0_summary,
    "root_fs_gib": {
        "total": round((stat.f_blocks * stat.f_frsize) / (1024**3), 2),
        "used": round(((stat.f_blocks - stat.f_bfree) * stat.f_frsize) / (1024**3), 2),
        "avail": round((stat.f_bavail * stat.f_frsize) / (1024**3), 2),
    },
}
runtime_receipt_path.write_text(
    json.dumps(payload, indent=2, sort_keys=True) + "\n",
    encoding="utf-8",
)
print(runtime_receipt_path.read_text(encoding="utf-8"))
PY
chmod 0644 "$DOCKER_RECEIPT" "$RUNTIME_RECEIPT"

echo "=== [4/4] Running full Web Companion V2 self-verification matrix ==="
python3 -I -B "$VERIFY_SCRIPT" \
  --section all \
  --spec-dir "$SPEC_DIR" \
  --lockfile "$LOCKFILE" \
  --registry-override "$REGISTRY_OVERRIDE" \
  --user "$DESKTOP_USER" \
  --min-free-gib "$MIN_FREE_GIB"

df -h /
echo "Web Companion v1 L0 images provisioned and verified; run 'sudo bash scripts/tools/provision_web_companion_base.sh finalize' before AMI capture"
