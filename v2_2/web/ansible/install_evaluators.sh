#!/usr/bin/env bash
# Run only on the private Ubuntu 22.04 builder, after the headless base.
set -euo pipefail
source_dir=${1:?verified evaluator bundle required}
export DEBIAN_FRONTEND=noninteractive
unset DISPLAY
apt-get update -qq
apt-get install -y --no-install-recommends \
  git bubblewrap darktable=3.8.1-2 gimp ffmpeg tesseract-ocr tesseract-ocr-eng \
  xvfb xauth snapd fonts-liberation fonts-dejavu-core libgl1 libegl1 libopengl0 libgl1-mesa-dri libegl-mesa0 libglib2.0-0 \
  libasound2 libatk-bridge2.0-0 libatk1.0-0 libcups2 libdrm2 libgbm1 \
  libnss3 libxcomposite1 libxdamage1 libxfixes3 libxkbcommon0 libxrandr2

# Keep system Python 3.10 for photography. Harbor and media use the standalone
# 3.12 interpreter at the exact path they already probe on Desktop.
tools=$(mktemp -d)
trap 'rm -rf -- "$tools"' EXIT
python3 -m venv "$tools/build"
export PATH="$tools/build/bin:$PATH"
pip install --no-cache-dir uv==0.8.22 playwright==1.55.0
bash "$source_dir/provision_dreamsim_runtime.sh" "$source_dir"
py=/opt/osworld/eval-venvs/dreamsim/bin/python
"$py" -IB -c 'import sys; assert sys.version_info[:2] == (3,12)'
"$py" -IB -m venv "$tools/test-venv"
"$tools/test-venv/bin/python" -m pip --version

# Photography accepts chromium for its HTML-to-PDF step. The Web base
# deliberately excludes the Google Chrome desktop package.
export PLAYWRIGHT_BROWSERS_PATH=/opt/osworld/browsers
playwright install --no-shell chromium
browser=$(python -c 'from playwright.sync_api import sync_playwright
with sync_playwright() as p:
    print(p.chromium.executable_path)')
test -x "$browser"
ln -s "$browser" /usr/local/bin/chromium

# Match the Desktop Shotcut revision. The grader discovers the bundled melt
# by its snap path, even when an unrelated /usr/bin/melt is on PATH.
systemctl enable --now snapd.socket
timeout 600 snap wait system seed.loaded
snap install shotcut --classic --revision=2364
snap refresh --hold=forever shotcut
dpkg-query -W bubblewrap darktable gimp ffmpeg tesseract-ocr xvfb > /opt/osworld/web-evaluator-packages.txt
