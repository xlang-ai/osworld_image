#!/usr/bin/env bash
# Add the self-hosted meeting runtime (base 20) for task 3-063.
#
# Run as root on a base-image builder started from base 19, never on a task VM:
#   provision_meeting_runtime.sh SPEC
#
# SPEC is scripts/tools/meeting_runtime. Installs, root-owned:
# - docker-compose-v2 (Docker itself is in the image since base 16; held);
# - the Jitsi stable-11248 images (web, prosody, jicofo, jvb) and coturn
#   4.18.0-r0, pulled by tag and checked against the pinned image IDs, so the
#   companion starts the meeting without pulling;
# - Node 22.18.0 (SHA-256 pinned) and the Playwright 1.62.1 package from the
#   lockfile at /opt/osworld/meeting-runtime; the coordinator drives the image's
#   own Chrome, so no Playwright browser is downloaded;
# - libnss3-tools, xclip, python3-pyatspi, wmctrl and python3-yaml for the
#   task machine's desktop and the meeting bootstrap.
# A headless Chrome page is opened through Playwright as a smoke test. Progress
# goes to /var/log/osworld-meeting-provision.log; the receipt is
# /opt/osworld/meeting-runtime.json.
#
# Before imaging: `apt-get clean`, stop docker and docker.socket, delete
# /var/lib/docker/engine-id and run provision_osworld_boot.sh finalize.
set -euo pipefail

SPEC=$(realpath "$1")
ROOT=/opt/osworld/meeting-runtime
RECEIPT=/opt/osworld/meeting-runtime.json
NODE_VERSION=22.18.0
NODE_ARCHIVE=node-v$NODE_VERSION-linux-x64.tar.xz
NODE_SHA256=c1bfeecf1d7404fa74728f9db72e697decbd8119ccc6f5a294d795756dfcfca7
APT_PACKAGES="docker-compose-v2 libnss3-tools xclip python3-pyatspi wmctrl python3-yaml"
BUILD=/tmp/meeting-build

[ "$(id -u)" -eq 0 ] || { echo "run as root" >&2; exit 1; }
exec > >(tee -a /var/log/osworld-meeting-provision.log) 2>&1
for name in package.json package-lock.json images.json smoke.cjs; do test -f "$SPEC/$name"; done
test ! -e "$ROOT" && test ! -e "$RECEIPT"
command -v docker && systemctl is-active --quiet docker
rm -rf "$BUILD" && mkdir -p "$BUILD/home"
export HOME="$BUILD/home" npm_config_cache="$BUILD/npm-cache"

apt-get update -qq
# shellcheck disable=SC2086
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq $APT_PACKAGES
apt-mark hold docker-compose-v2
docker compose version

# Jitsi and coturn images, checked by image ID.
python3 - "$SPEC/images.json" <<'EOF'
import json, subprocess, sys
for name, pin in json.load(open(sys.argv[1]))["images"].items():
    subprocess.run(["docker", "pull", "-q", pin["image"]], check=True)
    actual = subprocess.check_output(
        ["docker", "image", "inspect", "--format", "{{.Id}}", pin["image"]], text=True
    ).strip()
    if actual != pin["image_id"]:
        sys.exit(f"{name}: {pin['image']} is {actual}, pinned {pin['image_id']}")
    print(name, "ok", actual)
EOF

# Node and the Playwright package; integrity comes from the lockfile.
install -d -m 755 "$ROOT"
curl -fsSL "https://nodejs.org/dist/v$NODE_VERSION/$NODE_ARCHIVE" -o "$BUILD/$NODE_ARCHIVE"
echo "$NODE_SHA256  $BUILD/$NODE_ARCHIVE" | sha256sum -c -
install -d -m 755 "$ROOT/node"
tar -xJf "$BUILD/$NODE_ARCHIVE" --strip-components=1 -C "$ROOT/node" --no-same-owner
test "$("$ROOT/node/bin/node" --version)" = "v$NODE_VERSION"
install -m 644 "$SPEC/package.json" "$SPEC/package-lock.json" "$SPEC/images.json" "$ROOT/"
install -m 644 "$SPEC/smoke.cjs" "$ROOT/smoke.cjs"
(cd "$ROOT" && PATH="$ROOT/node/bin:$PATH" npm ci --ignore-scripts --no-audit --no-fund)
chown -R root:root "$ROOT"
chmod -R a+rX,go-w "$ROOT"

# Smoke: Playwright drives the image's Chrome headless, as the coordinator does.
smoke=$("$ROOT/node/bin/node" "$ROOT/smoke.cjs")
echo "smoke: $smoke"

python3 - "$ROOT" "$RECEIPT" "$SPEC/images.json" "$smoke" $APT_PACKAGES <<'EOF'
import hashlib, json, subprocess, sys
from pathlib import Path
root, receipt, images, smoke, *packages = sys.argv[1:]
sha = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()
files = {
    p.relative_to(root).as_posix(): sha(p)
    for p in sorted(Path(root).rglob("*"))
    if p.is_file() and not p.is_symlink()
}
manifest = Path(root).parent / "meeting-runtime.manifest.json"
manifest.write_text(json.dumps(files, indent=1, sort_keys=True) + "\n")
lock = json.loads((Path(root) / "package-lock.json").read_text())["packages"]
value = {
    "schema_version": 1,
    "root": root,
    "node": subprocess.check_output([root + "/node/bin/node", "--version"], text=True).strip(),
    "node_archive_sha256": "c1bfeecf1d7404fa74728f9db72e697decbd8119ccc6f5a294d795756dfcfca7",
    "playwright": lock["node_modules/playwright"]["version"],
    "images": json.loads(Path(images).read_text())["images"],
    "apt": {
        p: subprocess.check_output(["dpkg-query", "-W", "-f=${Version}", p], text=True)
        for p in packages
    },
    "docker_compose": subprocess.check_output(["docker", "compose", "version", "--short"], text=True).strip(),
    "manifest": str(manifest),
    "manifest_sha256": sha(manifest),
    "manifest_files": len(files),
    "smoke": json.loads(smoke),
}
Path(receipt).write_text(json.dumps(value, indent=2) + "\n")
print(json.dumps(value, indent=2))
EOF
chmod 0644 "$RECEIPT" /opt/osworld/meeting-runtime.manifest.json
rm -rf "$BUILD"
echo "meeting runtime ready; receipt sha256: $(sha256sum "$RECEIPT" | cut -d' ' -f1)"
