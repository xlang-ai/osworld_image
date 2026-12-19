#!/usr/bin/env bash
set -euo pipefail

if [[ "$(id -u)" -ne 0 ]]; then
    echo "Run as root on a fresh OSWorld Ubuntu/XFCE image." >&2
    exit 1
fi

: "${SCRATCH_SOURCE_ARCHIVE:?Set SCRATCH_SOURCE_ARCHIVE to the pinned Scratch source tar.gz}"
: "${SCRATCH_SOURCE_SHA256:?Set SCRATCH_SOURCE_SHA256}"
: "${SCRATCH_SMOKE_SB3:?Set SCRATCH_SMOKE_SB3}"
: "${SCRATCH_SMOKE_SHA256:?Set SCRATCH_SMOKE_SHA256}"
: "${SCRATCH_RENDERER_HTML:?Set SCRATCH_RENDERER_HTML}"
: "${SCRATCH_RENDERER_MJS:?Set SCRATCH_RENDERER_MJS}"
: "${SCRATCH_PROBE_SCRIPT:?Set SCRATCH_PROBE_SCRIPT}"

SCRATCH_COMMIT="b4a7764322d4018dff916df75a042ba578bcf2a2"
SCRATCH_VERSION="15.2.0"
NODE_VERSION="24.21.0"
NODE_SHA256="fd8e59d5a511510f6a298afb548f18c7d2b1be404d8b4a27d94fbe49f56cb2d6"
PLAYWRIGHT_VERSION="1.55.0"
INSTALL_ROOT="/opt/osworld/task_3_019"
SOURCE_ROOT="/usr/src/osworld-scratch-editor-${SCRATCH_COMMIT}"

printf '%s  %s\n' "${SCRATCH_SOURCE_SHA256}" "${SCRATCH_SOURCE_ARCHIVE}" | sha256sum -c -
printf '%s  %s\n' "${SCRATCH_SMOKE_SHA256}" "${SCRATCH_SMOKE_SB3}" | sha256sum -c -

find /etc/apt/sources.list.d -maxdepth 1 -type f -iname '*google*' \
    ! -name '*.disabled' -exec mv '{}' '{}.disabled' \; || true
apt-get update
DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    pkg-config libpixman-1-dev libcairo2-dev libpango1.0-dev \
    libjpeg-dev libgif-dev librsvg2-dev \
    ca-certificates curl ffmpeg fonts-dejavu-core fonts-noto-color-emoji \
    libasound2 libatk-bridge2.0-0 libatk1.0-0 libcups2 libdrm2 libgbm1 \
    libgtk-3-0 libnss3 libx11-xcb1 libxcb1 libxcomposite1 libxdamage1 \
    libxfixes3 libxkbcommon0 libxrandr2 scrot xdotool xz-utils
rm -rf /var/lib/apt/lists/*
command -v google-chrome >/dev/null
command -v ffmpeg >/dev/null
command -v ffprobe >/dev/null

node_archive="/tmp/node-v${NODE_VERSION}-linux-x64.tar.xz"
curl --fail --location --retry 4 \
    "https://nodejs.org/dist/v${NODE_VERSION}/node-v${NODE_VERSION}-linux-x64.tar.xz" \
    --output "${node_archive}"
printf '%s  %s\n' "${NODE_SHA256}" "${node_archive}" | sha256sum -c -
BUILD_NODE="/tmp/node-v${NODE_VERSION}-linux-x64"
rm -rf "${BUILD_NODE}"
tar -xJf "${node_archive}" -C /tmp
SYSTEM_PATH="${PATH}"
export PATH="${BUILD_NODE}/bin:${SYSTEM_PATH}"
test "$(node --version)" = "v${NODE_VERSION}"

rm -rf "${SOURCE_ROOT}" "${INSTALL_ROOT}"
install -d -m 0755 "${SOURCE_ROOT}" "${INSTALL_ROOT}/web"
tar -xzf "${SCRATCH_SOURCE_ARCHIVE}" --strip-components=1 -C "${SOURCE_ROOT}"
test "$(tr -d '[:space:]' < "${SOURCE_ROOT}/.nvmrc")" = "${NODE_VERSION}"
test "$(node -p "require('${SOURCE_ROOT}/packages/scratch-gui/package.json').version")" = "${SCRATCH_VERSION}"

cd "${SOURCE_ROOT}"
HUSKY=0 npm ci --no-audit --no-fund
# Preserve the dependency order declared by the official monorepo while
# excluding scratch-media-lib-scripts, which is a release helper rather than a
# runtime dependency and expects publishing-only inputs absent from git archive.
npm run build --workspace @scratch/task-herder
npm run build --workspace @scratch/scratch-storage
npm run build --workspace @scratch/scratch-svg-renderer
npm run build --workspace @scratch/scratch-paint
npm run build --workspace @scratch/scratch-render
npm run build --workspace @scratch/scratch-vm
npm run build --workspace @scratch/scratch-gui

test -f packages/scratch-gui/build/index.html
test -f packages/scratch-storage/dist/web/scratch-storage.js
test -f packages/scratch-svg-renderer/dist/web/scratch-svg-renderer.js
test -f packages/scratch-render/dist/web/scratch-render.js
test -f packages/scratch-vm/dist/web/scratch-vm.js
cp -a packages/scratch-gui/build "${INSTALL_ROOT}/editor"
install -m 0644 packages/scratch-storage/dist/web/scratch-storage.js "${INSTALL_ROOT}/web/scratch-storage.js"
install -m 0644 packages/scratch-svg-renderer/dist/web/scratch-svg-renderer.js "${INSTALL_ROOT}/web/scratch-svg-renderer.js"
install -m 0644 packages/scratch-render/dist/web/scratch-render.js "${INSTALL_ROOT}/web/scratch-render.js"
install -m 0644 packages/scratch-vm/dist/web/scratch-vm.js "${INSTALL_ROOT}/web/scratch-vm.js"
install -m 0644 "${SCRATCH_RENDERER_HTML}" "${INSTALL_ROOT}/renderer.html"
install -m 0755 "${SCRATCH_RENDERER_MJS}" "${INSTALL_ROOT}/render_project.mjs"
install -m 0755 "${SCRATCH_PROBE_SCRIPT}" "${INSTALL_ROOT}/check_runtime.py"
install -m 0644 "${SCRATCH_SMOKE_SB3}" "${INSTALL_ROOT}/smoke.sb3"

export PATH="${SYSTEM_PATH}"
RUNTIME_NODE="$(node --version | sed 's/^v//')"
cd "${INSTALL_ROOT}"
npm init --yes >/dev/null
npm install --no-audit --no-fund --omit=dev --save-exact "playwright-core@${PLAYWRIGHT_VERSION}"

python3 - "${INSTALL_ROOT}" "${SCRATCH_COMMIT}" "${SCRATCH_VERSION}" \
    "${RUNTIME_NODE}" "${PLAYWRIGHT_VERSION}" "${NODE_VERSION}" <<'PY'
import hashlib, json, pathlib, sys

root = pathlib.Path(sys.argv[1])
excluded = {"runtime-manifest.json", "probe.json"}
files = {}
for path in sorted(item for item in root.rglob("*") if item.is_file()):
    relative = path.relative_to(root).as_posix()
    if relative in excluded:
        continue
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    files[relative] = digest.hexdigest()
manifest = {
    "schema_version": 1,
    "status": "candidate",
    "scratch_commit": sys.argv[2],
    "versions": {
        "scratch_commit": sys.argv[2],
        "scratch_version": sys.argv[3],
        "node": sys.argv[4],
        "playwright_core": sys.argv[5],
        "build_node": sys.argv[6],
    },
    "files": files,
    "task_assets_included": False,
    "model_credentials_deployed": False,
}
(root / "runtime-manifest.json").write_text(
    json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
)
PY

python3 "${INSTALL_ROOT}/check_runtime.py" --runtime "${INSTALL_ROOT}" \
    --output /tmp/scratch-probe.json --allow-candidate
python3 - "${INSTALL_ROOT}/runtime-manifest.json" <<'PY'
import json, pathlib, sys
path = pathlib.Path(sys.argv[1])
manifest = json.loads(path.read_text(encoding="utf-8"))
manifest["status"] = "validated"
path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
PY
python3 "${INSTALL_ROOT}/check_runtime.py" --runtime "${INSTALL_ROOT}" \
    --output "${INSTALL_ROOT}/probe.json"

# Keep the exact source and licenses for reproducibility and Scratch's AGPL terms,
# but remove dependency/build caches that are not needed by the local editor.
rm -rf "${SOURCE_ROOT}/node_modules" "${SOURCE_ROOT}/packages/scratch-gui/build" \
    "${SOURCE_ROOT}/packages/scratch-render/dist" "${SOURCE_ROOT}/packages/scratch-vm/dist"
chmod -R a+rX "${INSTALL_ROOT}" "${SOURCE_ROOT}"
rm -rf "${BUILD_NODE}" "${node_archive}"
echo "Pinned Scratch runtime provisioning passed."
