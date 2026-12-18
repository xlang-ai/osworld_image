#!/usr/bin/env bash
# Author-side build; normal task setup downloads the verified frontend only.
# Run inside the pinned OBS application's matching Flatpak SDK (25.08).
set -euo pipefail
here=$(cd -- "$(dirname -- "$0")" && pwd)
work=${1:?Specify an empty build directory on the author machine}
mkdir -p "$work"
work=$(cd -- "$work" && pwd)
test ! -e "$work/source"
curl --fail --location --retry 3 \
    https://github.com/obsproject/obs-studio/releases/download/32.2.2/OBS-Studio-32.2.2-Sources.tar.gz \
    -o "$work/obs-sources.tar.gz"
printf '%s  %s\n' ec81fb66b03e75ddb3076b576f62679c39262e0e9960cef3e17a40dc5d68e6b4 "$work/obs-sources.tar.gz" | sha256sum --check
mkdir "$work/source"
tar -xf "$work/obs-sources.tar.gz" --strip-components=1 -C "$work/source"
patch --batch --forward -d "$work/source" -p1 < "$here/obs-alignment-lifetime.patch"
python3 "$here/prepare_frontend.py" "$work/source"
export PKG_CONFIG_PATH=/app/lib/pkgconfig
cmake -S "$work/source" -B "$work/build" -G Ninja \
    -DCMAKE_BUILD_TYPE=Release -DCMAKE_PREFIX_PATH=/app \
    -DCMAKE_INSTALL_PREFIX=/app -DCMAKE_INSTALL_LIBDIR=lib \
    -DCMAKE_BUILD_WITH_INSTALL_RPATH=ON -DCMAKE_INSTALL_RPATH=/app/lib \
    "-DCMAKE_EXE_LINKER_FLAGS=-fPIC -Wl,-rpath-link,/app/lib" \
    -DOBS_VERSION_OVERRIDE=32.2.2 -DENABLE_SCRIPTING=OFF \
    -DENABLE_BROWSER=OFF -DENABLE_VLC=OFF -DENABLE_AJA=OFF \
    -DENABLE_DECKLINK=OFF -DENABLE_WEBRTC=OFF
cmake --build "$work/build" --target obs-studio -j "${OBS_BUILD_JOBS:-6}"
cp "$work/build/frontend/obs" "$work/obs"
# Keep -fPIC at LTO link time as well as compile time. A COPY relocation for
# QCoreApplication::self gives this frontend a separate null application pointer.
if readelf -rW "$work/obs" | grep 'R_X86_64_COPY.*QCoreApplication'; then
    echo "Incompatible Qt global-data COPY relocation" >&2
    exit 1
fi
sha256sum "$work/obs"
# Copy ONLY this frontend into the pinned application's overlay. Its unmodified
# plugins, including browser panels and scripting, remain from the base Flatpak.
