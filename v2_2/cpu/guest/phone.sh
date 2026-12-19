#!/bin/bash
set -euo pipefail
root=/opt/rental-phone
manifest=app_manifests/rental-manifest.json
receipt=/opt/osworld/rental-phone-runtime.json
helper=(python3 -I -B app_manifests/helpers.py)
# Install the distro dependencies, then remove its competing desktop launcher.
apt-get update -qq
apt-get install -y --no-install-recommends gnome-calls
apt-get purge -y gnome-calls
apt-get install -y \
    libsecret-tools=0.20.5-2 \
    gstreamer1.0-plugins-good=1.20.3-0ubuntu1.12 \
    pulseaudio-utils=1:15.99.1+dfsg1-1ubuntu2.2 \
    xdotool=1:3.20160805.1-4
apt-mark hold libsecret-tools gstreamer1.0-plugins-good pulseaudio-utils xdotool
"${helper[@]}" safe-extract-tar --archive ../../assets/phone --dest /opt --required-prefix rental-phone
chown -R root:root "$root"
chmod -R a+rX,go-w "$root"
"${helper[@]}" write-rental-phone-receipt --manifest "$manifest" --target "$receipt"
"${helper[@]}" validate-rental-phone --manifest "$manifest" --root "$root" --receipt "$receipt" --expected-uid 0 --check-ldd
