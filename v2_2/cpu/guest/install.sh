#!/bin/bash
set -euo pipefail
case "$1" in cpu-small|cpu-large) ;; *) exit 2 ;; esac
export DEBIAN_FRONTEND=noninteractive
cd /var/tmp/v22/runtime/tools
step() {
    printf '%s %s free=%s\n' "$(date -u +%FT%TZ)" "$2" "$(df -h --output=avail / | tail -1)" | tee -a /var/log/osworld-cpu-build.log
    "$@"
}
export -f step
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
if command -v ufw >/dev/null 2>&1; then
    ufw --force disable
    systemctl disable --now ufw || true
fi
apt-get update -qq
apt-get install -y git unzip jq python3-pip acl mesa-vulkan-drivers docker.io docker-compose-v2 \
    xclip wmctrl scrot ffmpeg libnss3-tools python3-venv build-essential \
    openjdk-17-jre python3-pyqt5
apt-mark hold openjdk-17-jre
systemctl enable --now docker
usermod -aG docker user
python3 -m pip install --no-cache-dir uv==0.13.17
install -d -o user -g user /home/user/.local/bin
ln -sfn /usr/local/bin/uv /home/user/.local/bin/uv
step bash ../../guest/compat/install.sh
step bash provision_dreamsim_runtime.sh ../metrics
step bash ../../guest/eval.sh common
step bash ../../guest/phone.sh
step bash provision_knossos_runtime.sh knossos_runtime ../../assets/knossos
step bash provision_meeting_runtime.sh meeting_runtime
step bash provision_regional_ops_runtime.sh regional_ops_runtime
step bash ../../guest/workplace.sh
if [[ $1 == cpu-large ]]; then
    step bash ../../guest/large.sh
fi
echo "$1" >/opt/osworld/cpu-edition
source ../../guest/check.sh
check_cpu "$1"
