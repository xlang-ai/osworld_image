#!/bin/bash
set -euo pipefail
SYSTEM_PYTHON=python3
MANIFEST_HELPERS=app_manifests/helpers.py
JAAMSIM_MANIFEST=app_manifests/jaamsim-manifest.json
JAAMSIM_ROOT=/opt/osworld/jaamsim-2026-08
JAAMSIM_LAUNCHER=/usr/local/bin/jaamsim
JAAMSIM_RECEIPT=/opt/osworld/jaamsim-runtime.json
JAAMSIM_ARCHIVE_PATH=../../assets/jaamsim
JAAMSIM_STAGE=$(mktemp -d)
JAAMSIM_UNPACK="$JAAMSIM_STAGE/unpacked"
"$SYSTEM_PYTHON" -I -B "$MANIFEST_HELPERS" safe-extract-tar \
  --archive "$JAAMSIM_ARCHIVE_PATH" --dest "$JAAMSIM_UNPACK"

test -f "${JAAMSIM_UNPACK}/OpenJDK21U-jre.tar.gz" || { echo "JaamSim runtime archive missing OpenJDK21U-jre.tar.gz" >&2; exit 1; }
test -f "${JAAMSIM_UNPACK}/JaamSim2026-08.jar" || { echo "JaamSim runtime archive missing JaamSim2026-08.jar" >&2; exit 1; }

install -d -o root -g root -m 0755 "$JAAMSIM_ROOT"
tar --no-same-owner -xzf "${JAAMSIM_UNPACK}/OpenJDK21U-jre.tar.gz" -C "$JAAMSIM_ROOT"
shopt -s nullglob
JDK_DIRS=("${JAAMSIM_ROOT}"/jdk-*)
shopt -u nullglob
test "${#JDK_DIRS[@]}" -eq 1 || { echo "Expected 1 extracted jdk-* directory in ${JAAMSIM_ROOT}, found ${#JDK_DIRS[@]}" >&2; exit 1; }
mv "${JDK_DIRS[0]}" "${JAAMSIM_ROOT}/jre"
cp "${JAAMSIM_UNPACK}/JaamSim2026-08.jar" "${JAAMSIM_ROOT}/JaamSim2026-08.jar"
rm -rf "$JAAMSIM_STAGE"

chown -R root:root "$JAAMSIM_ROOT"
chmod -R a+rX,a-w "$JAAMSIM_ROOT"

cat > "$JAAMSIM_LAUNCHER" <<'EOF'
#!/usr/bin/env bash
set -e
HEADLESS_FLAG=""
for arg in "$@"; do
  if [ "$arg" = "-h" ]; then
    HEADLESS_FLAG="-Djava.awt.headless=true"
  fi
done
exec /opt/osworld/jaamsim-2026-08/jre/bin/java $HEADLESS_FLAG -jar /opt/osworld/jaamsim-2026-08/JaamSim2026-08.jar "$@"
EOF
chown root:root "$JAAMSIM_LAUNCHER"
chmod 0755 "$JAAMSIM_LAUNCHER"

"$SYSTEM_PYTHON" -I -B "$MANIFEST_HELPERS" write-jaamsim-receipt \
  --manifest "$JAAMSIM_MANIFEST" --target "$JAAMSIM_RECEIPT"
chown root:root "$JAAMSIM_RECEIPT"
chmod 0644 "$JAAMSIM_RECEIPT"

"$SYSTEM_PYTHON" -I -B "$MANIFEST_HELPERS" validate-jaamsim \
  --manifest "$JAAMSIM_MANIFEST" --root "$JAAMSIM_ROOT" --receipt "$JAAMSIM_RECEIPT" --launcher "$JAAMSIM_LAUNCHER" --expected-uid 0
