#!/usr/bin/env bash
# Run as root on both the builder and a cold, offline clone.
set -euo pipefail
unset DISPLAY
renderer=/snap/shotcut/current/melt
if [[ ! -x "$renderer" ]]; then renderer=/snap/shotcut/current/Shotcut.app/melt; fi
test -x "$renderer"

for cmd in gimp-console darktable-cli pdfinfo pdftoppm pdftotext ffmpeg ffprobe tesseract; do
  command -v "$cmd"
done
runuser -u user -- bwrap --unshare-all --ro-bind / / /usr/bin/true
runuser -u user -- env -u DISPLAY bash -se -- "$renderer" <<'SMOKE'
set -euo pipefail
cd /tmp
probe=$(mktemp -d)
trap 'rm -rf -- "$probe"' EXIT
cd "$probe"
export HOME="$probe" QT_QPA_PLATFORM=offscreen LIBGL_ALWAYS_SOFTWARE=1
darktable-cli --version | grep -F 'darktable-cli 3.8.1'
gimp-console --version
timeout 90 xvfb-run -a gimp -idf --batch-interpreter=plug-in-script-fu-eval -b '(gimp-quit 0)'
tesseract --list-langs | grep -x eng
/opt/osworld/eval-venvs/dreamsim/bin/python -IB - <<'PYTHON'
from PIL import Image, ImageDraw, ImageFont
img = Image.new("RGB", (700, 120), "white")
font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 56)
ImageDraw.Draw(img).text((20, 20), "WEB COMPANION", font=font, fill="black")
img.save("ocr.png")
PYTHON
tesseract ocr.png stdout -l eng --psm 7 | grep -F 'WEB COMPANION'
darktable-cli ocr.png rendered.jpg --core --disable-opencl
test -s rendered.jpg
timeout 90 chromium --headless --no-sandbox --disable-gpu --disable-background-networking \
  --user-data-dir="$probe/profile" --print-to-pdf="$probe/check.pdf" about:blank
pdfinfo check.pdf >/dev/null
# An H.264 encode can succeed even when the Qt effects plugin failed to load.
libdir=$(dirname "$(readlink -f "$1")")/lib
LD_LIBRARY_PATH="$libdir" ldd "$libdir"/mlt-7/*.so > plugins.txt
if grep 'not found' plugins.txt; then exit 1; fi
timeout 90 xvfb-run -a "$1" color:red out=5 -consumer avformat:check.mp4 vcodec=libx264 acodec=aac real_time=-2
ffprobe -v error -show_entries stream=codec_name check.mp4 | grep -F h264
SMOKE
