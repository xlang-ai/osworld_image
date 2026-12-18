#!/usr/bin/env bash
# Provision pinned Luanti 5.18.1 (client + server), LuaJIT 2.1 (with string.buffer),
# and Mineclonia 0.124.1 into /opt/osworld/luanti on a shared Ubuntu 22.04 GPU base
# image builder (base 37 -> base 38).
#
# NOTE: Per DEVELOPER.md ("Task PR scope"), image provisioning and the resulting
# desktop_env/providers/aws/ubuntu_gpu_baseXX.json profile belong in a dedicated
# image PR, separate from the task PR.
#
# Run as root on a base-image builder, never on a task VM:
#   sudo bash scripts/tools/provision_luanti_runtime.sh            # install, verify, write receipt
#   sudo bash scripts/tools/provision_luanti_runtime.sh finalize   # clear caches, SSH host keys & machine-id
#
# Progress is written to /var/log/osworld-luanti-provision.log; the receipt is
# /opt/osworld/luanti-runtime.json (contains the exact luanti_runtime capability block
# to copy into the new image profile JSON).
set -euo pipefail

LUANTI_VERSION="5.18.1"
LUANTI_COMMIT="d4692a50d06084b2ad422a8c6b050693563225af"
LUANTI_REPO="https://github.com/luanti-org/luanti.git"

# Stock Ubuntu 22.04 libluajit-5.1-dev (2.1.0~beta3) predates March 2021 and lacks
# luaopen_string_buffer, which Luanti 5.18.1's src/CMakeLists.txt strictly requires.
# Build a pinned LuaJIT v2.1 commit statically into /opt/osworld/luanti/luajit.
LUAJIT_COMMIT="b82d612fe6d4d9901e63cb9fb9d7ddd201b03180"
LUAJIT_REPO="https://github.com/LuaJIT/LuaJIT.git"

MINECLONIA_VERSION="0.124.1"
MINECLONIA_COMMIT="7410cf18a231b4dd094bd90dc534951ef17b4275"
MINECLONIA_REPO="https://codeberg.org/mineclonia/mineclonia.git"

PREFIX="/opt/osworld/luanti"
LUAJIT_PREFIX="${PREFIX}/luajit"
GAME_DIR="${PREFIX}/share/luanti/games/mineclonia"
RECEIPT="/opt/osworld/luanti-runtime.json"
VGLRUN="/opt/VirtualGL/bin/vglrun"
DESKTOP_USER="user"
SERVER_USER="games"

[ "$(id -u)" -eq 0 ] || { echo "run as root" >&2; exit 1; }

if [ "${1:-}" = "finalize" ]; then
  rm -rf "/home/${DESKTOP_USER}/.minetest" "/home/${DESKTOP_USER}/.luanti" \
    "/home/${DESKTOP_USER}/.cache/luanti" "/var/lib/osworld-luanti" \
    "/home/${DESKTOP_USER}/.osworld-runs" "/home/${DESKTOP_USER}/.osworld-guest" \
    /var/lib/osworld-image/instance-id \
    /root/.bash_history "/home/${DESKTOP_USER}/.bash_history"
  # Remove builder SSH host keys so cold clones regenerate distinct host keys.
  rm -f /etc/ssh/ssh_host_*
  truncate -s 0 /etc/machine-id
  rm -f /var/lib/dbus/machine-id
  ln -s /etc/machine-id /var/lib/dbus/machine-id
  sync
  echo "finalized: Luanti caches, SSH host keys, and machine-id cleared; create the AMI now"
  exit 0
fi

exec > >(tee -a /var/log/osworld-luanti-provision.log) 2>&1
test ! -e "$RECEIPT" || { echo "$RECEIPT already exists" >&2; exit 1; }
test -x "$VGLRUN" || { echo "Expected VirtualGL launcher at $VGLRUN (base36+)" >&2; exit 1; }
id "$SERVER_USER" >/dev/null 2>&1 || { echo "Missing system user: $SERVER_USER" >&2; exit 1; }

echo "=== [1/6] Installing Ubuntu 22.04 build and runtime dependencies ==="
apt-get update -qq
DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
  g++ make cmake git ca-certificates pkg-config gettext wmctrl \
  libpng-dev libjpeg-dev libgl1-mesa-dev libsqlite3-dev \
  libogg-dev libvorbis-dev libopenal-dev libfreetype6-dev \
  zlib1g-dev libgmp-dev libjsoncpp-dev libzstd-dev \
  libsdl2-dev libzip-dev libssl-dev

BUILD_ROOT="$(mktemp -d /tmp/osworld-luanti-build.XXXXXX)"
trap 'rm -rf "$BUILD_ROOT"' EXIT

echo "=== [2/6] Building pinned LuaJIT v2.1 (${LUAJIT_COMMIT}) ==="
git clone --filter=blob:none --no-checkout "$LUAJIT_REPO" "$BUILD_ROOT/luajit"
git -C "$BUILD_ROOT/luajit" fetch --depth 1 origin "$LUAJIT_COMMIT"
git -C "$BUILD_ROOT/luajit" checkout --detach "$LUAJIT_COMMIT"
ACTUAL_LUAJIT_COMMIT="$(git -C "$BUILD_ROOT/luajit" rev-parse HEAD)"
if [ "$ACTUAL_LUAJIT_COMMIT" != "$LUAJIT_COMMIT" ]; then
  echo "LuaJIT commit mismatch: got $ACTUAL_LUAJIT_COMMIT expected $LUAJIT_COMMIT" >&2
  exit 1
fi
make -C "$BUILD_ROOT/luajit" -j"$(nproc)" BUILDMODE=static TARGET_CFLAGS="-fPIC" PREFIX="$LUAJIT_PREFIX"
make -C "$BUILD_ROOT/luajit" install BUILDMODE=static PREFIX="$LUAJIT_PREFIX"
test -f "${LUAJIT_PREFIX}/lib/libluajit-5.1.a"
test -f "${LUAJIT_PREFIX}/include/luajit-2.1/lualib.h"
grep -q "luaopen_string_buffer" "${LUAJIT_PREFIX}/include/luajit-2.1/lualib.h"

echo "=== [3/6] Fetching and verifying Luanti ${LUANTI_VERSION} (${LUANTI_COMMIT}) ==="
git clone --depth 1 --branch "$LUANTI_VERSION" "$LUANTI_REPO" "$BUILD_ROOT/luanti"
ACTUAL_LUANTI_COMMIT="$(git -C "$BUILD_ROOT/luanti" rev-parse HEAD)"
if [ "$ACTUAL_LUANTI_COMMIT" != "$LUANTI_COMMIT" ]; then
  echo "Luanti commit mismatch: got $ACTUAL_LUANTI_COMMIT expected $LUANTI_COMMIT" >&2
  exit 1
fi

echo "=== [4/6] Building Luanti client + server into ${PREFIX} ==="
cmake -S "$BUILD_ROOT/luanti" -B "$BUILD_ROOT/build" \
  -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_INSTALL_PREFIX="$PREFIX" \
  -DRUN_IN_PLACE=FALSE \
  -DBUILD_CLIENT=TRUE \
  -DBUILD_SERVER=TRUE \
  -DBUILD_UNITTESTS=FALSE \
  -DENABLE_LUAJIT=TRUE \
  -DREQUIRE_LUAJIT=TRUE \
  -DLUA_INCLUDE_DIR="${LUAJIT_PREFIX}/include/luajit-2.1" \
  -DLUA_LIBRARY="${LUAJIT_PREFIX}/lib/libluajit-5.1.a" \
  -DENABLE_CURL=FALSE \
  -DENABLE_POSTGRESQL=FALSE \
  -DENABLE_LEVELDB=FALSE \
  -DENABLE_REDIS=FALSE \
  -DENABLE_CURSES=FALSE \
  -DENABLE_OPENSSL=TRUE
cmake --build "$BUILD_ROOT/build" -j"$(nproc)"
cmake --install "$BUILD_ROOT/build"

echo "=== [5/6] Fetching and installing Mineclonia ${MINECLONIA_VERSION} (${MINECLONIA_COMMIT}) ==="
git clone --depth 1 --branch "$MINECLONIA_VERSION" "$MINECLONIA_REPO" "$BUILD_ROOT/mineclonia"
ACTUAL_MCL_COMMIT="$(git -C "$BUILD_ROOT/mineclonia" rev-parse HEAD)"
if [ "$ACTUAL_MCL_COMMIT" != "$MINECLONIA_COMMIT" ]; then
  echo "Mineclonia commit mismatch: got $ACTUAL_MCL_COMMIT expected $MINECLONIA_COMMIT" >&2
  exit 1
fi
rm -rf "$BUILD_ROOT/mineclonia/.git"
if find "$BUILD_ROOT/mineclonia" -type l | grep -q .; then
  echo "Unexpected symlink inside Mineclonia game tree" >&2
  exit 1
fi
rm -rf "$GAME_DIR"
mkdir -p "$(dirname "$GAME_DIR")"
cp -a "$BUILD_ROOT/mineclonia" "$GAME_DIR"
chown -R root:root "$PREFIX"
chmod -R a+rX,go-w "$PREFIX"

ln -sf "${PREFIX}/bin/luanti" /usr/local/bin/luanti
ln -sf "${PREFIX}/bin/luantiserver" /usr/local/bin/luantiserver
install -d -m 0711 -o root -g root /var/lib/osworld-luanti

echo "=== [6/6] Verifying binaries and writing receipt ${RECEIPT} ==="
CLIENT_VER_OUT="$("${PREFIX}/bin/luanti" --version 2>&1)"
SERVER_VER_OUT="$("${PREFIX}/bin/luantiserver" --version 2>&1)"
grep -Eq "(Luanti|Minetest) ${LUANTI_VERSION}([^0-9.]|\$)" <<< "$CLIENT_VER_OUT"
grep -Eq "(Luanti|Minetest) ${LUANTI_VERSION}([^0-9.]|\$)" <<< "$SERVER_VER_OUT"
grep -qi "LuaJIT" <<< "$SERVER_VER_OUT"

install -d -m 0755 /opt/osworld
python3 - "$PREFIX" "$GAME_DIR" "$RECEIPT" "$LUANTI_VERSION" "$LUANTI_COMMIT" "$LUAJIT_COMMIT" "$MINECLONIA_VERSION" "$MINECLONIA_COMMIT" "$VGLRUN" <<'PY'
import hashlib
import json
import sys
from pathlib import Path

prefix, game_dir, receipt, luanti_ver, luanti_commit, luajit_commit, mcl_ver, mcl_commit, vglrun = sys.argv[1:]
client_bin = Path(prefix) / "bin/luanti"
server_bin = Path(prefix) / "bin/luantiserver"
game_root = Path(game_dir)


def digest_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def digest_tree(root: Path) -> tuple[str, int]:
    h = hashlib.sha256()
    count = 0
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            raise ValueError(f"Symlink in pinned game data: {path}")
        if path.is_file():
            count += 1
            h.update(path.relative_to(root).as_posix().encode("utf-8") + b"\0")
            h.update(digest_file(path).encode("ascii") + b"\n")
    return h.hexdigest(), count


game_sha, game_files = digest_tree(game_root)
payload = {
    "luanti_version": luanti_ver,
    "mineclonia_version": mcl_ver,
    "luanti_runtime": {
        "luanti_version": luanti_ver,
        "luanti_commit": luanti_commit,
        "luajit_commit": luajit_commit,
        "mineclonia_version": mcl_ver,
        "mineclonia_commit": mcl_commit,
        "client_binary": str(client_bin),
        "server_binary": str(server_bin),
        "game_dir": str(game_root),
        "client_binary_sha256": digest_file(client_bin),
        "server_binary_sha256": digest_file(server_bin),
        "game_tree_sha256": game_sha,
        "game_file_count": game_files,
        "launch_prefix": [vglrun, "-d", "egl"],
    },
}
Path(receipt).write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
PY

chmod 0644 "$RECEIPT"
rm -rf /var/lib/apt/lists/*
apt-get clean
cat "$RECEIPT"
echo "provision complete; run finalize and verify distinct SSH host keys on two cold clones"
