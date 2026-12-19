#!/usr/bin/env bash
# Keep osworld-server (port 5000) up through slow GPU boots (base 14).
#
# Run as root on a base-image builder started from base 13, never on a task VM:
#   provision_osworld_boot.sh            install, self-check, write a receipt
#   provision_osworld_boot.sh finalize   clear machine identity before imaging
#
# On GPU instances the NVIDIA driver delays GDM, so osworld.service started
# before the X display existed, failed four times within a minute and hit its
# start limit. Runners then had to restart it over SSH (desktop_ready.py). This
# drop-in makes the service wait for the display and never stop retrying, so a
# runner reaches every clone over HTTP alone. main.py is unchanged.
# Progress goes to /var/log/osworld-boot-provision.log; the receipt is
# /opt/osworld/osworld-boot.json.
set -euo pipefail

RECEIPT=/opt/osworld/osworld-boot.json
DROPIN_DIR=/etc/systemd/system/osworld.service.d
DROPIN=$DROPIN_DIR/10-wait-for-display.conf
WAIT=/usr/local/libexec/osworld-wait-display
DESKTOP_USER=user

[ "$(id -u)" -eq 0 ] || { echo "run as root" >&2; exit 1; }

if [ "${1:-}" = finalize ]; then
  # Fresh machine identity on every VM; no shell history or runner state.
  rm -rf /home/$DESKTOP_USER/.osworld-runs /home/$DESKTOP_USER/.osworld-guest \
    /root/.bash_history /home/$DESKTOP_USER/.bash_history
  truncate -s 0 /etc/machine-id
  rm -f /var/lib/dbus/machine-id
  ln -s /etc/machine-id /var/lib/dbus/machine-id
  sync
  echo "finalized: machine-id cleared; create the image now"
  exit 0
fi

exec > >(tee -a /var/log/osworld-boot-provision.log) 2>&1
test ! -e "$RECEIPT" || { echo "$RECEIPT already exists" >&2; exit 1; }
systemctl cat osworld.service | grep -qx 'ExecStart=/usr/bin/python /home/user/server/main.py'

install -d -m 0755 "$(dirname "$WAIT")" "$DROPIN_DIR"
cat > "$WAIT" <<'EOF'
#!/bin/sh
# Succeed once the service's X display accepts a client (the same check as the
# runner's desktop_ready.py). Give up after ten minutes so systemd restarts the
# unit and the wait begins again.
i=0
while [ "$i" -lt 300 ]; do
  xdpyinfo >/dev/null 2>&1 && exit 0
  sleep 2
  i=$((i + 1))
done
echo "X display $DISPLAY not ready after 600 s" >&2
exit 1
EOF
chmod 0755 "$WAIT"
cat > "$DROPIN" <<EOF
# base 14: survive slow GPU boots (scripts/tools/provision_osworld_boot.sh).
[Unit]
After=display-manager.service
StartLimitIntervalSec=0

[Service]
ExecStartPre=$WAIT
TimeoutStartSec=660
Restart=always
RestartSec=5
EOF
chmod 0644 "$DROPIN"
systemctl daemon-reload

# The unit as a clone will see it: unlimited restarts behind the display wait.
[ "$(systemctl show osworld -p StartLimitIntervalUSec --value)" = 0 ]
[ "$(systemctl show osworld -p Restart --value)" = always ]
systemctl show osworld -p ExecStartPre --value | grep -q "$WAIT"
runuser -u $DESKTOP_USER -- env DISPLAY=:0 HOME=/home/$DESKTOP_USER "$WAIT"

# The service must come back by itself after it is killed (no start limit).
before=$(systemctl show osworld -p MainPID --value)
systemctl kill -s KILL osworld
for _ in $(seq 1 60); do
  now=$(systemctl show osworld -p MainPID --value)
  if [ "$(systemctl is-active osworld)" = active ] && [ "$now" != 0 ] \
    && [ "$now" != "$before" ] \
    && python3 -c 'import socket; socket.create_connection(("127.0.0.1", 5000), 2)' 2>/dev/null; then
    break
  fi
  sleep 1
done
[ "$(systemctl is-active osworld)" = active ]
python3 -c 'import socket; socket.create_connection(("127.0.0.1", 5000), 2)'

install -d -m 0755 /opt/osworld
cat > "$RECEIPT" <<EOF
{
  "unit": "osworld.service",
  "dropin": "$DROPIN",
  "dropin_sha256": "$(sha256sum "$DROPIN" | cut -d' ' -f1)",
  "wait_for_display": "$WAIT",
  "wait_for_display_sha256": "$(sha256sum "$WAIT" | cut -d' ' -f1)",
  "start_limit_interval_usec": "$(systemctl show osworld -p StartLimitIntervalUSec --value)",
  "restart": "$(systemctl show osworld -p Restart --value)",
  "server_main_sha256": "$(sha256sum /home/$DESKTOP_USER/server/main.py | cut -d' ' -f1)"
}
EOF
chmod 0644 "$RECEIPT"
cat "$RECEIPT"
echo "provision complete"
