#!/bin/bash
set -euo pipefail
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
sha=45bef9c4e46dabcc8e9917a891a7c4a5e447458e920005e70368a1d18028edfdabdf69489b30cdea83d63cf31047d7c1bbf0758c980dfe33e84f4c23f1f767a8
curl -fsSL --retry 4 "https://slicer-packages.kitware.com/api/v1/file/hashsum/sha512/$sha/download" -o "$work/slicer.tgz"
echo "$sha  $work/slicer.tgz" | sha512sum -c -
test ! -e /opt/Slicer
tar xzf "$work/slicer.tgz" --no-same-owner -C /opt
test -x /opt/Slicer-5.6.2-linux-amd64/Slicer
ln -s Slicer-5.6.2-linux-amd64 /opt/Slicer
ln -s /opt/Slicer/Slicer /usr/local/bin/Slicer
mkdir -p /usr/local/share/applications
cat >/usr/local/share/applications/slicer-5.6.2.desktop <<'ENTRY'
[Desktop Entry]
Type=Application
Name=3D Slicer 5.6.2
Exec=/opt/Slicer/Slicer %F
Icon=/opt/Slicer/lib/Slicer-5.6/qt-scripted-modules/Resources/docroot/images/3DSlicer-DesktopIcon.png
Terminal=false
Categories=Science;MedicalSoftware;
ENTRY
install -d -o user -g user -m755 /opt/Slicer/slicer.org/Extensions-32448
