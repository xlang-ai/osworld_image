#!/usr/bin/env bash
# Add background computer-use input and the Claude Code creator tools (base 25).
#
# Run as root on a base-image builder started from base 24, never on a task VM:
#   provision_computer_use_runtime.sh
# then reboot, so the desktop session picks up the new group.
#
# The official Cua Driver delivers background input on X11 through XInput2
# virtual master devices it creates with /dev/uinput: real key and pointer
# events, without moving the user's pointer or taking focus. Base 24 leaves
# /dev/uinput root-only (0600), so the driver could only reach windows through
# AT-SPI and refused pixel clicks and hotkeys. Codex's cua_repl only offers
# background window input, so a fair comparison needs background here too.
# Installs, root-owned and read-only for the desktop user:
# - the uinput module at boot and a udev rule giving group input rw on
#   /dev/uinput; the desktop user joins input;
# - Cua Driver 0.36.0 (trycua release tarball, SHA-256 pinned) at
#   /opt/osworld/cua-driver-0.36.0, with /usr/local/bin/cua-driver;
# - Claude Code 2.1.292 (npm, exact version; npm checks each tarball against
#   its registry sha512) at /opt/osworld/claude-code-2.1.292, with
#   /usr/local/bin/claude.
# Neither tool gets a login, settings or state here: runs pass their own
# config directories, credentials and driver policy. Progress goes to
# /var/log/osworld-computer-use-provision.log; the receipt is
# /opt/osworld/computer-use-runtime.json.
#
# Before imaging: apt-get clean, stop docker and docker.socket, delete
# /var/lib/docker/engine-id and run provision_osworld_boot.sh finalize.
set -euo pipefail

RECEIPT=/opt/osworld/computer-use-runtime.json
DESKTOP_USER=user
RULE=/etc/udev/rules.d/60-osworld-uinput.rules
MODULES=/etc/modules-load.d/osworld-uinput.conf
CUA_VERSION=0.36.0
CUA_URL=https://github.com/trycua/cua/releases/download/cua-driver-rs-v$CUA_VERSION/cua-driver-rs-$CUA_VERSION-linux-x86_64-binary.tar.gz
CUA_SHA256=05dae2160c86bdf4855c279d30898213d7a150edb1992b7470afdd69f0df4064
CUA_ROOT=/opt/osworld/cua-driver-$CUA_VERSION
CLAUDE_VERSION=2.1.292
CLAUDE_INTEGRITY=sha512-ptT9UcOsyR2VLNgfHgF87To8B7tCrZktIpYC4dEGt+9MG42NAWsljEGBZ3spdHcJ2akednszESVNti7hWxZrJg==
CLAUDE_NATIVE_INTEGRITY=sha512-DNQrJZomQAX23jkJXnfYtIyJdSf5CBnexXwO2hABCs7oiZpa3IbPWIo7K6SPk5tzRIERzbwpfK3tmija1C7+kQ==
CLAUDE_ROOT=/opt/osworld/claude-code-$CLAUDE_VERSION
BUILD=/tmp/computer-use-build

[ "$(id -u)" -eq 0 ] || { echo "run as root" >&2; exit 1; }
exec > >(tee -a /var/log/osworld-computer-use-provision.log) 2>&1
test ! -e "$RECEIPT" || { echo "$RECEIPT already exists" >&2; exit 1; }
test ! -e "$CUA_ROOT" && test ! -e "$CLAUDE_ROOT" && test ! -e "$RULE"
id "$DESKTOP_USER" >/dev/null

# uinput for the desktop user's input group.
echo uinput > "$MODULES"
cat > "$RULE" <<'EOF'
# base 25: background computer-use input (scripts/tools/provision_computer_use_runtime.sh).
KERNEL=="uinput", SUBSYSTEM=="misc", GROUP="input", MODE="0660", OPTIONS+="static_node=uinput"
EOF
chmod 0644 "$MODULES" "$RULE"
usermod -aG input "$DESKTOP_USER"
modprobe uinput
udevadm control --reload
udevadm trigger --action=add --name-match=uinput || true
chgrp input /dev/uinput && chmod 0660 /dev/uinput

rm -rf "$BUILD" && install -d -m 0700 "$BUILD"

# Cua Driver.
curl -fsSL --retry 5 -o "$BUILD/cua.tar.gz" "$CUA_URL"
echo "$CUA_SHA256  $BUILD/cua.tar.gz" | sha256sum -c -
install -d -m 0755 "$CUA_ROOT"
tar -xzf "$BUILD/cua.tar.gz" -C "$CUA_ROOT" --no-same-owner
chown -R root:root "$CUA_ROOT" && chmod -R go-w "$CUA_ROOT"
test -x "$CUA_ROOT/cua-driver"
if ldd "$CUA_ROOT/cua-driver" | grep -q "not found"; then echo "missing libraries" >&2; exit 1; fi
ln -sfn "$CUA_ROOT/cua-driver" /usr/local/bin/cua-driver

# Claude Code: the exact version; check the pinned tarball integrities first.
for spec in "@anthropic-ai/claude-code@$CLAUDE_VERSION $CLAUDE_INTEGRITY" \
            "@anthropic-ai/claude-code-linux-x64@$CLAUDE_VERSION $CLAUDE_NATIVE_INTEGRITY"; do
  set -- $spec
  test "$(npm view "$1" dist.integrity)" = "$2"
done
DISABLE_UPDATES=1 DISABLE_AUTOUPDATER=1 CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1 \
  npm install -g --prefix "$CLAUDE_ROOT" --no-audit --no-fund --cache "$BUILD/npm-cache" \
  "@anthropic-ai/claude-code@$CLAUDE_VERSION"
chown -R root:root "$CLAUDE_ROOT" && chmod -R go-w "$CLAUDE_ROOT"
CLAUDE_BIN=$(readlink -f "$CLAUDE_ROOT/bin/claude")
file -L "$CLAUDE_BIN" | grep -q "ELF 64-bit"
ln -sfn "$CLAUDE_ROOT/bin/claude" /usr/local/bin/claude
rm -rf "$BUILD"

# Version checks as the desktop user (no config, state or network needed).
runuser -u "$DESKTOP_USER" -- /usr/local/bin/cua-driver --version | grep -qx "cua-driver $CUA_VERSION"
runuser -u "$DESKTOP_USER" -- env HOME=/tmp DISABLE_UPDATES=1 /usr/local/bin/claude --version | grep -q "^$CLAUDE_VERSION "

python3 - "$RECEIPT" <<EOF
import hashlib, json, subprocess, sys
sha = lambda p: hashlib.sha256(open(p, "rb").read()).hexdigest()
receipt = {
    "schema_version": 1,
    "uinput": {
        "udev_rule": "$RULE",
        "udev_rule_sha256": sha("$RULE"),
        "modules_load": "$MODULES",
        "group": "input",
        "desktop_user_groups": subprocess.check_output(["id", "-nG", "$DESKTOP_USER"], text=True).split(),
    },
    "cua_driver": {
        "version": "$CUA_VERSION",
        "url": "$CUA_URL",
        "tarball_sha256": "$CUA_SHA256",
        "root": "$CUA_ROOT",
        "binary": "$CUA_ROOT/cua-driver",
        "binary_sha256": sha("$CUA_ROOT/cua-driver"),
    },
    "claude_code": {
        "version": "$CLAUDE_VERSION",
        "npm_integrity": "$CLAUDE_INTEGRITY",
        "native_npm_integrity": "$CLAUDE_NATIVE_INTEGRITY",
        "root": "$CLAUDE_ROOT",
        "binary": "$CLAUDE_BIN",
        "binary_sha256": sha("$CLAUDE_BIN"),
    },
}
open(sys.argv[1], "w").write(json.dumps(receipt, indent=2) + "\n")
print(json.dumps(receipt, indent=2))
EOF
chmod 0644 "$RECEIPT"
echo "computer-use runtime installed; reboot, then check /dev/uinput as $DESKTOP_USER. Receipt sha256: $(sha256sum "$RECEIPT" | cut -d' ' -f1)"
