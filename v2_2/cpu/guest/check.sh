#!/bin/bash
check_cpu() {
    local receipt spec pkg ver
    test "$(cat /opt/osworld/cpu-edition)" = "$1"
    if command -v ufw >/dev/null 2>&1; then
        ufw status | grep -qx 'Status: inactive'
    fi
    java -version
    test -f /usr/lib/jvm/java-17-openjdk-amd64/lib/libawt_xawt.so
    for spec in \
        'libsecret-tools=0.20.5-2' \
        'gstreamer1.0-plugins-good=1.20.3-0ubuntu1.12' \
        'pulseaudio-utils=1:15.99.1+dfsg1-1ubuntu2.2' \
        'xdotool=1:3.20160805.1-4'; do
        pkg="${spec%%=*}"
        ver="${spec#*=}"
        test "$(dpkg-query -W -f='${Version}\n' "$pkg" | sort -u)" = "$ver"
    done
    runuser -u user -- env DISPLAY=:0 XAUTHORITY=/run/user/1000/gdm/Xauthority \
        /usr/bin/python3 -c 'import pyautogui, PyQt5, PIL'
    for receipt in knossos meeting task2082 workplace rental-phone; do
        test -s "/opt/osworld/$receipt-runtime.json"
    done
    docker compose version
    docker run --rm --network none osworld-workplace-python:20261106 python -c 'import psycopg, fastapi, openpyxl'
    /opt/osworld/eval-venvs/dreamsim/bin/python -c 'import torch; assert torch.version.cuda is None'
    test -x /opt/Slicer/Slicer
    if [[ $1 == cpu-large ]]; then
        for receipt in cfd obs musescore racecar jaamsim animation; do
            test -s "/opt/osworld/$receipt-runtime.json"
        done
        test -x /opt/osworld/eval-venvs/cad/bin/python
        blender --version | grep 'Blender 5.0.1'
        for spec in \
            'krita=1:5.0.2+dfsg-1build1' \
            'cloudcompare=2.11.3-4' \
            'lmms=1.2.2+dfsg1-2build8' \
            'lmms-common=1.2.2+dfsg1-2build8' \
            'tap-plugins=1.0.0-1' \
            'caps=0.9.26-1build1'; do
            pkg="${spec%%=*}"
            ver="${spec#*=}"
            test "$(dpkg-query -W -f='${Version}\n' "$pkg" | sort -u)" = "$ver"
        done
        echo 'f70bae195a9544e3cd4f576f2cfa9b7f39ce33b5e2d5d4806a6f27cae7a5eabd  /usr/bin/lmms' | sha256sum -c -
        test "$(flatpak info --system --show-commit io.github.OpenToonz)" = 0920c8058c12df034cc2e670fe5b88e3392368f9b8e74f2b9230c6f1b884877c
        test -x /usr/local/bin/opentoonz
        test "$(readlink /snap/shotcut/current)" = 2364
        grep -q '^version: 26\.9\.27$' /snap/shotcut/2364/meta/snap.yaml
    fi
    df -h /
}
