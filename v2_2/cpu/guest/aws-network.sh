#!/bin/bash
set -euo pipefail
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
