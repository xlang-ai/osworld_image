#!/usr/bin/env bash
# Provision cumulative Base 40 pinned Ubuntu 22.04 APT tools (imagemagick,
# libtiff5) and preinstalled FlightGear 2024.1.7 runtime on a clean Ubuntu 22.04
# GPU builder started from Base 39 (ami-0d6a5b71a14a16350) with a 300 GiB gp3
# root volume.
#
# Deliberately makes ZERO changes to system Python 3.10 or Base 39 eval-venvs
# so Ubuntu 22.04 distro packages (geopandas, PIL.ImageTk, scipy, rasterio)
# remain 100% untouched. Task-specific Python wheels are delivered per-task from
# Hugging Face during setup().
#
# NOTE: Per DEVELOPER.md ("Task PR scope"), AMI capture and the resulting
# desktop_env/providers/aws/ubuntu_gpu_base40.json profile belong in a
# dedicated image validation step after building and verifying the AMI.
#
# Run as root on a base-image builder, never on a task VM:
#   sudo HF_TOKEN=... bash scripts/tools/provision_base40_creator_and_flightgear.sh
#   sudo bash scripts/tools/provision_base40_creator_and_flightgear.sh finalize
#
# Alternatively, pre-stage the two pinned FlightGear archives in a directory and
# pass OSWORLD_FLIGHTGEAR_CACHE_DIR=/path/to/cache (HF_TOKEN is not required in
# that case; byte sizes and SHA-256 checksums are always verified).
set -euo pipefail

[ "$(id -u)" -eq 0 ] || { echo "run as root" >&2; exit 1; }

TOOLS_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
SPEC_DIR="${TOOLS_DIR}/base40_runtime"
APT_SPEC="${SPEC_DIR}/apt-packages.json"
FG_MANIFEST="${SPEC_DIR}/flightgear-manifest.json"
APT_GUARD="${TOOLS_DIR}/offline_desktop_runtime/apt_guard.py"
BASE40_HELPERS="${SPEC_DIR}/helpers.py"

BASE39_RECEIPT="/opt/osworld/offline-desktop-runtime.json"
FG_ROOT="/opt/osworld/flightgear-2024.1.7"
FG_RECEIPT="/opt/osworld/flightgear-runtime.json"
BASE40_RECEIPT="/opt/osworld/base40-flightgear-apt-runtime.json"
SYSTEM_PYTHON="/usr/bin/python3"
DESKTOP_USER="user"

if [ "${1:-}" = "finalize" ]; then
  rm -rf \
    "/home/${DESKTOP_USER}/.codex/tmp" \
    "/home/${DESKTOP_USER}/.fgfs" \
    /var/lib/osworld-image/instance-id /var/lib/apt/lists/*
  apt-get clean
  systemctl stop docker.service docker.socket || true
  rm -f /var/lib/docker/engine-id /etc/ssh/ssh_host_*
  exec bash "${TOOLS_DIR}/provision_osworld_boot.sh" finalize
fi

exec > >(tee -a /var/log/osworld-base40-provision.log) 2>&1

test ! -e "$FG_RECEIPT" || { echo "$FG_RECEIPT already exists" >&2; exit 1; }
test ! -e "$BASE40_RECEIPT" || { echo "$BASE40_RECEIPT already exists" >&2; exit 1; }
test ! -e "$FG_ROOT" || { echo "Refusing to overwrite existing FlightGear tree: $FG_ROOT" >&2; exit 1; }
test -f "$BASE39_RECEIPT" || { echo "Expected Base 39 receipt at $BASE39_RECEIPT" >&2; exit 1; }
test -x "$SYSTEM_PYTHON" || { echo "Missing system python3 at $SYSTEM_PYTHON" >&2; exit 1; }
(. /etc/os-release && test "$ID" = "ubuntu" && test "$VERSION_ID" = "22.04")
PY_MINOR="$("$SYSTEM_PYTHON" -I -B -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"
test "$PY_MINOR" = "3.10" || { echo "Expected system Python 3.10, got $PY_MINOR" >&2; exit 1; }

BUILD_DIR="$(mktemp -d /tmp/osworld-base40-build.XXXXXX)"
cleanup() {
  if [ -f "$BUILD_DIR/sources.list.bak" ]; then
    mv "$BUILD_DIR/sources.list.bak" /etc/apt/sources.list
  fi
  rm -rf "$BUILD_DIR"
}
trap cleanup EXIT

export PYTHONDONTWRITEBYTECODE=1

echo "=== [1/4] Running APT zero-drift simulation guardrail and installing imagemagick + libtiff5 ==="
cp /etc/apt/sources.list "$BUILD_DIR/sources.list.bak"
sed -i 's|http://hk.archive.ubuntu.com/ubuntu|http://archive.ubuntu.com/ubuntu|g' /etc/apt/sources.list
apt-get -o Acquire::Retries=5 -o DPkg::Lock::Timeout=600 update -qq

apt-mark showhold > "$BUILD_DIR/holds.txt"
mapfile -t APT_TARGETS < <("$SYSTEM_PYTHON" -I -B "$APT_GUARD" compute-targets --spec "$APT_SPEC")
if [ "${#APT_TARGETS[@]}" -gt 0 ]; then
  DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=600 \
    install --simulate --no-install-recommends "${APT_TARGETS[@]}" \
    > "$BUILD_DIR/apt-simulate.txt"
  "$SYSTEM_PYTHON" -I -B "$BASE40_HELPERS" check-simulate \
    --spec "$APT_SPEC" --simulate-file "$BUILD_DIR/apt-simulate.txt" --holds-file "$BUILD_DIR/holds.txt"
  DEBIAN_FRONTEND=noninteractive apt-get -o Acquire::Retries=5 -o DPkg::Lock::Timeout=600 \
    install -y --no-install-recommends "${APT_TARGETS[@]}"
fi

mapfile -t HOLD_PKGS < <("$SYSTEM_PYTHON" -I -B -c 'import json,sys; print("\n".join(json.load(open(sys.argv[1]))["hold_packages"]))' "$APT_SPEC")
[ "${#HOLD_PKGS[@]}" -eq 0 ] || apt-mark hold "${HOLD_PKGS[@]}"

mv "$BUILD_DIR/sources.list.bak" /etc/apt/sources.list
rm -rf /var/lib/apt/lists/*
apt-get clean

for bin_path in /usr/bin/import /usr/bin/convert /usr/bin/identify; do
  test -x "$bin_path" || { echo "Missing required ImageMagick binary: $bin_path" >&2; exit 1; }
done
ldconfig
LDCONFIG_OUT="$(ldconfig -p)"
grep -q 'libtiff\.so\.5' <<< "$LDCONFIG_OUT" || { echo "Missing required shared library: libtiff.so.5" >&2; exit 1; }

echo "=== [2/4] Fetching, verifying, and extracting FlightGear 2024.1.7 into ${FG_ROOT} ==="
FG_STAGE="$BUILD_DIR/fg-archives"
mkdir -p -m 0700 "$FG_STAGE"

fetch_fg_archive() {
  local name="$1" dest="$2"
  local repo_id revision rel_path url
  if [ -n "${OSWORLD_FLIGHTGEAR_CACHE_DIR:-}" ] && [ -f "${OSWORLD_FLIGHTGEAR_CACHE_DIR}/${name}" ]; then
    cp "${OSWORLD_FLIGHTGEAR_CACHE_DIR}/${name}" "$dest"
  else
    if [ -z "${HF_TOKEN:-}" ]; then
      echo "Set HF_TOKEN or OSWORLD_FLIGHTGEAR_CACHE_DIR to fetch private FlightGear archive: ${name}" >&2
      exit 1
    fi
    repo_id="$("$SYSTEM_PYTHON" -I -B -c 'import json,sys; print(json.load(open(sys.argv[1]))["repo_id"])' "$FG_MANIFEST")"
    revision="$("$SYSTEM_PYTHON" -I -B -c 'import json,sys; print(json.load(open(sys.argv[1]))["revision"])' "$FG_MANIFEST")"
    rel_path="$("$SYSTEM_PYTHON" -I -B -c 'import json,sys; print(json.load(open(sys.argv[1]))["files"][sys.argv[2]]["path"])' "$FG_MANIFEST" "$name")"
    url="https://huggingface.co/datasets/${repo_id}/resolve/${revision}/${rel_path}"
    if [ ! -f "$BUILD_DIR/hf-curl.cfg" ]; then
      umask 077
      printf 'header = "Authorization: Bearer %s"\n' "$HF_TOKEN" > "$BUILD_DIR/hf-curl.cfg"
      umask 022
    fi
    curl -fsSL --retry 5 --retry-delay 5 --connect-timeout 30 \
      -K "$BUILD_DIR/hf-curl.cfg" -o "$dest" "$url"
  fi
  "$SYSTEM_PYTHON" -I -B "$BASE40_HELPERS" verify-archive \
    --manifest "$FG_MANIFEST" --name "$name" --path "$dest"
}

FG_APPIMAGE_NAME="flightgear-2024.1.7-linux-amd64.AppImage"
FG_DATA_NAME="FlightGear-2024.1.7-data.txz"
fetch_fg_archive "$FG_APPIMAGE_NAME" "${FG_STAGE}/${FG_APPIMAGE_NAME}"
fetch_fg_archive "$FG_DATA_NAME" "${FG_STAGE}/${FG_DATA_NAME}"
rm -f "$BUILD_DIR/hf-curl.cfg"

install -d -m 0755 /opt/osworld
install -d -m 0755 "$FG_ROOT"

FG_APP_EXTRACT="$BUILD_DIR/fg-app-extract"
mkdir -p "$FG_APP_EXTRACT"
chmod 0755 "${FG_STAGE}/${FG_APPIMAGE_NAME}"
(
  cd "$FG_APP_EXTRACT"
  "${FG_STAGE}/${FG_APPIMAGE_NAME}" --appimage-extract >/dev/null
)
test -d "${FG_APP_EXTRACT}/squashfs-root" || { echo "AppImage extraction did not produce squashfs-root" >&2; exit 1; }
mv "${FG_APP_EXTRACT}/squashfs-root" "${FG_ROOT}/appdir"
test -f "${FG_ROOT}/appdir/AppRun" || { echo "Extracted FlightGear appdir missing AppRun" >&2; exit 1; }

FG_DATA_EXTRACT="$BUILD_DIR/fg-data-extract"
mkdir -p "$FG_DATA_EXTRACT"
tar --no-same-owner -xf "${FG_STAGE}/${FG_DATA_NAME}" -C "$FG_DATA_EXTRACT"
if [ -d "${FG_DATA_EXTRACT}/fgdata_2024_1" ]; then
  mv "${FG_DATA_EXTRACT}/fgdata_2024_1" "${FG_ROOT}/fgdata"
elif [ -d "${FG_DATA_EXTRACT}/fgdata" ]; then
  mv "${FG_DATA_EXTRACT}/fgdata" "${FG_ROOT}/fgdata"
else
  echo "Unexpected FlightGear FGData archive layout in ${FG_DATA_EXTRACT}" >&2
  exit 1
fi
test -f "${FG_ROOT}/fgdata/Airports/apt.dat.gz" || { echo "FGData missing Airports/apt.dat.gz" >&2; exit 1; }
test -d "${FG_ROOT}/fgdata/Video" || { echo "FGData missing Video directory" >&2; exit 1; }

rm -rf "$FG_STAGE" "$FG_APP_EXTRACT" "$FG_DATA_EXTRACT"
chown -R root:root "$FG_ROOT"
chmod -R a+rX,go-w "$FG_ROOT"
chmod a+rx "${FG_ROOT}/appdir/AppRun"

echo "=== [3/4] Writing FlightGear and Base 40 runtime receipts ==="
"$SYSTEM_PYTHON" -I -B "$BASE40_HELPERS" write-flightgear-receipt \
  --manifest "$FG_MANIFEST" --target "$FG_RECEIPT"
chown root:root "$FG_RECEIPT"
chmod 0644 "$FG_RECEIPT"

"$SYSTEM_PYTHON" -I -B "$BASE40_HELPERS" write-base40-receipt \
  --spec-dir "$SPEC_DIR" --fg-receipt "$FG_RECEIPT" --target "$BASE40_RECEIPT"
chown root:root "$BASE40_RECEIPT"
chmod 0644 "$BASE40_RECEIPT"

echo "=== [4/4] Verifying APT tools, FlightGear contract, preserved distro Python, and Base 39 matrix ==="
for tool in import convert identify; do
  VER_OUT="$(runuser -u "$DESKTOP_USER" -- "$tool" -version 2>&1)"
  grep -qi "ImageMagick" <<< "$VER_OUT"
done

"$SYSTEM_PYTHON" -I -B "$BASE40_HELPERS" validate-flightgear \
  --manifest "$FG_MANIFEST" --root "$FG_ROOT" --receipt "$FG_RECEIPT" --expected-uid 0
runuser -u "$DESKTOP_USER" -- test -x "${FG_ROOT}/appdir/AppRun" -a -r "${FG_ROOT}/fgdata/Airports/apt.dat.gz"

runuser -u "$DESKTOP_USER" -- "$SYSTEM_PYTHON" -I -B "$BASE40_HELPERS" verify-distro-python
runuser -u "$DESKTOP_USER" -- "$SYSTEM_PYTHON" -B "$BASE40_HELPERS" verify-distro-python

VERIFY_ARGS=(--user "$DESKTOP_USER" --min-free-gib 65.0)
if command -v nvidia-smi >/dev/null 2>&1 && nvidia-smi >/dev/null 2>&1; then
  VERIFY_ARGS+=(--require-gpu)
fi
"$SYSTEM_PYTHON" -I -B "${TOOLS_DIR}/verify_desktop_offline_matrix.py" "${VERIFY_ARGS[@]}"

df -h /
echo "Base 40 provision complete; run 'sudo bash scripts/tools/provision_base40_creator_and_flightgear.sh finalize' before AMI capture"
