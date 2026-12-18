#!/usr/bin/env bash
# Add the regional operations runtime (base 26) for task 2-082.
#
# Run as root on a base-image builder started from base 25, never on a task VM:
#   provision_task2082_runtime.sh SPEC
#
# SPEC is runtime/tools/task2082_runtime. Installs, root-owned, under
# /opt/osworld/task2082-runtime:
# - docker/bin: Docker 28.0.1 static binaries and rootless extras;
#   docker/cli-plugins/docker-compose: Compose 2.33.1. Nothing is linked onto
#   the system PATH, so the image's own Docker is unchanged;
# - images.tar: the six application images, pulled by digest and saved under
#   their tags from a rootless containerd image store; loaded the same way,
#   their pinned `name@sha256:` references resolve without a registry;
# - native/current: MinIO and mc built from pinned source commits, plus the
#   hash-pinned Python wheels installed for Python 3.12 (python/). The task's
#   pinned production files mount /opt/osworld2082-native/current, so that
#   path is a symlink to native/.
# Also installs the packages rootless Docker needs (uidmap, dbus-user-session,
# slirp4netns, fuse-overlayfs) and jq, sysstat and iptables.
#
# A throwaway user runs a rootless engine with the containerd image store: it
# pulls the images, saves them, builds the native tools, then starts from an
# empty store, loads images.tar and runs a container by digest with no network.
# Progress goes to /var/log/osworld-task2082-provision.log; the receipt is
# /opt/osworld/task2082-runtime.json.
#
# Before imaging: `apt-get clean` and run provision_osworld_boot.sh finalize.
set -euo pipefail

SPEC=$(realpath "$1")
ROOT=/opt/osworld/task2082-runtime
RECEIPT=/opt/osworld/task2082-runtime.json
APT_PACKAGES="uidmap dbus-user-session slirp4netns fuse-overlayfs jq sysstat iptables"
BUILD=/var/tmp/task2082-build
PROBE=t2082build
PROBE_UID=1950

[ "$(id -u)" -eq 0 ] || { echo "run as root" >&2; exit 1; }
exec > >(tee -a /var/log/osworld-task2082-provision.log) 2>&1
test -f "$SPEC/pins.json"
test ! -e "$ROOT" && test ! -e "$RECEIPT"
rm -rf "$BUILD" && install -d -m 755 "$BUILD"
pin() { jq -r "$1" "$SPEC/pins.json"; }

apt-get update -qq
# shellcheck disable=SC2086
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq $APT_PACKAGES

# Docker static binaries, rootless extras and Compose, each SHA-256 pinned.
install -d -m 755 "$ROOT/docker/bin" "$ROOT/docker/cli-plugins" "$ROOT/native"
fetch() {  # url sha256 target
    curl -fsSL --retry 3 --connect-timeout 30 "$1" -o "$3"
    echo "$2  $3" | sha256sum -c -
}
fetch "$(pin .docker.url)" "$(pin .docker.sha256)" "$BUILD/docker.tgz"
fetch "$(pin .rootless_extras.url)" "$(pin .rootless_extras.sha256)" "$BUILD/rootless.tgz"
fetch "$(pin .compose.url)" "$(pin .compose.sha256)" "$ROOT/docker/cli-plugins/docker-compose"
tar -xzf "$BUILD/docker.tgz" -C "$ROOT/docker/bin" --strip-components=1 --no-same-owner
tar -xzf "$BUILD/rootless.tgz" -C "$ROOT/docker/bin" --strip-components=1 --no-same-owner
chmod 755 "$ROOT/docker/cli-plugins/docker-compose"
test "$("$ROOT/docker/bin/dockerd" --version | cut -d' ' -f3 | tr -d ,)" = "$(pin .docker.version)"

# Throwaway rootless engine with the containerd image store.
groupadd --gid $PROBE_UID $PROBE
useradd --create-home --uid $PROBE_UID --gid $PROBE_UID --shell /bin/bash $PROBE
grep -q "^$PROBE:" /etc/subuid
loginctl enable-linger $PROBE
systemctl start user@$PROBE_UID.service
PROBE_HOME=/home/$PROBE
SOCK=unix:///run/user/$PROBE_UID/docker.sock
as_probe() {
    runuser -u $PROBE -- env XDG_RUNTIME_DIR=/run/user/$PROBE_UID \
        DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/$PROBE_UID/bus \
        PATH="$ROOT/docker/bin:/usr/sbin:/usr/bin:/sbin:/bin" DOCKER_HOST=$SOCK "$@"
}
install -d -m 700 -o $PROBE -g $PROBE "$PROBE_HOME/.config/docker" \
    "$PROBE_HOME/.config/systemd/user" "$PROBE_HOME/.docker/cli-plugins"
echo '{"features": {"containerd-snapshotter": true}}' > "$PROBE_HOME/.config/docker/daemon.json"
ln -s "$ROOT/docker/cli-plugins/docker-compose" "$PROBE_HOME/.docker/cli-plugins/docker-compose"
cat > "$PROBE_HOME/.config/systemd/user/docker.service" <<EOF
[Service]
Environment=PATH=$ROOT/docker/bin:/usr/sbin:/usr/bin:/sbin:/bin
ExecStart=$ROOT/docker/bin/dockerd-rootless.sh --host=$SOCK
Delegate=yes
EOF
chown -R $PROBE:$PROBE "$PROBE_HOME/.config" "$PROBE_HOME/.docker"
engine() {  # start an engine and wait until it answers
    as_probe systemctl --user daemon-reload
    as_probe systemctl --user start docker.service
    for _ in $(seq 1 90); do as_probe docker info >/dev/null 2>&1 && break; sleep 1; done
    as_probe docker info --format '{{.Driver}} {{json .SecurityOptions}}' | tee /dev/stderr | grep -q rootless
}
engine
as_probe docker compose version

# Images, pulled by digest and saved under their tags: a digest-only save
# loads unnamed, and `name@sha256:` then no longer resolves.
mapfile -t IMAGES < <(jq -r '.images[]' "$SPEC/pins.json")
mapfile -t TAGS < <(jq -r '.images | keys[]' "$SPEC/pins.json")
for tag in "${TAGS[@]}"; do
    image=$(jq -r --arg t "$tag" '.images[$t]' "$SPEC/pins.json")
    as_probe docker pull -q "$image"
    as_probe docker tag "$image" "$tag"
done
install -d -m 755 -o $PROBE "$BUILD/out"
as_probe docker save -o "$BUILD/out/images.tar" "${TAGS[@]}"

# Native tools: wheels installed offline by the pinned Python image, then MinIO
# and mc built from pinned commits with the pinned Go builder.
WORK=$PROBE_HOME/native && install -d -m 755 -o $PROBE "$WORK" "$WORK/wheels" "$WORK/output"
python3 - "$SPEC/pins.json" "$WORK/wheels" <<'EOF'
import hashlib, json, sys, urllib.request
pins, folder = json.load(open(sys.argv[1])), sys.argv[2]
lines = []
for row in pins["python_wheels"]:
    data = urllib.request.urlopen(row["url"], timeout=120).read()
    if len(data) != row["bytes"] or hashlib.sha256(data).hexdigest() != row["sha256"]:
        sys.exit("wheel hash mismatch: " + row["filename"])
    open(f"{folder}/{row['filename']}", "wb").write(data)
    lines.append(f"{row['name']}=={row['version']} --hash=sha256:{row['sha256']}")
open(f"{folder}/requirements.txt", "w").write("\n".join(lines) + "\n")
EOF
chown -R $PROBE "$WORK"
as_probe docker run --rm --network none -v "$WORK/wheels:/wheels:ro" -v "$WORK/output:/output" \
    "$(pin .python_image)" python -m pip install --no-index --require-hashes \
    --find-links=/wheels --target=/output/python -r /wheels/requirements.txt
as_probe docker pull -q "$(pin .go_builder)"
for i in $(seq 0 $(($(jq '.source_builds | length' "$SPEC/pins.json") - 1))); do
    row() { jq -r ".source_builds[$i].$1" "$SPEC/pins.json"; }
    name=$(row binary)
    as_probe docker run --rm --network bridge -v "$WORK/output:/output" "$(pin .go_builder)" bash -euo pipefail -c "
        git init -q /source && cd /source
        git fetch -q --depth=1 $(row repository) $(row commit)
        git checkout -q --detach FETCH_HEAD
        test \"\$(git rev-parse HEAD)\" = $(row commit)
        echo '$(row go_mod_sha256)  go.mod' | sha256sum -c -
        echo '$(row go_sum_sha256)  go.sum' | sha256sum -c -
        echo '$(row LICENSE_sha256)  LICENSE' | sha256sum -c -
        mkdir -p /output/bin /output/licenses
        GOTOOLCHAIN=local CGO_ENABLED=0 /usr/local/go/bin/go build -trimpath -buildvcs=false -o /output/bin/$name .
        cp LICENSE /output/licenses/$name.LICENSE"
done
cp -a "$WORK/output" "$ROOT/native/current"
ln -s "$ROOT/native" /opt/osworld2082-native
install -m 644 "$BUILD/out/images.tar" "$ROOT/images.tar"

# Smoke: an empty store loads images.tar, every reference resolves by digest,
# and a container runs by digest with networking off.
as_probe systemctl --user stop docker.service
rm -rf "$PROBE_HOME/.local/share/docker"
engine
as_probe docker load -q -i "$ROOT/images.tar"
for image in "${IMAGES[@]}"; do as_probe docker image inspect --format '{{.Id}}' "$image"; done
as_probe docker run --rm --pull=never --network none \
    -v /opt/osworld2082-native/current:/vendor:ro -e PYTHONPATH=/vendor/python \
    "$(pin .python_image)" python -c "import psycopg, pika, boto3; print('wheels ok')"
"$ROOT/native/current/bin/minio" --version | head -1
"$ROOT/native/current/bin/mc" --version | head -1

# Remove the throwaway user and its engine.
as_probe systemctl --user stop docker.service
loginctl disable-linger $PROBE
systemctl stop user@$PROBE_UID.service || true
userdel -r $PROBE 2>/dev/null || userdel $PROBE
rm -rf "$PROBE_HOME" /run/user/$PROBE_UID
sed -i "/^$PROBE:/d" /etc/subuid /etc/subgid
chown -R root:root "$ROOT"
chmod -R a+rX,go-w "$ROOT"

python3 - "$ROOT" "$RECEIPT" "$SPEC/pins.json" $APT_PACKAGES <<'EOF'
import hashlib, json, subprocess, sys
from pathlib import Path
root, receipt, spec, packages = Path(sys.argv[1]), sys.argv[2], sys.argv[3], sys.argv[4:]
def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()
pins = json.load(open(spec))
files = {
    str(p.relative_to(root)): sha(p)
    for p in sorted(root.rglob("*"))
    if p.is_file() and "native/current/python" not in str(p)
}
version = lambda q: subprocess.check_output(
    ["dpkg-query", "-W", "-f=${Version}", q], text=True
)
data = {
    "schema_version": 1,
    "root": str(root),
    "docker_version": pins["docker"]["version"],
    "compose_version": pins["compose"]["version"],
    "images": pins["images"],
    "images_tar_sha256": files["images.tar"],
    "source_builds": {b["binary"]: b["commit"] for b in pins["source_builds"]},
    "python_wheels": [f"{w['name']}=={w['version']}" for w in pins["python_wheels"]],
    "apt": {p: version(p) for p in packages},
    "files": files,
    "smoke": "empty rootless containerd store loaded images.tar; all references resolved by digest; python image ran offline with the wheels",
}
open(receipt, "w").write(json.dumps(data, indent=2) + "\n")
print(json.dumps({k: v for k, v in data.items() if k != "files"}, indent=2))
EOF
chmod 0644 "$RECEIPT"
rm -rf "$BUILD"
echo "task2082 runtime ready; receipt sha256: $(sha256sum "$RECEIPT" | cut -d' ' -f1)"
