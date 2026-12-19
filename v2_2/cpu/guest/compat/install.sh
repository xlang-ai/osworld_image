#!/bin/bash
set -euo pipefail
cd /var/tmp/v22/guest/compat
export DEBIAN_FRONTEND=noninteractive
apt-get -o Dir::Etc::sourceparts=- install -y --no-install-recommends libnss3-tools xdotool python3-venv
P=/opt/osworld/codex-remote/venv
python3 -m venv "$P"
"$P/bin/python" -m pip install --no-cache-dir --only-binary=:all: --no-deps -r requirements.txt
"$P/bin/python" -c 'import fastapi, httpx, uvicorn, pydantic'
echo uinput >/etc/modules-load.d/osworld-uinput.conf
echo 'KERNEL=="uinput", SUBSYSTEM=="misc", GROUP="input", MODE="0660", OPTIONS+="static_node=uinput"' >/etc/udev/rules.d/60-osworld-uinput.rules
usermod -aG input user
curl -fsSL --retry 4 https://nodejs.org/dist/v22.16.0/node-v22.16.0-linux-x64.tar.xz -o node.tar.xz
echo 'f4cb75bb036f0d0eddf6b79d9596df1aaab9ddccd6a20bf489be5abe9467e84e  node.tar.xz' | sha256sum -c -
tar xf node.tar.xz --no-same-owner -C /opt
for b in node npm npx; do ln -sfn /opt/node-v22.16.0-linux-x64/bin/$b /usr/local/bin/$b; done
runuser -u user -- env HOME=/home/user PATH=/usr/local/bin:/usr/bin:/bin npm config set prefix /home/user/.local
bash /var/tmp/v22/guest/compat/install-slicer.sh
install -Dm755 osworld-wait-display /usr/local/libexec/osworld-wait-display
install -Dm644 10-wait-for-display.conf /etc/systemd/system/osworld.service.d/10-wait-for-display.conf
runuser -u user -- env DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus gsettings set org.gnome.desktop.a11y.applications screen-reader-enabled true
cd /usr/share/xdg-desktop-portal/portals
grep -Fq 'org.freedesktop.impl.portal.FileChooser;' gtk.portal
sed -i 's/org.freedesktop.impl.portal.FileChooser;//' gnome.portal
echo '5f20d37bb29f2784131145d8296167c40e7070f2e62255d3f4d98cd36abc96ee  gnome.portal' | sha256sum -c -
