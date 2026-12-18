#!/usr/bin/env bash
# Route the desktop FileChooser portal to the GTK3 backend (base 23).
#
# Run as root on a base-image builder started from base 22, never on a task VM:
#   provision_portal_filechooser.sh
#
# Chrome, Flatpak and Snap apps open file dialogs through xdg-desktop-portal.
# Under GNOME 42 its FileChooser comes from xdg-desktop-portal-gnome, a GTK4
# program. GTK4 on X11 reads only XInput2 events, so the core events the
# official CUA sends to a window (XSendEvent) never reach those dialogs, and
# its AT-SPI states (no "enabled") make them read as disabled. The GTK3
# backend, xdg-desktop-portal-gtk, is already installed and accepts that input.
# A dpkg diversion keeps the edited gnome.portal across package upgrades.
# The receipt is /opt/osworld/portal-filechooser.json.
set -euo pipefail

PORTAL=/usr/share/xdg-desktop-portal/portals/gnome.portal
GTK=/usr/share/xdg-desktop-portal/portals/gtk.portal
RECEIPT=/opt/osworld/portal-filechooser.json
FILECHOOSER=org.freedesktop.impl.portal.FileChooser

[ "$(id -u)" -eq 0 ] || { echo "run as root" >&2; exit 1; }
test ! -e "$RECEIPT"
test -x /usr/libexec/xdg-desktop-portal-gtk
grep -q "$FILECHOOSER" "$GTK"
grep -q "^UseIn=gnome$" "$GTK"
grep -q "$FILECHOOSER" "$PORTAL"

dpkg-divert --local --rename --divert "$PORTAL.distrib" --add "$PORTAL"
sed "s/$FILECHOOSER;//" "$PORTAL.distrib" > "$PORTAL"
chmod 0644 "$PORTAL"
! grep -q "$FILECHOOSER" "$PORTAL"
cmp <(grep -v '^Interfaces=' "$PORTAL") <(grep -v '^Interfaces=' "$PORTAL.distrib")
apt-mark hold xdg-desktop-portal xdg-desktop-portal-gtk xdg-desktop-portal-gnome

python3 - "$RECEIPT" <<EOF
import hashlib, json, subprocess, sys
version = lambda p: subprocess.check_output(["dpkg-query", "-W", "-f", "\${Version}", p], text=True)
sha = lambda p: hashlib.sha256(open(p, "rb").read()).hexdigest()
receipt = {
    "schema_version": 1,
    "filechooser_backend": "xdg-desktop-portal-gtk",
    "gnome_portal": "$PORTAL",
    "gnome_portal_sha256": sha("$PORTAL"),
    "diverted_original": "$PORTAL.distrib",
    "diverted_original_sha256": sha("$PORTAL.distrib"),
    "packages": {p: version(p) for p in ("xdg-desktop-portal", "xdg-desktop-portal-gtk", "xdg-desktop-portal-gnome")},
}
open(sys.argv[1], "w").write(json.dumps(receipt, indent=2) + "\n")
print(json.dumps(receipt, indent=2))
EOF
chmod 0644 "$RECEIPT"
echo "FileChooser portal now uses the GTK3 backend; receipt sha256: $(sha256sum "$RECEIPT" | cut -d' ' -f1)"
