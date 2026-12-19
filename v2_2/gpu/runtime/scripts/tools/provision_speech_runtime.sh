#!/usr/bin/env bash
# Add the shared-image speech runtime (base 15) and the jammy-updates source.
#
# Run as root on a base-image builder, never on a task VM:
#   provision_speech_runtime.sh /path/to/scripts/tools/speech_runtime
#
# Installs faster-whisper from hash-locked binary wheels into a root-owned venv
# at /opt/osworld/video-speech, the pinned Systran/faster-whisper-small.en model
# (every file size/SHA-256 checked) and /usr/local/bin/osworld-transcribe. Proves
# an offline transcription in a network-less namespace, removes caches and seals
# the tree. The receipt is written outside the measured tree; pin its sha256 in
# the environment profile (speech_runtime_receipt_sha256).
#
# Also adds jammy-updates to apt: base 14 has packages from it installed but no
# source for it, so a pinned -dev package cannot resolve its dependencies.
set -euo pipefail

SPEC=$(realpath "$1")
ROOT=/opt/osworld/video-speech
RECEIPT=/opt/osworld/video-speech.json
LAUNCHER=/usr/local/bin/osworld-transcribe
BUILD=/tmp/speech-build
export HOME="$BUILD/home" XDG_CACHE_HOME="$BUILD/home/.cache"
export PIP_CACHE_DIR="$BUILD/pip-cache" HF_HOME="$BUILD/hf" HF_HUB_DISABLE_XET=1
export PYTHONDONTWRITEBYTECODE=1

for name in requirements.txt transcribe.py model.json; do test -f "$SPEC/$name"; done
test ! -e "$ROOT" && test ! -e "$RECEIPT" && test ! -e "$LAUNCHER"
mkdir -p "$BUILD/home"

# jammy-updates from the image's own mirror, once.
if ! grep -rqs "^deb .* jammy-updates " /etc/apt/sources.list /etc/apt/sources.list.d; then
  MIRROR=$(awk '/^deb / && $3 == "jammy" {print $2; exit}' /etc/apt/sources.list)
  test -n "$MIRROR"
  echo "deb $MIRROR jammy-updates main restricted universe multiverse" \
    > /etc/apt/sources.list.d/jammy-updates.list
fi
apt-get update -qq
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3-venv ffmpeg

python3 -m venv "$ROOT/venv"
"$ROOT/venv/bin/pip" install -q --no-compile --require-hashes --only-binary=:all: \
  -r "$SPEC/requirements.txt"

# The pinned model, checked file by file.
"$ROOT/venv/bin/python" -B - "$SPEC/model.json" "$ROOT/model" <<'EOF'
import hashlib, json, sys
from pathlib import Path
from huggingface_hub import hf_hub_download

pin, target = json.loads(Path(sys.argv[1]).read_text()), Path(sys.argv[2])
for name, spec in pin["files"].items():
    path = Path(hf_hub_download(pin["repo_id"], name, revision=pin["revision"], local_dir=target))
    data = path.read_bytes()
    assert len(data) == spec["size_bytes"], name
    assert hashlib.sha256(data).hexdigest() == spec["sha256"], name
print("model files:", sorted(pin["files"]))
EOF
rm -rf "$ROOT/model/.cache"

install -m 644 "$SPEC/transcribe.py" "$ROOT/transcribe.py"
cat > "$LAUNCHER" <<EOF
#!/bin/sh
exec $ROOT/venv/bin/python -B $ROOT/transcribe.py "\$@" --model-dir $ROOT/model
EOF
chmod 755 "$LAUNCHER"

find "$ROOT" -name __pycache__ -type d -prune -exec rm -rf {} +
chown -R root:root "$ROOT"
chmod -R a+rX,go-w "$ROOT"

# Offline smoke as the desktop user: a short clip must transcribe.
SMOKE="$BUILD/smoke"
install -d -o user -g user "$SMOKE"
ffmpeg -loglevel error -f lavfi -i "sine=frequency=440:duration=2" "$SMOKE/smoke.wav"
chown user:user "$SMOKE/smoke.wav"
unshare -n sudo -u user env HF_HUB_OFFLINE=1 HOME=/home/user \
  "$LAUNCHER" "$SMOKE/smoke.wav" "$SMOKE/smoke.json"
python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); assert "segments" in d; print("smoke ok:", d["model"], round(d["duration_seconds"], 2))' "$SMOKE/smoke.json"

python3 -B - "$ROOT" "$RECEIPT" "$SPEC" <<'EOF'
import hashlib, json, subprocess, sys
from pathlib import Path

root, receipt, spec = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
digest = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
files = {
    p.relative_to(root).as_posix(): digest(p)
    for p in sorted(root.rglob("*"))
    if p.is_file() and not p.is_symlink()
}
freeze = subprocess.run(
    [str(root / "venv/bin/pip"), "freeze", "--all"], capture_output=True, text=True, check=True
).stdout.split()
receipt.write_text(json.dumps({
    "root": str(root),
    "launcher": "/usr/local/bin/osworld-transcribe",
    "model": json.loads((spec / "model.json").read_text()),
    "requirements_sha256": digest(spec / "requirements.txt"),
    "packages": freeze,
    "files": files,
}, indent=2) + "\n")
print("receipt files:", len(files))
EOF
chmod 644 "$RECEIPT"
sha256sum "$RECEIPT"
rm -rf "$BUILD"
