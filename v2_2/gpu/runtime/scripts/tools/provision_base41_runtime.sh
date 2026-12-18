#!/usr/bin/env bash
# Provision cumulative Base 41 offline runtimes on a clean Ubuntu 22.04 GPU
# builder started from Base 40 (receipt /opt/osworld/base40-flightgear-apt-runtime.json)
# with a 300 GiB gp3 root volume.
#
# Current Base 41 components:
#   - Purge legacy Ubuntu 22.04 distro gnome-calls (42~beta.1-1) while marking
#     all of its installed direct runtime dependencies manual and leaving every
#     other APT package/hold 100% untouched (eliminates the auto-started
#     /usr/bin/gnome-calls --daemon that hijacks task_2_020's GNOME Calls 42.0).
#   - Preinstalled patched GNOME Calls 42.0 under /opt/rental-phone (read-only,
#     inert with no autostart/desktop entry until configured by task_2_020).
#   - Preloaded osworld-rental/* offline Docker images (4 bundles, 12 tags)
#     consumed directly by task_2_020 without per-run HF download.
#   - Preinstalled JaamSim 2026-08 with an isolated OpenJDK 21 JRE under
#     /opt/osworld/jaamsim-2026-08 and launcher /usr/local/bin/jaamsim (leaves
#     system held openjdk-17-jre, /usr/bin/java, and JAVA_HOME 100% untouched).
#   - Preinstalled Godot 4.7.2-stable editor, Linux/X11 export templates
#     (4.7.2.stable), and offline XML class reference docs under
#     /opt/godot/4.7.2-stable (consumed automatically by task_3_099 and any
#     future Godot 4 tasks without runtime download).
#   - Patched Speed Dreams 2.4.2 modules for the official race in task_3_067.
#
# Deliberately makes ZERO changes to system Python 3.10, Base 39 eval-venvs, or
# any other Base 39/40 APT package/hold so all other tasks remain 100% untouched.
#
# Run as root on a base-image builder, never on a task VM:
#   sudo OSWORLD_BASE41_CACHE_DIR=/path/to/cache HF_TOKEN=... \
#     bash scripts/tools/provision_base41_runtime.sh
#   sudo bash scripts/tools/provision_base41_runtime.sh finalize
#
# Stage the two verified binaries (librobottools.so and standardgame.so) from
# the Speed Dreams 2.4.2 build in #472 under
# OSWORLD_BASE41_CACHE_DIR/speeddreams-official-race-v1/. Both are required.
# Other pinned archives can also be staged in OSWORLD_BASE41_CACHE_DIR.
set -euo pipefail

[ "$(id -u)" -eq 0 ] || { echo "run as root" >&2; exit 1; }

TOOLS_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
SPEC_DIR="${TOOLS_DIR}/base41_runtime"
GODOT_MANIFEST="${SPEC_DIR}/godot-manifest.json"
JAAMSIM_MANIFEST="${SPEC_DIR}/jaamsim-manifest.json"
RENTAL_MANIFEST="${SPEC_DIR}/rental-manifest.json"
BASE41_HELPERS="${SPEC_DIR}/helpers.py"

BASE39_RECEIPT="/opt/osworld/offline-desktop-runtime.json"
BASE40_RECEIPT="/opt/osworld/base40-flightgear-apt-runtime.json"
GODOT_VERSION="4.7.2-stable"
GODOT_TEMPLATE_DIR="4.7.2.stable"
GODOT_ROOT="/opt/godot/${GODOT_VERSION}"
GODOT_RECEIPT="/opt/osworld/godot-runtime.json"
JAAMSIM_VERSION="2026-08"
JAAMSIM_ROOT="/opt/osworld/jaamsim-${JAAMSIM_VERSION}"
JAAMSIM_LAUNCHER="/usr/local/bin/jaamsim"
JAAMSIM_RECEIPT="/opt/osworld/jaamsim-runtime.json"
RENTAL_PHONE_ROOT="/opt/rental-phone"
RENTAL_PHONE_RECEIPT="/opt/osworld/rental-phone-runtime.json"
RENTAL_DOCKER_RECEIPT="/opt/osworld/rental-docker-images.json"
BASE41_RECEIPT="/opt/osworld/base41-runtime.json"
SPEEDDREAMS_RECEIPT="/opt/osworld/speeddreams-official-race-v1.json"
SYSTEM_PYTHON="/usr/bin/python3"
DESKTOP_USER="user"

if [ "${1:-}" = "finalize" ]; then
  rm -rf \
    "/home/${DESKTOP_USER}/.codex/tmp" \
    "/home/${DESKTOP_USER}/.cache/godot" \
    "/home/${DESKTOP_USER}/.local/share/godot/shader_cache" \
    "/home/${DESKTOP_USER}/.config/calls" \
    /var/lib/osworld-image/instance-id /var/lib/apt/lists/*
  apt-get clean
  systemctl stop docker.service docker.socket || true
  rm -f /var/lib/docker/engine-id /etc/ssh/ssh_host_*
  exec bash "${TOOLS_DIR}/provision_osworld_boot.sh" finalize
fi

exec > >(tee -a /var/log/osworld-base41-provision.log) 2>&1

test ! -e "$GODOT_RECEIPT" || { echo "$GODOT_RECEIPT already exists" >&2; exit 1; }
test ! -e "$JAAMSIM_RECEIPT" || { echo "$JAAMSIM_RECEIPT already exists" >&2; exit 1; }
test ! -e "$RENTAL_PHONE_RECEIPT" || { echo "$RENTAL_PHONE_RECEIPT already exists" >&2; exit 1; }
test ! -e "$RENTAL_DOCKER_RECEIPT" || { echo "$RENTAL_DOCKER_RECEIPT already exists" >&2; exit 1; }
test ! -e "$BASE41_RECEIPT" || { echo "$BASE41_RECEIPT already exists" >&2; exit 1; }
test ! -e "$GODOT_ROOT" || { echo "Refusing to overwrite existing Godot tree: $GODOT_ROOT" >&2; exit 1; }
test ! -e "$JAAMSIM_ROOT" || { echo "Refusing to overwrite existing JaamSim tree: $JAAMSIM_ROOT" >&2; exit 1; }
test ! -e "$RENTAL_PHONE_ROOT" || { echo "Refusing to overwrite existing rental-phone tree: $RENTAL_PHONE_ROOT" >&2; exit 1; }
test -f "$BASE39_RECEIPT" || { echo "Expected Base 39 receipt at $BASE39_RECEIPT" >&2; exit 1; }
test -f "$BASE40_RECEIPT" || { echo "Expected Base 40 receipt at $BASE40_RECEIPT" >&2; exit 1; }
test -x "$SYSTEM_PYTHON" || { echo "Missing system python3 at $SYSTEM_PYTHON" >&2; exit 1; }
command -v zstd >/dev/null 2>&1 || { echo "Missing zstd binary required for archive extraction" >&2; exit 1; }
command -v docker >/dev/null 2>&1 || { echo "Missing docker binary required for rental image preloading" >&2; exit 1; }
(. /etc/os-release && test "$ID" = "ubuntu" && test "$VERSION_ID" = "22.04")
PY_MINOR="$("$SYSTEM_PYTHON" -I -B -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"
test "$PY_MINOR" = "3.10" || { echo "Expected system Python 3.10, got $PY_MINOR" >&2; exit 1; }

BUILD_DIR="$(mktemp -d /tmp/osworld-base41-build.XXXXXX)"
SMOKE_DIR=""
JS_SMOKE_DIR=""
cleanup() {
  if [ -n "$SMOKE_DIR" ]; then
    rm -rf "$SMOKE_DIR"
  fi
  if [ -n "$JS_SMOKE_DIR" ]; then
    rm -rf "$JS_SMOKE_DIR"
  fi
  rm -rf "$BUILD_DIR"
}
trap cleanup EXIT

export PYTHONDONTWRITEBYTECODE=1

fetch_hf_dataset_file() {
  local repo_id="$1" revision="$2" rel_path="$3" cache_name="$4" dest_path="$5"
  local cache_dir=""
  for cand in "${OSWORLD_BASE41_CACHE_DIR:-}" "${OSWORLD_GODOT_CACHE_DIR:-}"; do
    if [ -n "$cand" ] && [ -f "${cand}/${cache_name}" ]; then
      cache_dir="$cand"
      break
    fi
  done
  if [ -n "$cache_dir" ]; then
    cp "${cache_dir}/${cache_name}" "$dest_path"
    return 0
  fi
  if [ -z "${HF_TOKEN:-}" ]; then
    echo "Set HF_TOKEN or OSWORLD_BASE41_CACHE_DIR to fetch private archive: ${cache_name}" >&2
    exit 1
  fi
  local url="https://huggingface.co/datasets/${repo_id}/resolve/${revision}/${rel_path}"
  umask 077
  printf 'header = "Authorization: Bearer %s"\n' "$HF_TOKEN" > "$BUILD_DIR/hf-curl.cfg"
  umask 022
  curl -fsSL --retry 5 --retry-delay 5 --connect-timeout 30 \
    -K "$BUILD_DIR/hf-curl.cfg" -o "$dest_path" "$url"
  rm -f "$BUILD_DIR/hf-curl.cfg"
}

SPEEDDREAMS_ASSETS="${OSWORLD_BASE41_CACHE_DIR:?Set OSWORLD_BASE41_CACHE_DIR to the provisioner cache}/speeddreams-official-race-v1"
echo "=== [1/8] Installing the pinned Speed Dreams official race modules ==="
"$SYSTEM_PYTHON" -I -B "$BASE41_HELPERS" install-speeddreams-modules \
  --assets "$SPEEDDREAMS_ASSETS" \
  --library-root /usr/lib/x86_64-linux-gnu/games/speed-dreams-2 \
  --target "$SPEEDDREAMS_RECEIPT"

echo "=== [2/8] Purging legacy distro gnome-calls while preserving shared libraries ==="
GNOME_CALLS_CLEANUP_JSON="$BUILD_DIR/gnome-calls-cleanup.json"
GNOME_CALLS_STATUS="$(dpkg-query -W -f='${Status}\n' gnome-calls 2>/dev/null || true)"
PRESERVED_CALLS_DEPS=()
GNOME_CALLS_REMOVED_VERSION=""

if [ "$GNOME_CALLS_STATUS" = "install ok installed" ] || [ "$GNOME_CALLS_STATUS" = "hold ok installed" ]; then
  GNOME_CALLS_REMOVED_VERSION="$(dpkg-query -W -f='${Version}\n' gnome-calls)"
  pkill -9 -x gnome-calls 2>/dev/null || true

  RAW_CALLS_DEPS="$(dpkg-query -W -f='${Pre-Depends},${Depends}\n' gnome-calls)"
  mapfile -t CALLS_DEPS < <("$SYSTEM_PYTHON" -I -B "$BASE41_HELPERS" parse-depends --raw "$RAW_CALLS_DEPS")
  apt-mark showauto > "$BUILD_DIR/auto-pkgs.txt"

  for pkg in "${CALLS_DEPS[@]}"; do
    pkg_status="$(dpkg-query -W -f='${Status}\n' "$pkg" 2>/dev/null || true)"
    if [ "$pkg_status" = "install ok installed" ] || [ "$pkg_status" = "hold ok installed" ]; then
      PRESERVED_CALLS_DEPS+=("$pkg")
      if grep -Fxq "$pkg" "$BUILD_DIR/auto-pkgs.txt"; then
        apt-mark manual "$pkg"
      fi
    fi
  done

  apt-mark showhold > "$BUILD_DIR/pre-holds.txt"
  if grep -Fxq "gnome-calls" "$BUILD_DIR/pre-holds.txt"; then
    apt-mark unhold gnome-calls
  fi
  apt-mark showhold > "$BUILD_DIR/post-unhold-holds.txt"

  DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=600 \
    remove --purge --simulate gnome-calls > "$BUILD_DIR/gnome-calls-purge-sim.txt"
  "$SYSTEM_PYTHON" -I -B "$BASE41_HELPERS" check-purge-simulate \
    --target gnome-calls \
    --simulate-file "$BUILD_DIR/gnome-calls-purge-sim.txt" \
    --holds-file "$BUILD_DIR/post-unhold-holds.txt"

  DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=600 \
    remove --purge -y gnome-calls

  apt-mark showhold > "$BUILD_DIR/post-purge-holds.txt"
  "$SYSTEM_PYTHON" -I -B "$BASE41_HELPERS" check-preserved-holds \
    --pre-holds-file "$BUILD_DIR/pre-holds.txt" \
    --post-holds-file "$BUILD_DIR/post-purge-holds.txt" \
    --unheld gnome-calls

  for pkg in "${PRESERVED_CALLS_DEPS[@]}"; do
    pkg_status="$(dpkg-query -W -f='${Status}\n' "$pkg" 2>/dev/null || true)"
    if [ "$pkg_status" != "install ok installed" ] && [ "$pkg_status" != "hold ok installed" ]; then
      echo "Preserved gnome-calls dependency was unexpectedly removed: ${pkg} (${pkg_status})" >&2
      exit 1
    fi
  done
  ldconfig
fi

for forbidden_calls_path in \
  /usr/bin/gnome-calls \
  /etc/xdg/autostart/org.gnome.Calls-daemon.desktop \
  /usr/share/dbus-1/services/org.gnome.Calls.service \
  /usr/share/applications/org.gnome.Calls.desktop; do
  test ! -e "$forbidden_calls_path" || { echo "Legacy gnome-calls artifact still exists: $forbidden_calls_path" >&2; exit 1; }
done
POST_CALLS_STATUS="$(dpkg-query -W -f='${Status}\n' gnome-calls 2>/dev/null || true)"
if [ "$POST_CALLS_STATUS" = "install ok installed" ] || [ "$POST_CALLS_STATUS" = "hold ok installed" ]; then
  echo "Legacy gnome-calls package is still installed: ${POST_CALLS_STATUS}" >&2
  exit 1
fi

"$SYSTEM_PYTHON" -I -B "$BASE41_HELPERS" write-gnome-calls-cleanup-summary \
  --removed-version "$GNOME_CALLS_REMOVED_VERSION" \
  --target "$GNOME_CALLS_CLEANUP_JSON" \
  -- "${PRESERVED_CALLS_DEPS[@]+"${PRESERVED_CALLS_DEPS[@]}"}"

echo "=== [3/8] Preinstalling GNOME Calls 42.0 into ${RENTAL_PHONE_ROOT} (inert, no autostart) ==="
RENTAL_PHONE_STAGE="$BUILD_DIR/rental-phone"
mkdir -p -m 0700 "$RENTAL_PHONE_STAGE"
RENTAL_PHONE_ARCHIVE_NAME="gnome-calls-42.0-runtime.tar.gz"
RENTAL_PHONE_ARCHIVE_PATH="${RENTAL_PHONE_STAGE}/${RENTAL_PHONE_ARCHIVE_NAME}"

RP_REPO="$("$SYSTEM_PYTHON" -I -B -c 'import json,sys; print(json.load(open(sys.argv[1]))["gnome_calls"]["repo_id"])' "$RENTAL_MANIFEST")"
RP_REV="$("$SYSTEM_PYTHON" -I -B -c 'import json,sys; print(json.load(open(sys.argv[1]))["gnome_calls"]["revision"])' "$RENTAL_MANIFEST")"
RP_REL="$("$SYSTEM_PYTHON" -I -B -c 'import json,sys; print(json.load(open(sys.argv[1]))["gnome_calls"]["files"][sys.argv[2]]["path"])' "$RENTAL_MANIFEST" "$RENTAL_PHONE_ARCHIVE_NAME")"

fetch_hf_dataset_file "$RP_REPO" "$RP_REV" "$RP_REL" "$RENTAL_PHONE_ARCHIVE_NAME" "$RENTAL_PHONE_ARCHIVE_PATH"
"$SYSTEM_PYTHON" -I -B "$BASE41_HELPERS" verify-file-entry \
  --manifest "$RENTAL_MANIFEST" --section gnome_calls --name "$RENTAL_PHONE_ARCHIVE_NAME" --path "$RENTAL_PHONE_ARCHIVE_PATH"

install -d -m 0755 /opt/osworld
"$SYSTEM_PYTHON" -I -B "$BASE41_HELPERS" safe-extract-tar \
  --archive "$RENTAL_PHONE_ARCHIVE_PATH" --dest /opt --required-prefix rental-phone
rm -rf "$RENTAL_PHONE_STAGE"

test -x "${RENTAL_PHONE_ROOT}/bin/gnome-calls" || { echo "Extracted rental-phone missing bin/gnome-calls" >&2; exit 1; }
test -x "${RENTAL_PHONE_ROOT}/bin/rental-phone" || { echo "Extracted rental-phone missing bin/rental-phone" >&2; exit 1; }
chown -R root:root "$RENTAL_PHONE_ROOT"
chmod -R a+rX,go-w "$RENTAL_PHONE_ROOT"

"$SYSTEM_PYTHON" -I -B "$BASE41_HELPERS" write-rental-phone-receipt \
  --manifest "$RENTAL_MANIFEST" --target "$RENTAL_PHONE_RECEIPT"
chown root:root "$RENTAL_PHONE_RECEIPT"
chmod 0644 "$RENTAL_PHONE_RECEIPT"

"$SYSTEM_PYTHON" -I -B "$BASE41_HELPERS" validate-rental-phone \
  --manifest "$RENTAL_MANIFEST" --root "$RENTAL_PHONE_ROOT" --receipt "$RENTAL_PHONE_RECEIPT" --expected-uid 0 --check-ldd

RP_VER_OUT="$(runuser -u "$DESKTOP_USER" -- env LD_LIBRARY_PATH="${RENTAL_PHONE_ROOT}/lib" "${RENTAL_PHONE_ROOT}/bin/gnome-calls" --version 2>&1)"
case "$RP_VER_OUT" in
  *"42.0"*) ;;
  *)
    echo "Unexpected preinstalled gnome-calls --version output: ${RP_VER_OUT}" >&2
    exit 1
    ;;
esac

echo "=== [4/8] Preloading osworld-rental/* offline Docker images ==="
systemctl start docker.service
RENTAL_DOCKER_STAGE="$BUILD_DIR/rental-docker"
mkdir -p -m 0700 "$RENTAL_DOCKER_STAGE"

mapfile -t RENTAL_BUNDLES < <("$SYSTEM_PYTHON" -I -B -c 'import json,sys; print("\n".join(json.load(open(sys.argv[1]))["offline_images"]["bundles"].keys()))' "$RENTAL_MANIFEST")
for bundle_name in "${RENTAL_BUNDLES[@]}"; do
  b_repo="$("$SYSTEM_PYTHON" -I -B -c 'import json,sys; print(json.load(open(sys.argv[1]))["offline_images"]["bundles"][sys.argv[2]]["repo_id"])' "$RENTAL_MANIFEST" "$bundle_name")"
  b_rev="$("$SYSTEM_PYTHON" -I -B -c 'import json,sys; print(json.load(open(sys.argv[1]))["offline_images"]["bundles"][sys.argv[2]]["revision"])' "$RENTAL_MANIFEST" "$bundle_name")"
  b_rel="$("$SYSTEM_PYTHON" -I -B -c 'import json,sys; print(json.load(open(sys.argv[1]))["offline_images"]["bundles"][sys.argv[2]]["path"])' "$RENTAL_MANIFEST" "$bundle_name")"
  b_cache="images-${bundle_name}.tar.gz"
  b_path="${RENTAL_DOCKER_STAGE}/${b_cache}"
  echo "--- Loading rental Docker bundle: ${bundle_name} ---"
  fetch_hf_dataset_file "$b_repo" "$b_rev" "$b_rel" "$b_cache" "$b_path"
  "$SYSTEM_PYTHON" -I -B "$BASE41_HELPERS" verify-file-entry \
    --manifest "$RENTAL_MANIFEST" --section offline_images --name "$bundle_name" --path "$b_path"
  docker load -i "$b_path"
  rm -f "$b_path"
done
rm -rf "$RENTAL_DOCKER_STAGE"

"$SYSTEM_PYTHON" -I -B "$BASE41_HELPERS" validate-rental-docker-images \
  --manifest "$RENTAL_MANIFEST" --target "$RENTAL_DOCKER_RECEIPT"
chown root:root "$RENTAL_DOCKER_RECEIPT"
chmod 0644 "$RENTAL_DOCKER_RECEIPT"

echo "=== [5/8] Preinstalling isolated JaamSim ${JAAMSIM_VERSION} + OpenJDK 21 JRE into ${JAAMSIM_ROOT} ==="
JAAMSIM_STAGE="$BUILD_DIR/jaamsim"
mkdir -p -m 0700 "$JAAMSIM_STAGE"
JAAMSIM_ARCHIVE_NAME="runtime.tar.gz"
JAAMSIM_ARCHIVE_PATH="${JAAMSIM_STAGE}/${JAAMSIM_ARCHIVE_NAME}"

JS_REPO="$("$SYSTEM_PYTHON" -I -B -c 'import json,sys; print(json.load(open(sys.argv[1]))["repo_id"])' "$JAAMSIM_MANIFEST")"
JS_REV="$("$SYSTEM_PYTHON" -I -B -c 'import json,sys; print(json.load(open(sys.argv[1]))["revision"])' "$JAAMSIM_MANIFEST")"
JS_REL="$("$SYSTEM_PYTHON" -I -B -c 'import json,sys; print(json.load(open(sys.argv[1]))["files"][sys.argv[2]]["path"])' "$JAAMSIM_MANIFEST" "$JAAMSIM_ARCHIVE_NAME")"

fetch_hf_dataset_file "$JS_REPO" "$JS_REV" "$JS_REL" "task3085-${JAAMSIM_ARCHIVE_NAME}" "$JAAMSIM_ARCHIVE_PATH"
"$SYSTEM_PYTHON" -I -B "$BASE41_HELPERS" verify-archive \
  --manifest "$JAAMSIM_MANIFEST" --name "$JAAMSIM_ARCHIVE_NAME" --path "$JAAMSIM_ARCHIVE_PATH"

JAAMSIM_UNPACK="$JAAMSIM_STAGE/unpacked"
"$SYSTEM_PYTHON" -I -B "$BASE41_HELPERS" safe-extract-tar \
  --archive "$JAAMSIM_ARCHIVE_PATH" --dest "$JAAMSIM_UNPACK"

test -f "${JAAMSIM_UNPACK}/OpenJDK21U-jre.tar.gz" || { echo "JaamSim runtime archive missing OpenJDK21U-jre.tar.gz" >&2; exit 1; }
test -f "${JAAMSIM_UNPACK}/JaamSim2026-08.jar" || { echo "JaamSim runtime archive missing JaamSim2026-08.jar" >&2; exit 1; }

install -d -o root -g root -m 0755 "$JAAMSIM_ROOT"
tar --no-same-owner -xzf "${JAAMSIM_UNPACK}/OpenJDK21U-jre.tar.gz" -C "$JAAMSIM_ROOT"
shopt -s nullglob
JDK_DIRS=("${JAAMSIM_ROOT}"/jdk-*)
shopt -u nullglob
test "${#JDK_DIRS[@]}" -eq 1 || { echo "Expected 1 extracted jdk-* directory in ${JAAMSIM_ROOT}, found ${#JDK_DIRS[@]}" >&2; exit 1; }
mv "${JDK_DIRS[0]}" "${JAAMSIM_ROOT}/jre"
cp "${JAAMSIM_UNPACK}/JaamSim2026-08.jar" "${JAAMSIM_ROOT}/JaamSim2026-08.jar"
rm -rf "$JAAMSIM_STAGE"

chown -R root:root "$JAAMSIM_ROOT"
chmod -R a+rX,a-w "$JAAMSIM_ROOT"

cat > "$JAAMSIM_LAUNCHER" <<'EOF'
#!/usr/bin/env bash
set -e
HEADLESS_FLAG=""
for arg in "$@"; do
  if [ "$arg" = "-h" ]; then
    HEADLESS_FLAG="-Djava.awt.headless=true"
  fi
done
exec /opt/osworld/jaamsim-2026-08/jre/bin/java $HEADLESS_FLAG -jar /opt/osworld/jaamsim-2026-08/JaamSim2026-08.jar "$@"
EOF
chown root:root "$JAAMSIM_LAUNCHER"
chmod 0755 "$JAAMSIM_LAUNCHER"

"$SYSTEM_PYTHON" -I -B "$BASE41_HELPERS" write-jaamsim-receipt \
  --manifest "$JAAMSIM_MANIFEST" --target "$JAAMSIM_RECEIPT"
chown root:root "$JAAMSIM_RECEIPT"
chmod 0644 "$JAAMSIM_RECEIPT"

"$SYSTEM_PYTHON" -I -B "$BASE41_HELPERS" validate-jaamsim \
  --manifest "$JAAMSIM_MANIFEST" --root "$JAAMSIM_ROOT" --receipt "$JAAMSIM_RECEIPT" --launcher "$JAAMSIM_LAUNCHER" --expected-uid 0

# Verify isolated JRE is OpenJDK 21 while system /usr/bin/java remains held OpenJDK 17.
PRIV_JAVA_VER="$(runuser -u "$DESKTOP_USER" -- "${JAAMSIM_ROOT}/jre/bin/java" -version 2>&1)"
case "$PRIV_JAVA_VER" in
  *'21.'*) ;;
  *)
    echo "Unexpected isolated JaamSim JRE version: ${PRIV_JAVA_VER}" >&2
    exit 1
    ;;
esac
SYS_JAVA_VER="$(runuser -u "$DESKTOP_USER" -- /usr/bin/java -version 2>&1)"
case "$SYS_JAVA_VER" in
  *'17.'*) ;;
  *)
    echo "System /usr/bin/java drifted from held OpenJDK 17: ${SYS_JAVA_VER}" >&2
    exit 1
    ;;
esac

JS_SMOKE_DIR="$(mktemp -d /tmp/osworld-base41-jaamsim-smoke.XXXXXX)"
chown "${DESKTOP_USER}:${DESKTOP_USER}" "$JS_SMOKE_DIR"
printf 'RecordEdits\nSimulation RunDuration { 1 s }\nSimulation PrintReport { FALSE }\nSimulation ExitAtStop { TRUE }\n' > "${JS_SMOKE_DIR}/smoke.cfg"
chown "${DESKTOP_USER}:${DESKTOP_USER}" "${JS_SMOKE_DIR}/smoke.cfg"
runuser -u "$DESKTOP_USER" -- env LC_ALL=C LANG=C "$JAAMSIM_LAUNCHER" "${JS_SMOKE_DIR}/smoke.cfg" -h -m
rm -rf "$JS_SMOKE_DIR"
JS_SMOKE_DIR=""

echo "=== [6/8] Fetching, verifying, and extracting Godot ${GODOT_VERSION} into ${GODOT_ROOT} ==="
GODOT_STAGE="$BUILD_DIR/godot-archive"
mkdir -p -m 0700 "$GODOT_STAGE"

GODOT_ARCHIVE_NAME="godot-runtime.tar.zst"
GODOT_ARCHIVE_PATH="${GODOT_STAGE}/${GODOT_ARCHIVE_NAME}"

REPO_ID="$("$SYSTEM_PYTHON" -I -B -c 'import json,sys; print(json.load(open(sys.argv[1]))["repo_id"])' "$GODOT_MANIFEST")"
REVISION="$("$SYSTEM_PYTHON" -I -B -c 'import json,sys; print(json.load(open(sys.argv[1]))["revision"])' "$GODOT_MANIFEST")"
REL_PATH="$("$SYSTEM_PYTHON" -I -B -c 'import json,sys; print(json.load(open(sys.argv[1]))["files"][sys.argv[2]]["path"])' "$GODOT_MANIFEST" "$GODOT_ARCHIVE_NAME")"
fetch_hf_dataset_file "$REPO_ID" "$REVISION" "$REL_PATH" "$GODOT_ARCHIVE_NAME" "$GODOT_ARCHIVE_PATH"

"$SYSTEM_PYTHON" -I -B "$BASE41_HELPERS" verify-archive \
  --manifest "$GODOT_MANIFEST" --name "$GODOT_ARCHIVE_NAME" --path "$GODOT_ARCHIVE_PATH"

install -d -m 0755 /opt/osworld
install -d -m 0755 /opt/godot
install -d -m 0755 "$GODOT_ROOT"

tar --no-same-owner --zstd -xf "$GODOT_ARCHIVE_PATH" -C "$GODOT_ROOT"
rm -rf "$GODOT_STAGE"

test -f "${GODOT_ROOT}/bin/godot" || { echo "Extracted Godot archive missing bin/godot" >&2; exit 1; }
test -f "${GODOT_ROOT}/export_templates/${GODOT_TEMPLATE_DIR}/linux_release.x86_64" || { echo "Extracted Godot archive missing linux_release.x86_64" >&2; exit 1; }
test -f "${GODOT_ROOT}/export_templates/${GODOT_TEMPLATE_DIR}/linux_debug.x86_64" || { echo "Extracted Godot archive missing linux_debug.x86_64" >&2; exit 1; }
test -d "${GODOT_ROOT}/docs" || { echo "Extracted Godot archive missing docs/" >&2; exit 1; }

chown -R root:root "$GODOT_ROOT"
chmod -R a+rX,go-w "$GODOT_ROOT"
chmod a+rx "${GODOT_ROOT}/bin/godot"

ln -sfn "${GODOT_ROOT}/bin/godot" /usr/local/bin/godot
ln -sfn "${GODOT_ROOT}/bin/godot" /usr/local/bin/godot4

USER_TEMPLATES_PARENT="/home/${DESKTOP_USER}/.local/share/godot/export_templates"
runuser -u "$DESKTOP_USER" -- mkdir -p "$USER_TEMPLATES_PARENT"
runuser -u "$DESKTOP_USER" -- rm -rf "${USER_TEMPLATES_PARENT}/${GODOT_TEMPLATE_DIR}"
runuser -u "$DESKTOP_USER" -- ln -sfn \
  "${GODOT_ROOT}/export_templates/${GODOT_TEMPLATE_DIR}" \
  "${USER_TEMPLATES_PARENT}/${GODOT_TEMPLATE_DIR}"

echo "=== [7/8] Writing Godot and Base 41 runtime receipts ==="
"$SYSTEM_PYTHON" -I -B "$BASE41_HELPERS" write-godot-receipt \
  --manifest "$GODOT_MANIFEST" --target "$GODOT_RECEIPT"
chown root:root "$GODOT_RECEIPT"
chmod 0644 "$GODOT_RECEIPT"

"$SYSTEM_PYTHON" -I -B "$BASE41_HELPERS" write-base41-receipt \
  --base40-receipt "$BASE40_RECEIPT" \
  --godot-receipt "$GODOT_RECEIPT" \
  --gnome-calls-cleanup "$GNOME_CALLS_CLEANUP_JSON" \
  --jaamsim-receipt "$JAAMSIM_RECEIPT" \
  --rental-phone-receipt "$RENTAL_PHONE_RECEIPT" \
  --rental-docker-receipt "$RENTAL_DOCKER_RECEIPT" \
  --speeddreams-receipt "$SPEEDDREAMS_RECEIPT" \
  --target "$BASE41_RECEIPT"
chown root:root "$BASE41_RECEIPT"
chmod 0644 "$BASE41_RECEIPT"

echo "=== [8/8] Verifying Godot offline import/export smoke, preserved distro Python, and Base 39/40 matrix ==="
"$SYSTEM_PYTHON" -I -B "$BASE41_HELPERS" validate-godot \
  --manifest "$GODOT_MANIFEST" --root "$GODOT_ROOT" --receipt "$GODOT_RECEIPT" --expected-uid 0

for bin_name in godot godot4; do
  GODOT_VER_OUT="$(runuser -u "$DESKTOP_USER" -- "/usr/local/bin/${bin_name}" --version 2>&1)"
  case "$GODOT_VER_OUT" in
    *"${GODOT_TEMPLATE_DIR}"*) ;;
    *)
      echo "Unexpected ${bin_name} --version output: ${GODOT_VER_OUT}" >&2
      exit 1
      ;;
  esac
done

SMOKE_DIR="$(mktemp -d /tmp/osworld-base41-godot-smoke.XXXXXX)"
chown "${DESKTOP_USER}:${DESKTOP_USER}" "$SMOKE_DIR"
runuser -u "$DESKTOP_USER" -- mkdir -p "${SMOKE_DIR}/Proj/SmokeBuild"

cat > "${SMOKE_DIR}/Proj/project.godot" <<'EOF'
config_version=5

[application]
config/name="OSWorldGodotBase41Smoke"
run/main_scene="res://main.tscn"
config/features=PackedStringArray("4.7", "Forward Plus")

[display]
window/size/viewport_width=1920
window/size/viewport_height=1080
EOF

cat > "${SMOKE_DIR}/Proj/main.gd" <<'EOF'
extends Node3D

func _ready() -> void:
	print("OSWORLD_GODOT_SMOKE_READY")
EOF

cat > "${SMOKE_DIR}/Proj/main.tscn" <<'EOF'
[gd_scene load_steps=2 format=3]

[ext_resource type="Script" path="res://main.gd" id="1"]

[node name="Main" type="Node3D"]
script = ExtResource("1")
EOF

cat > "${SMOKE_DIR}/Proj/export_presets.cfg" <<'EOF'
[preset.0]

name="Linux/X11"
platform="Linux"
runnable=true
advanced_options=false
dedicated_server=false
custom_features=""
export_filter="all_resources"
include_filter=""
exclude_filter=""
export_path="SmokeBuild/Smoke.x86_64"
patches=PackedStringArray()
encryption_include_filters=""
encryption_exclude_filters=""
seed=0
encrypt_pck=false
encrypt_directory=false
script_export_mode=2

[preset.0.options]

binary_format/architecture="x86_64"
binary_format/embed_pck=false
EOF

chown -R "${DESKTOP_USER}:${DESKTOP_USER}" "${SMOKE_DIR}/Proj"

runuser -u "$DESKTOP_USER" -- env LC_ALL=C LANG=C \
  /usr/local/bin/godot --headless --path "${SMOKE_DIR}/Proj" --import \
  --log-file "${SMOKE_DIR}/import.log"
runuser -u "$DESKTOP_USER" -- env LC_ALL=C LANG=C \
  /usr/local/bin/godot --headless --path "${SMOKE_DIR}/Proj" \
  --export-release "Linux/X11" "${SMOKE_DIR}/Proj/SmokeBuild/Smoke.x86_64" \
  --log-file "${SMOKE_DIR}/export.log"

test -x "${SMOKE_DIR}/Proj/SmokeBuild/Smoke.x86_64" || { echo "Godot smoke export missing Smoke.x86_64" >&2; exit 1; }
test -s "${SMOKE_DIR}/Proj/SmokeBuild/Smoke.pck" || { echo "Godot smoke export missing Smoke.pck" >&2; exit 1; }

SMOKE_RUN_OUT="$(runuser -u "$DESKTOP_USER" -- env LC_ALL=C LANG=C \
  "${SMOKE_DIR}/Proj/SmokeBuild/Smoke.x86_64" --headless --quit-after 3 \
  --log-file "${SMOKE_DIR}/run.log" 2>&1)"
SMOKE_COMBINED="${SMOKE_RUN_OUT}"$'\n'"$(cat "${SMOKE_DIR}/run.log" 2>/dev/null || true)"
case "$SMOKE_COMBINED" in
  *"OSWORLD_GODOT_SMOKE_READY"*) ;;
  *)
    echo "Godot smoke run did not emit OSWORLD_GODOT_SMOKE_READY" >&2
    exit 1
    ;;
esac

rm -rf "$SMOKE_DIR"
SMOKE_DIR=""

runuser -u "$DESKTOP_USER" -- "$SYSTEM_PYTHON" -I -B "$BASE41_HELPERS" verify-distro-python
runuser -u "$DESKTOP_USER" -- "$SYSTEM_PYTHON" -B "$BASE41_HELPERS" verify-distro-python

VERIFY_ARGS=(--user "$DESKTOP_USER" --min-free-gib 65.0)
if command -v nvidia-smi >/dev/null 2>&1 && nvidia-smi >/dev/null 2>&1; then
  VERIFY_ARGS+=(--require-gpu)
fi
"$SYSTEM_PYTHON" -I -B "${TOOLS_DIR}/verify_desktop_offline_matrix.py" "${VERIFY_ARGS[@]}"

df -h /
echo "Base 41 provision complete; run 'sudo bash scripts/tools/provision_base41_runtime.sh finalize' before AMI capture"
