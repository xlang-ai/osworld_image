"""Render a synthetic 3DGS splat through the installed renderer on the GPU.

Usage: smoke.py RENDERER_ROOT WORK_DIR. Prints the renderer's graphics info and
fails unless Chrome reached an NVIDIA device and drew the splat.
"""

import base64
import io
import json
from pathlib import Path
import subprocess
import sys

import numpy as np
from PIL import Image

FIELDS = (
    "x y z nx ny nz f_dc_0 f_dc_1 f_dc_2 opacity scale_0 scale_1 scale_2"
    " rot_0 rot_1 rot_2 rot_3"
).split()


def write_splat(path: Path, count: int = 4096) -> list:
    rng = np.random.default_rng(37)
    centers = rng.normal(size=(count, 3)).astype("<f4")
    centers /= np.linalg.norm(centers, axis=1, keepdims=True)
    data = np.zeros((count, len(FIELDS)), dtype="<f4")
    data[:, 0:3] = centers
    data[:, 6:9] = 1.5  # bright SH DC colour
    data[:, 9] = 4.0  # opaque
    data[:, 10:13] = -3.5  # log scale
    data[:, 13] = 1.0  # identity quaternion (w first)
    header = (
        "ply\nformat binary_little_endian 1.0\nelement vertex %d\n" % count
        + "".join("property float %s\n" % name for name in FIELDS)
        + "end_header\n"
    )
    path.write_bytes(header.encode() + data.tobytes())
    return [centers.min(axis=0).tolist(), centers.max(axis=0).tolist()]


def main() -> None:
    root, work = Path(sys.argv[1]), Path(sys.argv[2])
    asset = work / "smoke.ply"
    spec = {
        "width": 256,
        "height": 256,
        "fov": 50,
        "timeout": 120,
        "asset": str(asset),
        "rotation_z": 0,
        "bounds": write_splat(asset),
    }
    worker = subprocess.Popen(
        ["node", str(root / "worker.mjs"), json.dumps(spec)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    ready = json.loads(worker.stdout.readline())
    view = {"yaw": 0, "pitch": 10, "distance": 2.8, "pan_x": 0, "pan_y": 0}
    worker.stdin.write(json.dumps({**view, "background": "dark"}) + "\n")
    worker.stdin.flush()
    png = base64.b64decode(json.loads(worker.stdout.readline())["png"])
    worker.stdin.close()
    worker.wait(timeout=60)
    graphics = json.dumps(ready.get("graphics", {})).lower()
    if "nvidia" not in graphics or any(
        word in graphics for word in ("swiftshader", "llvmpipe", "software")
    ):
        raise SystemExit("renderer is not on the NVIDIA GPU: " + graphics)
    pixels = np.asarray(Image.open(io.BytesIO(png)).convert("L"))
    lit = int((pixels > 100).sum())
    if pixels.shape != (256, 256) or lit < 500:
        raise SystemExit("splat was not drawn: %d bright pixels" % lit)
    print(json.dumps({"graphics": ready["graphics"], "bright_pixels": lit}))


if __name__ == "__main__":
    main()
