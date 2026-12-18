#!/usr/bin/env bash
# Add pinned Krita and OpenToonz to the shared base image (base 13).
#
# Run as root on a base-image builder started from base 12, never on a task VM:
#   provision_animation_runtime.sh            install, self-check, write a receipt
#   provision_animation_runtime.sh finalize   clear machine identity before imaging
#
# Installs Krita from the Ubuntu 22.04 archive at a pinned, held version, and
# OpenToonz from Flathub at a pinned commit (masked against updates), with a
# /usr/local/bin/opentoonz launcher and home-directory access so projects on
# the Desktop open and render. No task asset or account is placed in the image.
# Progress goes to /var/log/osworld-animation-provision.log; the receipt is
# /opt/osworld/animation-runtime.json.
set -euo pipefail

KRITA_VERSION=1:5.0.2+dfsg-1build1
OPENTOONZ_APP=io.github.OpenToonz
OPENTOONZ_COMMIT=0920c8058c12df034cc2e670fe5b88e3392368f9b8e74f2b9230c6f1b884877c
RECEIPT=/opt/osworld/animation-runtime.json
DESKTOP_USER=user

[ "$(id -u)" -eq 0 ] || { echo "run as root" >&2; exit 1; }

if [ "${1:-}" = finalize ]; then
  # Fresh machine identity on every VM; no shell history or first-run state.
  rm -rf /home/$DESKTOP_USER/.config/krita* /home/$DESKTOP_USER/.local/share/krita* \
    /home/$DESKTOP_USER/.config/OpenToonz /home/$DESKTOP_USER/.var/app/$OPENTOONZ_APP \
    /root/.bash_history /home/$DESKTOP_USER/.bash_history
  truncate -s 0 /etc/machine-id
  rm -f /var/lib/dbus/machine-id
  ln -s /etc/machine-id /var/lib/dbus/machine-id
  sync
  echo "finalized: machine-id cleared; create the image now"
  exit 0
fi

exec > >(tee -a /var/log/osworld-animation-provision.log) 2>&1
test ! -e "$RECEIPT" || { echo "$RECEIPT already exists" >&2; exit 1; }

apt-get update -qq
DEBIAN_FRONTEND=noninteractive apt-get install -y "krita=$KRITA_VERSION"
apt-mark hold krita krita-data
rm -rf /var/lib/apt/lists/*
# Krita insists on xcb, so check it against the builder's own desktop.
runuser -u $DESKTOP_USER -- env HOME=/tmp DISPLAY=:0 \
  XAUTHORITY=/run/user/1000/gdm/Xauthority krita --version | grep -qx 'krita 5.0.2'

flatpak remote-modify --enable flathub
flatpak install -y --noninteractive --system flathub "$OPENTOONZ_APP//stable"
flatpak update -y --noninteractive --system --commit="$OPENTOONZ_COMMIT" "$OPENTOONZ_APP//stable"
installed=$(flatpak info --system --show-commit "$OPENTOONZ_APP")
[ "$installed" = "$OPENTOONZ_COMMIT" ] || { echo "OpenToonz commit $installed" >&2; exit 1; }
runtime=$(flatpak info --system --show-runtime "$OPENTOONZ_APP")
runtime_mask="${runtime%%/*}//${runtime##*/}"
runtime_commit=$(flatpak info --system --show-commit "$runtime")
# Keep the app and its runtime at these commits on every clone.
flatpak mask --system "$OPENTOONZ_APP"
flatpak mask --system "$runtime_mask"
flatpak override --system --filesystem=home "$OPENTOONZ_APP"
cat > /usr/local/bin/opentoonz <<EOF
#!/bin/sh
exec /usr/bin/flatpak run $OPENTOONZ_APP "\$@"
EOF
chmod 0755 /usr/local/bin/opentoonz
runuser -u $DESKTOP_USER -- env HOME=/home/$DESKTOP_USER flatpak info "$OPENTOONZ_APP" >/dev/null

install -d -m 0755 /opt/osworld
cat > "$RECEIPT" <<EOF
{
  "krita_package": "$(dpkg-query -W -f='${Version}' krita)",
  "krita": "$(command -v krita)",
  "opentoonz_app": "$OPENTOONZ_APP",
  "opentoonz_version": "$(flatpak info --system "$OPENTOONZ_APP" | awk '/Version:/{print $2}')",
  "opentoonz_commit": "$installed",
  "opentoonz_runtime": "$runtime",
  "opentoonz_runtime_commit": "$runtime_commit",
  "opentoonz_launcher": "/usr/local/bin/opentoonz",
  "opentoonz_filesystem": "home (system override)",
  "masked": ["$OPENTOONZ_APP", "$runtime_mask"],
  "root_filesystem_gib": $(df -BG --output=size / | tail -1 | tr -dc 0-9)
}
EOF
chmod 0644 "$RECEIPT"
df -h /
cat "$RECEIPT"
echo "provision complete"
