"""Verify the pinned Task 3-019 Scratch runtime and render a native smoke project."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _run(command: list[str]) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(command, text=True, capture_output=True)
    if result.returncode:
        raise RuntimeError(
            f"command exited {result.returncode}: {' '.join(command)}\n"
            f"stdout:\n{result.stdout[-4000:]}\nstderr:\n{result.stderr[-8000:]}"
        )
    return result


def check(runtime: Path, *, allow_candidate: bool = False) -> dict:
    manifest_path = runtime / "runtime-manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    checks: dict[str, dict] = {}

    expected_status = {"candidate", "validated"} if allow_candidate else {"validated"}
    checks["manifest_status"] = {
        "passed": manifest.get("status") in expected_status,
        "actual": manifest.get("status"),
    }
    bitmap_adapter = runtime / "web" / "scratch-svg-renderer.js"
    checks["bitmap_adapter_bundle"] = {
        "passed": bitmap_adapter.is_file() and bitmap_adapter.stat().st_size > 1000,
        "actual_bytes": bitmap_adapter.stat().st_size if bitmap_adapter.is_file() else 0,
    }
    versions = manifest.get("versions", {})
    for name in ("scratch_commit", "scratch_version", "node", "playwright_core"):
        checks[f"version_{name}"] = {
            "passed": bool(versions.get(name)),
            "actual": versions.get(name),
        }

    inventory = manifest.get("files", {})
    for relative, expected in sorted(inventory.items()):
        path = runtime / relative
        actual = _sha256(path) if path.is_file() else None
        checks[f"sha256:{relative}"] = {
            "passed": actual == expected,
            "expected": expected,
            "actual": actual,
        }

    with tempfile.TemporaryDirectory(prefix="task3019-probe-") as temporary:
        root = Path(temporary)
        output = root / "smoke.mp4"
        render = _run(
            [
                "node",
                str(runtime / "render_project.mjs"),
                "--project",
                str(runtime / "smoke.sb3"),
                "--output",
                str(output),
                "--duration",
                "2.8",
                "--width",
                "480",
                "--height",
                "360",
                "--fps",
                "30",
            ]
        )
        checks["renderer_exit"] = {
            "passed": output.is_file() and output.stat().st_size > 1000,
            "stdout": render.stdout.strip()[-1000:],
        }
        metadata = json.loads(
            _run(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-select_streams",
                    "v:0",
                    "-show_entries",
                    "stream=width,height,avg_frame_rate:format=duration",
                    "-of",
                    "json",
                    str(output),
                ]
            ).stdout
        )
        stream = metadata["streams"][0]
        duration = float(metadata["format"]["duration"])
        checks["video_geometry"] = {
            "passed": stream.get("width") == 480 and stream.get("height") == 360,
            "actual": [stream.get("width"), stream.get("height")],
        }
        checks["video_timing"] = {
            "passed": stream.get("avg_frame_rate") == "30/1" and 2.6 <= duration <= 3.0,
            "actual": {"fps": stream.get("avg_frame_rate"), "duration": duration},
        }
        frame_hashes = []
        for index, timestamp in enumerate((0.25, 2.25)):
            frame = root / f"frame-{index}.png"
            _run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-ss",
                    str(timestamp),
                    "-i",
                    str(output),
                    "-frames:v",
                    "1",
                    "-y",
                    str(frame),
                ]
            )
            frame_hashes.append(_sha256(frame))
        checks["scratch_motion"] = {
            "passed": frame_hashes[0] != frame_hashes[1],
            "frame_sha256": frame_hashes,
        }

    failed = sorted(name for name, value in checks.items() if not value["passed"])
    return {
        "overall": not failed,
        "runtime": str(runtime),
        "versions": versions,
        "checks": checks,
        "failed": failed,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", type=Path, default=Path("/opt/osworld/task_3_019"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--allow-candidate", action="store_true")
    args = parser.parse_args()
    result = check(args.runtime, allow_candidate=args.allow_candidate)
    args.output.write_text(
        json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(json.dumps({"overall": result["overall"], "failed": result["failed"]}))
    return 0 if result["overall"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
