#!/bin/bash
set -euo pipefail
cd /var/tmp/v22
snap watch '--last=auto-refresh?' >/dev/null
if [[ $(snap list shotcut | awk 'NR==2 {print $3}') != 2364 ]]; then
    snap refresh shotcut --revision=2364
fi
snap refresh --hold=forever shotcut
test "$(snap list shotcut | awk 'NR==2 {print $3}')" = 2364
# Configure cross-family / cross-cloud DHCP networking and cap wait-online before sealing.
# Use netplan generate (not apply) so the active builder SSH connection is never dropped.
install -d -m 0755 /etc/cloud/cloud.cfg.d /etc/netplan /etc/systemd/system/systemd-networkd-wait-online.service.d
cat >/etc/cloud/cloud.cfg.d/99-disable-network-config.cfg <<'CLOUD'
network: {config: disabled}
CLOUD
chmod 0644 /etc/cloud/cloud.cfg.d/99-disable-network-config.cfg
rm -f /etc/netplan/*.yaml
cat >/etc/netplan/50-osworld-dhcp.yaml <<'NETPLAN'
network:
  version: 2
  renderer: networkd
  ethernets:
    all-en:
      match:
        name: "e*"
      dhcp4: true
      dhcp-identifier: mac
      optional: true
NETPLAN
chmod 0600 /etc/netplan/50-osworld-dhcp.yaml
netplan generate
cat >/etc/systemd/system/systemd-networkd-wait-online.service.d/10-any-interface.conf <<'WAIT'
[Service]
ExecStart=
ExecStart=/lib/systemd/systemd-networkd-wait-online --any --timeout=15
WAIT
chmod 0644 /etc/systemd/system/systemd-networkd-wait-online.service.d/10-any-interface.conf
systemctl daemon-reload
systemctl enable systemd-networkd.service
python3 -I -B guest/check.py --seal
install -d /usr/local/share/osworld-check
cp -r scripts/tools/offline_desktop_runtime scripts/tools/verify_desktop_offline_matrix.py /usr/local/share/osworld-check/
cp edition.py /usr/local/share/osworld-check/
sed -e "s@/var/tmp/v22@/usr/local/share/osworld-check@g" -e 's@scripts/tools/@@g' guest/check.py >/usr/local/share/osworld-check/check.py
apt-get clean
systemctl stop docker.service docker.socket containerd.service
rm -f /var/lib/docker/engine-id
bash scripts/tools/provision_osworld_boot.sh finalize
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
for leak in /root/.aws /home/user/.aws /root/.cache/huggingface/token /home/user/.cache/huggingface/token /home/user/.codex/auth.json; do
    if [[ -e "$leak" ]]; then
        echo "Refusing to seal image with credential artifact: $leak" >&2
        exit 1
    fi
done
cd /
rm -rf /var/tmp/v22 /tmp/v22-upload
sync
