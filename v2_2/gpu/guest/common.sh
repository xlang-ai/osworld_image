#!/bin/bash
set -euo pipefail
exec > >(tee -a /var/log/osworld-v22.log) 2>&1
step() {
    echo "Installing $*"
    local tag attempt=1
    tag=$(basename -- "$2")
    if [[ $tag == -I ]]; then tag=$(basename -- "$4"); fi
    while true; do
        if "$@"; then break; fi
        echo "Failed: $tag (attempt $attempt)" >&2
        if (( attempt < 2 )); then
            attempt=$((attempt + 1))
            echo "Retrying $tag in 15s (transient download/network guard)..." >&2
            sleep 15
            continue
        fi
        [[ -f /run/v22-debug ]] || return 1
        # Bounded retry window on a disposable diagnostic builder.
        for ((i=0; i<120; ++i)); do
            [[ ! -f /run/v22-retry ]] || break
            sleep 5
        done
        [[ -f /run/v22-retry ]] || return 1
        rm /run/v22-retry
    done
}
export DEBIAN_FRONTEND=noninteractive
cd /var/tmp/v22/scripts/tools
assets=/var/tmp/v22/assets
export OSWORLD_BASE41_CACHE_DIR=$assets OSWORLD_FLIGHTGEAR_CACHE_DIR=$assets
export V22_MIN_FREE_GIB=65
apt-get install -y git unzip docker.io docker-compose-v2 flatpak libnss3-tools xdotool scrot mesa-utils wmctrl python3-venv jq zstd
systemctl enable --now docker
usermod -aG docker user
flatpak remote-add --if-not-exists flathub https://dl.flathub.org/repo/flathub.flatpakrepo
python3 -m pip install --no-cache-dir uv==0.13.17
install -d -o user -g user /home/user/.local/bin
ln -sfn /usr/local/bin/uv /home/user/.local/bin/uv
# Keep Ubuntu's Node 12 headers intact. The desktop uses the pinned Node 22 first.
node=node-v22.16.0-linux-x64
curl -fsSL --retry 4 "https://nodejs.org/dist/v22.16.0/$node.tar.xz" -o /tmp/v22-node.tar.xz
echo 'f4cb75bb036f0d0eddf6b79d9596df1aaab9ddccd6a20bf489be5abe9467e84e  /tmp/v22-node.tar.xz' | sha256sum -c -
tar -xJf /tmp/v22-node.tar.xz --no-same-owner -C /opt
rm /tmp/v22-node.tar.xz
for executable in node npm npx; do ln -sfn /opt/$node/bin/$executable /usr/local/bin/$executable; done
export PATH=/usr/local/bin:$PATH
test "$(node -v)" = v22.16.0
step bash provision_codex_vm.sh
step bash provision_computer_use_runtime.sh
step bash provision_portal_filechooser.sh
runuser -u user -- env DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus gsettings set org.gnome.desktop.a11y.applications screen-reader-enabled true
step bash ../../guest/apps.sh
step bash provision_dreamsim_runtime.sh ../../dev_tasks
step bash provision_animation_runtime.sh
step bash provision_speech_runtime.sh speech_runtime
step bash provision_splat_runtime.sh splat_runtime "$assets"/lichtfeld-*.tar.gz "$assets"/supersplat-*.tar.gz
step bash provision_knossos_runtime.sh knossos_runtime "$assets/knossos"
step bash provision_meeting_runtime.sh meeting_runtime
# The public desktop includes empty MuseScore folders. Preserve any files.
if [[ -d /home/user/Documents/MuseScore4 ]]; then
    find /home/user/Documents/MuseScore4 -depth -type d -empty -delete
fi
step bash provision_musescore_runtime.sh musescore_runtime
step bash provision_obs_runtime.sh obs_runtime "$assets/obs"
step bash provision_task2082_runtime.sh task2082_runtime
step bash ../../guest/speed.sh
step bash provision_cad_runtime.sh cad_runtime
step python3 -I -B provision_robot_engineering_runtime.py
step bash ../../guest/cfd.sh
step bash ../../guest/workplace.sh
step bash provision_luanti_runtime.sh
# The Jammy mirrors have superseded two December security revisions.
sed -i -e 's/"git-lfs": "3.0.2-1ubuntu0.3"/"git-lfs": "3.0.2-1ubuntu0.4"/' -e 's/"jq": "1.6-2.1ubuntu3.3"/"jq": "1.6-2.1ubuntu3.4"/' offline_desktop_runtime/apt-packages.json
step bash provision_desktop_offline_deps.sh
step bash provision_base40_creator_and_flightgear.sh
step bash provision_base41_runtime.sh
