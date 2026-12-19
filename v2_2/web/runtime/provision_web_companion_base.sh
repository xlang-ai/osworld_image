#!/usr/bin/env bash
# Provision a clean, pure-container, headless Web Companion v1 base on Ubuntu
# 22.04 LTS Server (100 GiB gp3) with IMDS disabled, cloud-init purged, ufw
# disabled, Docker 29 containerd-snapshotter enabled, and headless osworld-server
# listening on port 5000 (post_boot = companion_ready_v1).
#
# Run as root on a clean Ubuntu 22.04 Server builder VM, never on a task VM:
#   sudo bash scripts/tools/provision_web_companion_base.sh
#   sudo bash scripts/tools/provision_web_companion_images.sh --lockfile <base-images.lock.json>
#   sudo bash scripts/tools/provision_web_companion_base.sh finalize
set -euo pipefail

[ "$(id -u)" -eq 0 ] || { echo "run as root" >&2; exit 1; }

TOOLS_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
SPEC_DIR="${TOOLS_DIR}/web_companion_runtime"
APT_SPEC="${SPEC_DIR}/apt-packages.json"
DOCKER_SPEC="${SPEC_DIR}/docker-config.json"
SERVER_LOCK="${SPEC_DIR}/osworld-server.lock"
PHASE_SERVER_LOCK="${SPEC_DIR}/phase-server.lock"
L0_LOCK_HELPER="${SPEC_DIR}/l0_lock.py"
VERIFY_SCRIPT="${TOOLS_DIR}/verify_web_companion_offline.py"

BASE_RECEIPT="/opt/osworld/web-companion-base.json"
DOCKER_RECEIPT="/opt/osworld/docker-runtime.json"
SERVER_VENV="/opt/osworld/osworld-server-venv"
PHASE_SERVER_VENV="/opt/osworld/codex-remote/venv"
COMPANION_HOSTNAME="osworld-web-companion"
DESKTOP_USER="user"
CLIENT_PASSWORD="${OSWORLD_USER_PASSWORD:-osworld-public-evaluation}"

if [ "${1:-}" = "finalize" ]; then
  echo "=== Finalizing Web Companion v1 builder for AMI capture ==="
  rm -rf \
    "/home/${DESKTOP_USER}/.osworld-runs" \
    "/home/${DESKTOP_USER}/.osworld-guest" \
    "/home/${DESKTOP_USER}/.docker" \
    "/home/${DESKTOP_USER}/.cache/pip" \
    "/home/${DESKTOP_USER}/.cache/uv" \
    "/home/${DESKTOP_USER}/.bash_history" \
    /home/ubuntu/.docker \
    /home/ubuntu/.cache/pip \
    /home/ubuntu/.bash_history \
    /root/.docker \
    /root/.cache/pip \
    /root/.cache/uv \
    /root/.bash_history \
    /var/lib/osworld-image/instance-id \
    /var/lib/apt/lists/* \
    /home/ubuntu/.ssh/authorized_keys \
    /root/.ssh/authorized_keys \
    /tmp/web-companion-stage* \
    /tmp/web-docker-auth* \
    /tmp/relay-docker-auth*
  apt-get clean

  # Fail closed if any operator, model, registry, or HF credential remains.
  for leak in \
    /root/.aws \
    "/home/${DESKTOP_USER}/.aws" \
    /home/ubuntu/.aws \
    /root/.codex/auth.json \
    "/home/${DESKTOP_USER}/.codex/auth.json" \
    /root/.codex/config.toml \
    "/home/${DESKTOP_USER}/.codex/config.toml" \
    /root/.claude \
    "/home/${DESKTOP_USER}/.claude" \
    /root/.gemini \
    "/home/${DESKTOP_USER}/.gemini" \
    /root/.docker/config.json \
    "/home/${DESKTOP_USER}/.docker/config.json" \
    /home/ubuntu/.docker/config.json \
    /root/.cache/huggingface/token \
    "/home/${DESKTOP_USER}/.cache/huggingface/token"; do
    if [ -e "$leak" ]; then
      echo "Refusing to finalize: credential artifact still present at $leak" >&2
      exit 1
    fi
  done

  # Stop Docker and clear engine-id so every cold clone gets a fresh ID.
  systemctl stop docker.service docker.socket 2>/dev/null || true
  rm -f /var/lib/docker/engine-id

  # Ensure static hostname & /etc/hosts never retain the ephemeral builder IP.
  printf '%s\n' "$COMPANION_HOSTNAME" > /etc/hostname
  chmod 0644 /etc/hostname
  grep -Eq "^127\.0\.1\.1[[:space:]]+${COMPANION_HOSTNAME}([[:space:]]|\$)" /etc/hosts || {
    echo "Refusing to finalize: /etc/hosts missing 127.0.1.1 ${COMPANION_HOSTNAME}" >&2
    exit 1
  }

  # Clear builder SSH host keys so osworld-ssh-hostkeys.service regenerates unique keys.
  rm -f /etc/ssh/ssh_host_*

  # Clear machine-id so systemd regenerates a unique 32-hex ID on cold boot.
  truncate -s 0 /etc/machine-id
  rm -f /var/lib/dbus/machine-id
  ln -s /etc/machine-id /var/lib/dbus/machine-id
  sync
  echo "finalized: caches, docker config/engine-id, SSH host keys, and machine-id cleared; create Web Companion AMI now"
  exit 0
fi

exec > >(tee -a /var/log/osworld-web-companion-base-provision.log) 2>&1

test ! -e "$BASE_RECEIPT" || { echo "$BASE_RECEIPT already exists" >&2; exit 1; }
test -f "$APT_SPEC" || { echo "Missing $APT_SPEC" >&2; exit 1; }
test -f "$DOCKER_SPEC" || { echo "Missing $DOCKER_SPEC" >&2; exit 1; }
test -f "$SERVER_LOCK" || { echo "Missing $SERVER_LOCK" >&2; exit 1; }
test -f "$PHASE_SERVER_LOCK" || { echo "Missing $PHASE_SERVER_LOCK" >&2; exit 1; }
test -f "$L0_LOCK_HELPER" || { echo "Missing $L0_LOCK_HELPER" >&2; exit 1; }
test -f "$VERIFY_SCRIPT" || { echo "Missing $VERIFY_SCRIPT" >&2; exit 1; }

BUILD_DIR="$(mktemp -d /tmp/osworld-web-companion-build.XXXXXX)"
cleanup() {
  rm -rf "$BUILD_DIR"
}
trap cleanup EXIT
export PYTHONDONTWRITEBYTECODE=1

echo "=== [1/7] Pre-flight Ubuntu 22.04 check, disabling ufw & background online timers ==="
(. /etc/os-release && test "$ID" = "ubuntu" && test "$VERSION_ID" = "22.04")

if command -v ufw >/dev/null 2>&1; then
  ufw disable || true
  systemctl disable --now ufw.service 2>/dev/null || true
  UFW_OUT="$(ufw status 2>&1)"
  grep -Fxq "Status: inactive" <<< "$UFW_OUT" || {
    echo "Expected ufw to be inactive, got: $UFW_OUT" >&2
    exit 1
  }
fi

for unit in \
  apt-daily.timer \
  apt-daily-upgrade.timer \
  apt-daily.service \
  apt-daily-upgrade.service \
  unattended-upgrades.service \
  motd-news.timer \
  fwupd-refresh.timer \
  snap.amazon-ssm-agent.amazon-ssm-agent.service; do
  systemctl disable --now "$unit" 2>/dev/null || true
done

if command -v snap >/dev/null 2>&1 && snap list amazon-ssm-agent >/dev/null 2>&1; then
  snap remove --purge amazon-ssm-agent 2>/dev/null || true
fi

echo "=== [2/7] Purging cloud-init and pinning systemd-networkd EC2 DHCP ==="
systemctl disable --now cloud-init-local.service cloud-init.service cloud-config.service cloud-final.service 2>/dev/null || true
DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=600 purge -y cloud-init || true
rm -rf /etc/cloud /var/lib/cloud /etc/netplan/*.yaml /run/systemd/network/10-netplan-*

install -d -m 0755 /etc/systemd/network /etc/systemd/system/systemd-networkd-wait-online.service.d
cat > /etc/systemd/network/10-ec2-dhcp.network <<'EOF'
[Match]
Name=en* eth* ens*

[Network]
DHCP=ipv4
LinkLocalAddressing=no

[DHCPv4]
UseDNS=yes
UseRoutes=yes
UseMTU=yes
UseHostname=no
EOF
chmod 0644 /etc/systemd/network/10-ec2-dhcp.network

# Pin a deterministic static hostname and /etc/hosts entry so cold clones without
# cloud-init or VPC DNS never retain the builder IP or emit sudo host-resolution stderr.
printf '%s\n' "$COMPANION_HOSTNAME" > /etc/hostname
chmod 0644 /etc/hostname
hostnamectl set-hostname "$COMPANION_HOSTNAME" 2>/dev/null || hostname "$COMPANION_HOSTNAME"
cat > /etc/hosts <<EOF
127.0.0.1 localhost
127.0.1.1 ${COMPANION_HOSTNAME}

# The following lines are desirable for IPv6 capable hosts
::1 ip6-localhost ip6-loopback
fe00::0 ip6-localnet
ff00::0 ip6-mcastprefix
ff02::1 ip6-allnodes
ff02::2 ip6-allrouters
EOF
chmod 0644 /etc/hosts

cat > /etc/systemd/system/systemd-networkd-wait-online.service.d/10-any-interface.conf <<'EOF'
[Service]
ExecStart=
ExecStart=/lib/systemd/systemd-networkd-wait-online --any --timeout=15
EOF
chmod 0644 /etc/systemd/system/systemd-networkd-wait-online.service.d/10-any-interface.conf

# Pin NTP to AWS Link-Local Time Sync (169.254.169.123/32 UDP/123) only, so
# offline clones synchronize clock cleanly without public ntp.ubuntu.com egress.
install -d -m 0755 /etc/systemd/timesyncd.conf.d
cat > /etc/systemd/timesyncd.conf.d/osworld-aws-ntp.conf <<'EOF'
[Time]
NTP=169.254.169.123
FallbackNTP=
EOF
chmod 0644 /etc/systemd/timesyncd.conf.d/osworld-aws-ntp.conf

if [ -d /etc/chrony ]; then
  if [ -f /etc/chrony/chrony.conf ]; then
    sed -i -E 's/^[[:space:]]*(pool[[:space:]].*)/# disabled for offline: \1/' /etc/chrony/chrony.conf
  fi
  install -d -m 0755 /etc/chrony/conf.d
  cat > /etc/chrony/conf.d/osworld-aws-ntp.conf <<'EOF'
server 169.254.169.123 prefer iburst minpoll 4 maxpoll 4
EOF
  chmod 0644 /etc/chrony/conf.d/osworld-aws-ntp.conf
fi

systemctl daemon-reload
systemctl enable systemd-networkd.service systemd-networkd-wait-online.service systemd-resolved.service
if systemctl list-unit-files chrony.service --no-legend 2>/dev/null | grep -q '^chrony\.service'; then
  systemctl enable chrony.service
  systemctl restart chrony.service
elif systemctl list-unit-files systemd-timesyncd.service --no-legend 2>/dev/null | grep -q '^systemd-timesyncd\.service'; then
  systemctl enable systemd-timesyncd.service
  systemctl restart systemd-timesyncd.service
else
  echo "Neither chrony.service nor systemd-timesyncd.service is installed" >&2
  exit 1
fi

echo "=== [3/7] Installing pinned minimal headless APT toolset ==="
apt-get -o Acquire::Retries=5 -o DPkg::Lock::Timeout=600 update -qq
mapfile -t APT_TARGETS < <(python3 -I -B - "$APT_SPEC" <<'PY'
import json, sys
spec = json.loads(open(sys.argv[1], encoding="utf-8").read())
for pkg, ver in spec["pinned_and_held"].items():
    print(f"{pkg}={ver}")
PY
)
DEBIAN_FRONTEND=noninteractive apt-get \
  -o Acquire::Retries=5 \
  -o DPkg::Lock::Timeout=600 \
  install -y --no-install-recommends --allow-downgrades "${APT_TARGETS[@]}"

mapfile -t HOLD_PKGS < <(python3 -I -B - "$APT_SPEC" <<'PY'
import json, sys
for pkg in json.loads(open(sys.argv[1], encoding="utf-8").read())["hold_packages"]:
    print(pkg)
PY
)
if [ "${#HOLD_PKGS[@]}" -gt 0 ]; then
  apt-mark hold "${HOLD_PKGS[@]}"
fi

# nginx is installed for on-demand container/workplace routing but must stay off at boot.
systemctl disable --now nginx.service 2>/dev/null || true

# Fail closed if any forbidden desktop/cloud-init/Node package is installed.
python3 -I -B - "$APT_SPEC" <<'PY'
import json, subprocess, sys
spec = json.loads(open(sys.argv[1], encoding="utf-8").read())
present = []
for pkg in spec["forbidden_packages"]:
    res = subprocess.run(
        ["dpkg-query", "-W", "-f=${db:Status-Abbrev}", pkg],
        capture_output=True,
        text=True,
    )
    if res.returncode == 0 and len(res.stdout) >= 2 and res.stdout[1] == "i":
        present.append(pkg)
if present:
    raise SystemExit(f"Forbidden packages still installed on Web Companion: {present}")
PY

rm -rf /var/lib/apt/lists/*
apt-get clean

echo "=== [4/7] Configuring user (uid=1000, lingering), operator SSH keys, and cold-clone SSH hostkey unit ==="
# Preserve operator SSH key from default ubuntu user before relocating uid=1000 -> 1001.
if [ -s /home/ubuntu/.ssh/authorized_keys ]; then
  cp /home/ubuntu/.ssh/authorized_keys "${BUILD_DIR}/operator_authorized_keys"
elif [ -s "/home/${DESKTOP_USER}/.ssh/authorized_keys" ]; then
  cp "/home/${DESKTOP_USER}/.ssh/authorized_keys" "${BUILD_DIR}/operator_authorized_keys"
fi

if id -u ubuntu >/dev/null 2>&1 && [ "$(id -u ubuntu)" = "1000" ]; then
  loginctl terminate-user ubuntu 2>/dev/null || true
  pkill -KILL -u ubuntu 2>/dev/null || true
  sleep 1
  if ! getent group 1001 >/dev/null 2>&1; then
    groupmod -g 1001 ubuntu || true
  fi
  usermod -u 1001 -g ubuntu ubuntu
  chown -R ubuntu:ubuntu /home/ubuntu 2>/dev/null || true
fi

if ! id -u "$DESKTOP_USER" >/dev/null 2>&1; then
  if ! getent group "$DESKTOP_USER" >/dev/null 2>&1; then
    groupadd -g 1000 "$DESKTOP_USER"
  fi
  useradd -m -u 1000 -g 1000 -s /bin/bash "$DESKTOP_USER"
else
  test "$(id -u "$DESKTOP_USER")" = "1000" || {
    echo "Expected ${DESKTOP_USER} uid=1000, got $(id -u "$DESKTOP_USER")" >&2
    exit 1
  }
fi
test "$(id -u "$DESKTOP_USER")" = "1000"
test "$(id -g "$DESKTOP_USER")" = "1000"

echo "${DESKTOP_USER}:${CLIENT_PASSWORD}" | chpasswd
usermod -aG sudo,docker "$DESKTOP_USER"

# Suppress first-run sudo lecture banner on stderr while keeping password auth intact.
cat > /etc/sudoers.d/90-osworld-no-lecture <<'EOF'
Defaults lecture = never
EOF
chmod 0440 /etc/sudoers.d/90-osworld-no-lecture
visudo -cf /etc/sudoers.d/90-osworld-no-lecture >/dev/null

# Verify sudo resolves the static hostname locally with completely empty stderr.
SUDO_ERR="$(printf '%s\n' "$CLIENT_PASSWORD" | runuser -u "$DESKTOP_USER" -- sudo -S -k -p '' true 2>&1 >/dev/null)"
test -z "$SUDO_ERR" || {
  echo "Expected empty sudo stderr for ${DESKTOP_USER}, got: $SUDO_ERR" >&2
  exit 1
}

# Enable systemd user lingering so headless clones always create /run/user/1000/bus
# for systemd-run --user (used by HttpGuest guest_job.py) without GDM/X11 login.
loginctl enable-linger "$DESKTOP_USER"
# Wait briefly for systemd-logind to finish reaping relocated ubuntu uid=1000 if needed.
for _ in $(seq 1 10); do
  if [ -f "/var/lib/systemd/linger/${DESKTOP_USER}" ] && [ "$(loginctl show-user "$DESKTOP_USER" -p Linger --value 2>/dev/null || true)" = "yes" ]; then
    break
  fi
  sleep 1
  loginctl enable-linger "$DESKTOP_USER"
done
systemctl restart user@1000.service
for _ in $(seq 1 15); do
  if [ -S /run/user/1000/bus ]; then
    break
  fi
  sleep 1
done
test -d /run/user/1000 || {
  echo "Expected /run/user/1000 runtime dir after enabling linger" >&2
  exit 1
}
test -S /run/user/1000/bus || {
  echo "Expected /run/user/1000/bus user D-Bus socket after dbus-user-session + linger" >&2
  exit 1
}
runuser -u "$DESKTOP_USER" -- env \
  XDG_RUNTIME_DIR=/run/user/1000 \
  DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus \
  systemd-run --user --wait -- true

install -d -m 0700 -o "$DESKTOP_USER" -g "$DESKTOP_USER" "/home/${DESKTOP_USER}/.ssh"
if [ -s "${BUILD_DIR}/operator_authorized_keys" ]; then
  install -m 0600 -o "$DESKTOP_USER" -g "$DESKTOP_USER" \
    "${BUILD_DIR}/operator_authorized_keys" "/home/${DESKTOP_USER}/.ssh/authorized_keys"
fi
test -s "/home/${DESKTOP_USER}/.ssh/authorized_keys" || {
  echo "Missing operator authorized_keys at /home/${DESKTOP_USER}/.ssh/authorized_keys" >&2
  exit 1
}

cat > /etc/systemd/system/osworld-ssh-hostkeys.service <<'EOF'
[Unit]
Description=Regenerate missing OpenSSH host keys on cold clone
Before=ssh.service ssh.socket
ConditionPathExistsGlob=!/etc/ssh/ssh_host_*_key

[Service]
Type=oneshot
ExecStart=/usr/bin/ssh-keygen -A
RemainAfterExit=yes

[Install]
WantedBy=multi-user.target ssh.service
EOF
chmod 0644 /etc/systemd/system/osworld-ssh-hostkeys.service
systemctl daemon-reload
systemctl enable osworld-ssh-hostkeys.service ssh.service

echo "=== [5/7] Configuring Docker 29 containerd-snapshotter & VPC insecure-registries ==="
python3 -I -B "$L0_LOCK_HELPER" write-daemon-json \
  --docker-config "$DOCKER_SPEC" \
  --target /etc/docker/daemon.json
chmod 0644 /etc/docker/daemon.json
install -d -m 0755 /etc/docker/certs.d
systemctl enable docker.service containerd.service
systemctl restart docker.service

DOCKER_DRIVER="$(docker info --format '{{.Driver}}')"
DOCKER_STATUS="$(docker info --format '{{.DriverStatus}}')"
echo "Docker info: Driver=${DOCKER_DRIVER} Status=${DOCKER_STATUS}"
test "$DOCKER_DRIVER" = "overlayfs" || {
  echo "Expected Docker 29 containerd snapshotter (Driver=overlayfs), got ${DOCKER_DRIVER}" >&2
  exit 1
}
grep -q "io.containerd.snapshotter.v1" <<< "$DOCKER_STATUS" || {
  echo "Expected io.containerd.snapshotter.v1 in DriverStatus, got ${DOCKER_STATUS}" >&2
  exit 1
}
runuser -u "$DESKTOP_USER" -- docker info --format '{{.ServerVersion}}' >/dev/null

install -d -m 0755 /opt/osworld
python3 -I -B - "$DOCKER_RECEIPT" <<'PY'
import hashlib, json, subprocess, sys
from pathlib import Path

receipt_path = Path(sys.argv[1])
def run(cmd: list[str]) -> str:
    return subprocess.check_output(cmd, text=True).strip()

daemon_path = Path("/etc/docker/daemon.json")
daemon_cfg = json.loads(daemon_path.read_text(encoding="utf-8"))
payload = {
    "schema": "osworld-docker-runtime-v1",
    "docker_package_version": run(["dpkg-query", "-W", "-f=${Version}", "docker.io"]),
    "docker_compose_package_version": run(["dpkg-query", "-W", "-f=${Version}", "docker-compose-v2"]),
    "docker_buildx_package_version": run(["dpkg-query", "-W", "-f=${Version}", "docker-buildx"]),
    "daemon_json_path": str(daemon_path),
    "daemon_json_sha256": hashlib.sha256(daemon_path.read_bytes()).hexdigest(),
    "storage_driver": run(["docker", "info", "--format", "{{.Driver}}"]),
    "containerd_snapshotter": bool((daemon_cfg.get("features") or {}).get("containerd-snapshotter")),
    "insecure_registries": daemon_cfg["insecure-registries"],
}
receipt_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
print(receipt_path.read_text(encoding="utf-8"))
PY
chmod 0644 "$DOCKER_RECEIPT"

echo "=== [6/7] Installing pinned headless osworld-server (companion_ready_v1) ==="
read -r SRV_COMMIT SRV_URL SRV_SHA SRV_MAIN_SHA < <(python3 -I -B - "$DOCKER_SPEC" <<'PY'
import json, sys
s = json.loads(open(sys.argv[1], encoding="utf-8").read())["osworld_server"]
print(s["commit"], s["archive_url"], s["archive_sha256"], s["main_py_sha256"])
PY
)

SRV_TAR="${BUILD_DIR}/osworld-server.tar.gz"
curl -fsSL --retry 5 "$SRV_URL" -o "$SRV_TAR"
GOT_TAR_SHA="$(sha256sum "$SRV_TAR" | awk '{print $1}')"
test "$GOT_TAR_SHA" = "$SRV_SHA" || {
  echo "osworld-server archive SHA-256 mismatch: got $GOT_TAR_SHA, expected $SRV_SHA" >&2
  exit 1
}

rm -rf "/home/${DESKTOP_USER}/server"
mkdir -p "/home/${DESKTOP_USER}/server"
tar -xzf "$SRV_TAR" --strip-components=1 -C "/home/${DESKTOP_USER}/server"
GOT_MAIN_SHA="$(sha256sum "/home/${DESKTOP_USER}/server/main.py" | awk '{print $1}')"
test "$GOT_MAIN_SHA" = "$SRV_MAIN_SHA" || {
  echo "osworld-server main.py SHA-256 mismatch: got $GOT_MAIN_SHA, expected $SRV_MAIN_SHA" >&2
  exit 1
}
chown -R "${DESKTOP_USER}:${DESKTOP_USER}" "/home/${DESKTOP_USER}/server"

rm -rf "$SERVER_VENV"
python3 -m venv "$SERVER_VENV"
"${SERVER_VENV}/bin/pip" install \
  --no-cache-dir \
  --no-deps \
  --require-hashes \
  --only-binary=:all: \
  --no-binary=python3-xlib \
  --no-build-isolation \
  -r "$SERVER_LOCK"
"${SERVER_VENV}/bin/pip" check
chown -R root:root "$SERVER_VENV"
chmod -R a+rX,go-w "$SERVER_VENV"

# Install root-owned read-only PHASE_SERVER_PYTHON (/opt/osworld/codex-remote/venv)
# for runner/staged_task.py phase server imports (fastapi, httpx, uvicorn, pydantic).
rm -rf "$PHASE_SERVER_VENV"
install -d -m 0755 "$(dirname "$PHASE_SERVER_VENV")"
python3 -m venv "$PHASE_SERVER_VENV"
"${PHASE_SERVER_VENV}/bin/pip" install \
  --no-cache-dir \
  --no-deps \
  --require-hashes \
  --only-binary=:all: \
  -r "$PHASE_SERVER_LOCK"
"${PHASE_SERVER_VENV}/bin/pip" check
chown -R root:root "$(dirname "$PHASE_SERVER_VENV")"
chmod -R a+rX,go-w "$(dirname "$PHASE_SERVER_VENV")"
runuser -u "$DESKTOP_USER" -- "${PHASE_SERVER_VENV}/bin/python" -I -B -c \
  "import fastapi, httpx, uvicorn, pydantic; print('phase_server_python_ok')"

# Ensure NO X11 display-wait drop-in exists on headless Web Companion.
rm -rf /etc/systemd/system/osworld.service.d
rm -f /usr/local/libexec/osworld-wait-display

cat > /etc/systemd/system/osworld.service <<EOF
[Unit]
Description=OSWorld headless companion server
After=network-online.target user@1000.service
Wants=network-online.target user@1000.service
StartLimitIntervalSec=0

[Service]
Type=simple
User=${DESKTOP_USER}
Group=${DESKTOP_USER}
SupplementaryGroups=docker
WorkingDirectory=/home/${DESKTOP_USER}
Environment=HOME=/home/${DESKTOP_USER}
Environment=XDG_RUNTIME_DIR=/run/user/1000
Environment=DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus
Environment=OSWORLD_SERVER_HOST=0.0.0.0
Environment=OSWORLD_SERVER_PORT=5000
ExecStart=${SERVER_VENV}/bin/python /home/${DESKTOP_USER}/server/main.py
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF
chmod 0644 /etc/systemd/system/osworld.service
systemctl daemon-reload
systemctl enable --now osworld.service

for _ in $(seq 1 30); do
  if curl -fsS --max-time 2 http://127.0.0.1:5000/platform >/dev/null 2>&1; then
    break
  fi
  sleep 1
done
curl -fsS --max-time 5 http://127.0.0.1:5000/platform >/dev/null

# Verify restart resilience after SIGKILL (unlimited StartLimitIntervalSec=0).
BEFORE_PID="$(systemctl show osworld -p MainPID --value)"
systemctl kill -s KILL osworld
for _ in $(seq 1 30); do
  NOW_PID="$(systemctl show osworld -p MainPID --value)"
  if [ "$(systemctl is-active osworld)" = "active" ] \
    && [ "$NOW_PID" != "0" ] && [ "$NOW_PID" != "$BEFORE_PID" ] \
    && curl -fsS --max-time 2 http://127.0.0.1:5000/platform >/dev/null 2>&1; then
    break
  fi
  sleep 1
done
[ "$(systemctl is-active osworld)" = "active" ]
curl -fsS --max-time 5 http://127.0.0.1:5000/platform >/dev/null

echo "=== [7/7] Writing ${BASE_RECEIPT} and running headless base self-check ==="
python3 -I -B - "$SPEC_DIR" "$DOCKER_RECEIPT" "$BASE_RECEIPT" <<'PY'
import hashlib, json, os, subprocess, sys
from pathlib import Path

spec_dir = Path(sys.argv[1])
docker_receipt_path = Path(sys.argv[2])
base_receipt_path = Path(sys.argv[3])

apt_spec = json.loads((spec_dir / "apt-packages.json").read_text(encoding="utf-8"))
docker_spec = json.loads((spec_dir / "docker-config.json").read_text(encoding="utf-8"))

def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()

pkgs = sorted(apt_spec["pinned_and_held"])
dpkg_out = subprocess.check_output(
    ["dpkg-query", "-W", "-f=${Package}\t${Version}\n", *pkgs], text=True
)
apt_versions = dict(line.split("\t", 1) for line in dpkg_out.splitlines() if "\t" in line)

stat = os.statvfs("/")
payload = {
    "schema": "osworld-web-companion-base-v1",
    "phase_server_python": "/opt/osworld/codex-remote/venv/bin/python",
    "osworld_server_commit": docker_spec["osworld_server"]["commit"],
    "osworld_server_main_sha256": sha256_file(Path("/home/user/server/main.py")),
    "docker_runtime_receipt": str(docker_receipt_path),
    "docker_runtime_receipt_sha256": sha256_file(docker_receipt_path),
    "apt_packages": apt_versions,
    "root_fs_gib": {
        "total": round((stat.f_blocks * stat.f_frsize) / (1024**3), 2),
        "used": round(((stat.f_blocks - stat.f_bfree) * stat.f_frsize) / (1024**3), 2),
        "avail": round((stat.f_bavail * stat.f_frsize) / (1024**3), 2),
    },
}
base_receipt_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
print(base_receipt_path.read_text(encoding="utf-8"))
PY
chmod 0644 "$BASE_RECEIPT"

python3 -I -B "$VERIFY_SCRIPT" \
  --section base \
  --spec-dir "$SPEC_DIR" \
  --user "$DESKTOP_USER" \
  --min-free-gib "${WEB_BASE_MIN_FREE_GIB:-75}"

df -h /
echo "Web Companion v1 base provision complete; next run provision_web_companion_images.sh --lockfile <base-images.lock.json>"
