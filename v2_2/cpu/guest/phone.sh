#!/bin/bash
set -euo pipefail
root=/opt/rental-phone
manifest=base41_runtime/rental-manifest.json
receipt=/opt/osworld/rental-phone-runtime.json
helper=(python3 -I -B base41_runtime/helpers.py)
# Install the distro dependencies, then remove its competing desktop launcher.
apt-get install -y --no-install-recommends gnome-calls
apt-get purge -y gnome-calls
"${helper[@]}" safe-extract-tar --archive ../../assets/phone --dest /opt --required-prefix rental-phone
chown -R root:root "$root"
chmod -R a+rX,go-w "$root"
"${helper[@]}" write-rental-phone-receipt --manifest "$manifest" --target "$receipt"
"${helper[@]}" validate-rental-phone --manifest "$manifest" --root "$root" --receipt "$receipt" --expected-uid 0 --check-ldd
