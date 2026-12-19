#!/bin/bash
set -euo pipefail
for path in /root/.aws /home/user/.aws /root/.cache/huggingface/token /home/user/.cache/huggingface/token /home/user/.codex/auth.json; do
    test ! -e "$path" || { echo "Unexpected credential material on builder" >&2; exit 1; }
done
systemctl stop docker.socket docker.service containerd.service
rm -f /var/lib/docker/engine-id
if [[ $1 == aws ]]; then bash /var/tmp/v22/guest/aws-network.sh; fi
apt-get clean
rm -rf /home/user/.config/krita* /home/user/.local/share/krita* /home/user/.config/OpenToonz /home/user/.var/app/io.github.OpenToonz
truncate -s 0 /etc/machine-id
ln -sfn /etc/machine-id /var/lib/dbus/machine-id
cat >/etc/systemd/system/v22-ssh-identity.service <<'UNIT'
[Unit]
Description=Generate unique SSH host keys
Before=ssh.service
[Service]
Type=oneshot
ExecStart=/usr/bin/ssh-keygen -A
[Install]
WantedBy=multi-user.target
UNIT
systemctl enable v22-ssh-identity.service
rm -f /etc/ssh/ssh_host_* /home/user/.ssh/authorized_keys /root/.ssh/authorized_keys /home/ubuntu/.ssh/authorized_keys
cd /
rm -rf /var/tmp/v22 /tmp/v22-upload
sync
