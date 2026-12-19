#!/bin/bash
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
# v2.1 includes obsolete third-party apt sources. Preserve local applications.
for source in /etc/apt/sources.list.d/{google-chrome,vscode}.list; do
    if test -f "$source"; then mv "$source" "$source.disabled"; fi
done
python3 - <<'PY'
from pathlib import Path
p=Path('/home/user/server/main.py')
s=p.read_text()
if '_append_event(' in s and 'def _append_event(' not in s:
    # Insert before the entry point. Avoid recording command bodies or secrets.
    import ast
    guard=next(n for n in ast.parse(s).body if isinstance(n,ast.If) and '__name__' in ast.unparse(n.test))
    lines=s.splitlines(True)
    lines.insert(guard.lineno-1, 'def _append_event(event, payload, ts=None):\n    app.logger.info("event=%s ts=%s", event, ts)\n\n')
    compile(''.join(lines),str(p),'exec')
    p.write_text(''.join(lines))
PY
systemctl reset-failed osworld || true
systemctl restart osworld
for i in {1..60}; do curl -fsS http://127.0.0.1:5000/platform && break; sleep 2; done
curl -fsS http://127.0.0.1:5000/platform
# Default to the NVIDIA open kernel module metapackage (same full graphics GLX/EGL/Vulkan user-space)
# so a single image boots on Turing (T4), Ampere (A10G/A100), Ada (L4/L40S), and Hopper (H100).
# Install mesa-vulkan-drivers so Vulkan probing falls back cleanly to lavapipe on CPU-only hosts.
NVIDIA_DRIVER_PKG="${OSWORLD_NVIDIA_DRIVER_PKG:-nvidia-driver-595-open}"
apt-get install -y --no-install-recommends git unzip jq python3-venv python3-pip acl xz-utils mesa-vulkan-drivers "linux-headers-$(uname -r)" "$NVIDIA_DRIVER_PKG"
# Skip nvidia-persistenced cleanly on CPU-only hosts instead of entering a failed/degraded state.
# Check PCI vendor 0x10de instead of /dev/nvidiactl so fresh GPU boots still start persistenced
# before device nodes are created.
install -d -m 0755 /etc/systemd/system/nvidia-persistenced.service.d
cat >/etc/systemd/system/nvidia-persistenced.service.d/10-require-gpu.conf <<'UNIT'
[Service]
ExecCondition=/bin/sh -c 'grep -q 0x10de /sys/bus/pci/devices/*/vendor 2>/dev/null'
UNIT
chmod 0644 /etc/systemd/system/nvidia-persistenced.service.d/10-require-gpu.conf
# Prevent ubuntu-drivers-common gpu-manager from auto-rewriting Xorg to the NVIDIA X11 driver.
systemctl mask gpu-manager.service 2>/dev/null || true
# Replace v2.1's legacy /etc/X11/xorg.conf (which lacked AutoAddGPU/AutoBindGPU=false and
# carried an orphan modesetting Card0 / nonexistent Device0) so rootless Xorg under gdm3
# binds deterministically to /etc/X11/xorg.conf.d/10-dummy.conf even when nvidia-persistenced
# initializes /dev/dri/card0 before user@1000.service starts. Keeps nvidia_drm enabled for
# CUDA/EGL/Vulkan offscreen rendering.
cat >/etc/X11/xorg.conf <<'XORG'
Section "ServerFlags"
    Option "MaxClients" "2048"
    Option "AutoAddGPU" "false"
    Option "AutoBindGPU" "false"
EndSection

Section "ServerLayout"
    Identifier "OSWorldDummyLayout"
    Screen 0 "DummyScreen" 0 0
EndSection
XORG
chmod 0644 /etc/X11/xorg.conf
systemctl daemon-reload
