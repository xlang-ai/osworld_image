"""Fetch signed URLs without placing the controller credential in the guest."""

import hashlib, json, sys, os, time, urllib.request, shutil
from pathlib import Path

with open(sys.argv[1]) as f:
    pins = json.load(f)
os.unlink(sys.argv[1])
for name, (url, sha, size) in pins.items():
    file = Path("/var/tmp/v22/assets") / name
    file.parent.mkdir(parents=True, exist_ok=True)
    print("Downloading", name, flush=True)
    last_exc = None
    for attempt in range(4):
        try:
            with (
                urllib.request.urlopen(url, timeout=300) as src,
                file.open("wb") as dst,
            ):
                shutil.copyfileobj(src, dst, 1024 * 1024)
            last_exc = None
            break
        except Exception as exc:
            last_exc = exc
            time.sleep(3 * (attempt + 1))
    if last_exc is not None:
        raise RuntimeError(f"{name}: {type(last_exc).__name__}") from None
    h = hashlib.sha256()
    with file.open("rb") as src:
        for block in iter(lambda: src.read(1024 * 1024), b""):
            h.update(block)
    if file.stat().st_size != size or h.hexdigest() != sha:
        raise ValueError(name)
