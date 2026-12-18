#!/usr/bin/env bash
# Provision cumulative Base 39 offline desktop runtime dependencies on a clean
# Ubuntu 22.04 GPU builder started from Base 38 (ami-060c01f8ffb9767f5) with a
# 300 GiB gp3 root volume.
#
# Run as root on a base-image builder, never on a task VM:
#   sudo bash scripts/tools/provision_desktop_offline_deps.sh
#   sudo bash scripts/tools/provision_desktop_offline_deps.sh finalize
set -euo pipefail

[ "$(id -u)" -eq 0 ] || { echo "run as root" >&2; exit 1; }

TOOLS_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
SPEC_DIR="${TOOLS_DIR}/offline_desktop_runtime"
APT_SPEC="${SPEC_DIR}/apt-packages.json"
DOCKER_SPEC="${SPEC_DIR}/docker-config.json"
APT_GUARD="${SPEC_DIR}/apt_guard.py"

RECEIPT="/opt/osworld/offline-desktop-runtime.json"
DOCKER_RECEIPT="/opt/osworld/docker-runtime.json"
PYTHON_BASE="/opt/osworld/eval-venvs/dreamsim/bin/python"
EVAL_VENVS_ROOT="/opt/osworld/eval-venvs"
CAD_VENV="${EVAL_VENVS_ROOT}/cad"
DESKTOP_USER="user"
PYTORCH_CPU_INDEX="https://download.pytorch.org/whl/cpu"

if [ "${1:-}" = "finalize" ]; then
  rm -rf \
    "/home/${DESKTOP_USER}/.codex/tmp" \
    "/home/${DESKTOP_USER}/.cache/pip" "/home/${DESKTOP_USER}/.cache/uv" \
    /root/.cache/pip /root/.cache/uv \
    /var/lib/osworld-image/instance-id /var/lib/apt/lists/*
  apt-get clean
  systemctl stop docker.service docker.socket || true
  rm -f /var/lib/docker/engine-id /etc/ssh/ssh_host_*
  exec bash "${TOOLS_DIR}/provision_osworld_boot.sh" finalize
fi

exec > >(tee -a /var/log/osworld-base39-provision.log) 2>&1

test ! -e "$RECEIPT" || { echo "$RECEIPT already exists" >&2; exit 1; }
test -x "$PYTHON_BASE" || { echo "Expected Base 38 standalone CPython at $PYTHON_BASE" >&2; exit 1; }
UV_BIN="$(command -v uv || echo "/home/${DESKTOP_USER}/.local/bin/uv")"
test -x "$UV_BIN" || { echo "Missing uv binary" >&2; exit 1; }
(. /etc/os-release && test "$ID" = "ubuntu" && test "$VERSION_ID" = "22.04")

BUILD_DIR="$(mktemp -d /tmp/osworld-base39-build.XXXXXX)"
cleanup() {
  if [ -f "$BUILD_DIR/sources.list.bak" ]; then
    mv "$BUILD_DIR/sources.list.bak" /etc/apt/sources.list
  fi
  rm -rf "$BUILD_DIR"
}
trap cleanup EXIT

export UV_CACHE_DIR="$BUILD_DIR/uv-cache"
export PIP_CACHE_DIR="$BUILD_DIR/pip-cache"
export PYTHONDONTWRITEBYTECODE=1

echo "=== [1/5] Disabling ufw (AWS Peer SG owns inter-VM boundaries) ==="
if command -v ufw >/dev/null 2>&1; then
  ufw disable || true
  systemctl disable --now ufw.service 2>/dev/null || true
fi

echo "=== [2/5] Running APT zero-drift simulation guardrail and installing pinned packages ==="
cp /etc/apt/sources.list "$BUILD_DIR/sources.list.bak"
sed -i 's|http://hk.archive.ubuntu.com/ubuntu|http://archive.ubuntu.com/ubuntu|g' /etc/apt/sources.list
apt-get -o Acquire::Retries=5 -o DPkg::Lock::Timeout=600 update -qq

apt-mark showhold > "$BUILD_DIR/holds.txt"
mapfile -t APT_TARGETS < <(python3 -I -B "$APT_GUARD" compute-targets --spec "$APT_SPEC")
if [ "${#APT_TARGETS[@]}" -gt 0 ]; then
  DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=600 \
    install --simulate --no-install-recommends "${APT_TARGETS[@]}" \
    > "$BUILD_DIR/apt-simulate.txt"
  python3 -I -B "$APT_GUARD" check-simulate \
    --spec "$APT_SPEC" --simulate-file "$BUILD_DIR/apt-simulate.txt" --holds-file "$BUILD_DIR/holds.txt"
  DEBIAN_FRONTEND=noninteractive apt-get -o Acquire::Retries=5 -o DPkg::Lock::Timeout=600 \
    install -y --no-install-recommends "${APT_TARGETS[@]}"
fi

mapfile -t HOLD_PKGS < <(python3 -I -B -c 'import json,sys; print("\n".join(json.load(open(sys.argv[1]))["hold_packages"]))' "$APT_SPEC")
[ "${#HOLD_PKGS[@]}" -eq 0 ] || apt-mark hold "${HOLD_PKGS[@]}"

mv "$BUILD_DIR/sources.list.bak" /etc/apt/sources.list
rm -rf /var/lib/apt/lists/*
apt-get clean

echo "=== [3/5] Provisioning 3-tier read-only Python eval venvs ==="
"$UV_BIN" pip install --python "${CAD_VENV}/bin/python" \
  --no-deps --only-binary=:all: --require-hashes --no-compile \
  -r "${SPEC_DIR}/cad-extra.lock"
"$UV_BIN" pip check --python "${CAD_VENV}/bin/python"
chown -R root:root "$CAD_VENV"
chmod -R a+rX,go-w "$CAD_VENV"
runuser -u "$DESKTOP_USER" -- "${CAD_VENV}/bin/python" -I -B "${TOOLS_DIR}/cad_runtime/verify.py"

install_locked_venv() {
  local name="$1" lock_file="$2" use_torch_cpu="$3"
  local venv_dir="${EVAL_VENVS_ROOT}/${name}" extra_args=()
  test ! -e "$venv_dir" || { echo "Refusing to overwrite existing venv: $venv_dir" >&2; exit 1; }
  "$UV_BIN" venv --python "$PYTHON_BASE" "$venv_dir"
  if [ "$use_torch_cpu" = "yes" ]; then
    extra_args=(--extra-index-url "$PYTORCH_CPU_INDEX" --index-strategy unsafe-best-match)
  fi
  "$UV_BIN" pip install --python "${venv_dir}/bin/python" \
    --no-deps --only-binary=:all: --require-hashes --no-compile \
    "${extra_args[@]}" -r "$lock_file"
  "$UV_BIN" pip check --python "${venv_dir}/bin/python"
  chown -R root:root "$venv_dir"
  chmod -R a+rX,go-w "$venv_dir"
}

install_locked_venv "common" "${SPEC_DIR}/common.lock" "no"
install_locked_venv "task3_013_viewer" "${SPEC_DIR}/task3_013_viewer.lock" "no"
install_locked_venv "task3_017" "${SPEC_DIR}/task3_017.lock" "yes"
install_locked_venv "task3_025" "${SPEC_DIR}/task3_025.lock" "yes"
install_locked_venv "task3_033" "${SPEC_DIR}/task3_033.lock" "no"
install_locked_venv "task3_037_analysis" "${SPEC_DIR}/task3_037_analysis.lock" "no"

echo "=== [4/5] Configuring Docker, retiring 3-039 EDA, pulling FUXA, and writing receipts ==="
python3 -I -B "$APT_GUARD" write-daemon-json --docker-config "$DOCKER_SPEC" --target /etc/docker/daemon.json
chmod 0644 /etc/docker/daemon.json
install -d -m 0755 /etc/docker/certs.d
systemctl restart docker.service

python3 -I -B - "$SPEC_DIR" "$DOCKER_RECEIPT" "$RECEIPT" <<'PY'
import hashlib, json, os, subprocess, sys
from pathlib import Path

spec_dir, docker_receipt_path, receipt_path = (Path(p) for p in sys.argv[1:4])
apt_spec = json.loads((spec_dir / "apt-packages.json").read_text(encoding="utf-8"))
docker_spec = json.loads((spec_dir / "docker-config.json").read_text(encoding="utf-8"))

def run(cmd: list[str]) -> str:
    return subprocess.check_output(cmd, text=True).strip()

def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()

# Retire 3-039 SKY130 EDA image and eda-tool links without touching native ngspice.
for ref in docker_spec["remove_images"]:
    if subprocess.run(["docker", "image", "inspect", ref], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0:
        subprocess.run(["docker", "rmi", "-f", ref], check=True)
eda = docker_spec["remove_eda_artifacts"]
launcher = Path(eda["launcher"])
for cand in (Path(p) for p in eda["symlink_candidates"]):
    if cand.is_symlink() and cand.resolve(strict=False) == launcher:
        cand.unlink()
for p in (Path(x) for x in [eda["launcher"], eda["receipt"], *eda["desktop_entries"]]):
    if p.exists() or p.is_symlink():
        p.unlink()

# Pull pinned FUXA image and inspect preserved workplace_runtime + meeting_runtime images.
fuxa_ref = docker_spec["pull_images"]["fuxa"]
subprocess.run(["docker", "pull", "-q", fuxa_ref], check=True)
subprocess.run(["docker", "builder", "prune", "-af"], stdout=subprocess.DEVNULL, check=False)

daemon_path = Path("/etc/docker/daemon.json")
daemon_cfg = json.loads(daemon_path.read_text(encoding="utf-8"))
docker_payload = {
    "schema": "osworld-docker-runtime-v1",
    "docker_package_version": run(["dpkg-query", "-W", "-f=${Version}", "docker.io"]),
    "docker_compose_package_version": run(["dpkg-query", "-W", "-f=${Version}", "docker-compose-v2"]),
    "daemon_json_path": str(daemon_path),
    "daemon_json_sha256": sha256_file(daemon_path),
    "storage_driver": run(["docker", "info", "--format", "{{.Driver}}"]),
    "containerd_snapshotter": bool((daemon_cfg.get("features") or {}).get("containerd-snapshotter")),
    "insecure_registries": daemon_cfg["insecure-registries"],
    "fuxa_image": fuxa_ref,
    "fuxa_image_id": run(["docker", "image", "inspect", "--format", "{{.Id}}", fuxa_ref]),
    "preserved_workplace_images": {
        k: run(["docker", "image", "inspect", "--format", "{{.Id}}", ref])
        for k, ref in docker_spec["preserved_workplace_images"].items()
    },
    "preserved_meeting_images": {
        k: run(["docker", "image", "inspect", "--format", "{{.Id}}", ref])
        for k, ref in docker_spec["preserved_meeting_images"].items()
    },
}
docker_receipt_path.write_text(json.dumps(docker_payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")

all_apt = sorted(set(apt_spec["pinned_and_held"]) | set(apt_spec["ensure_present"]))
apt_versions = dict(
    line.split("\t", 1)
    for line in run(["dpkg-query", "-W", "-f=${Package}\t${Version}\n", *all_apt]).splitlines()
    if "\t" in line
)
binary_sha256 = {}
for binary_str, expected_sha in apt_spec["expected_binary_sha256"].items():
    actual = sha256_file(Path(binary_str))
    if actual != expected_sha:
        raise RuntimeError(f"Binary SHA-256 mismatch for {binary_str}: {actual} != {expected_sha}")
    binary_sha256[binary_str] = actual

venv_names = ("cad", "common", "task3_013_viewer", "task3_017", "task3_025", "task3_033", "task3_037_analysis")
eval_venvs = {
    name: {
        "python": f"/opt/osworld/eval-venvs/{name}/bin/python",
        "python_version": run([f"/opt/osworld/eval-venvs/{name}/bin/python", "-I", "-c", "import platform; print(platform.python_version())"]),
        "lockfile": "cad-extra.lock" if name == "cad" else f"{name}.lock",
    }
    for name in venv_names
}

st = os.statvfs("/")
receipt_payload = {
    "schema": "osworld-gpu-base39-offline-desktop-v1",
    "apt_packages": apt_versions,
    "binary_sha256": binary_sha256,
    "docker_runtime_receipt": str(docker_receipt_path),
    "docker_runtime_receipt_sha256": sha256_file(docker_receipt_path),
    "fuxa_image": docker_payload["fuxa_image"],
    "fuxa_image_id": docker_payload["fuxa_image_id"],
    "eval_venvs": eval_venvs,
    "root_fs_gib": {
        "total": round((st.f_blocks * st.f_frsize) / (1024**3), 2),
        "used": round(((st.f_blocks - st.f_bfree) * st.f_frsize) / (1024**3), 2),
        "avail": round((st.f_bavail * st.f_frsize) / (1024**3), 2),
    },
}
receipt_path.write_text(json.dumps(receipt_payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
PY
chmod 0644 "$DOCKER_RECEIPT" "$RECEIPT"

echo "=== [5/5] Running Base 39 self-verification matrix ==="
VERIFY_ARGS=(--spec-dir "$SPEC_DIR" --user "$DESKTOP_USER" --min-free-gib 65)
if command -v nvidia-smi >/dev/null 2>&1 && nvidia-smi >/dev/null 2>&1; then
  VERIFY_ARGS+=(--require-gpu)
fi
python3 -I -B "${TOOLS_DIR}/verify_desktop_offline_matrix.py" "${VERIFY_ARGS[@]}"

df -h /
echo "Base 39 provision complete; run 'sudo bash scripts/tools/provision_desktop_offline_deps.sh finalize' before AMI capture"
