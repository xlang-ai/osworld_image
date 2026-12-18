"""Create a tiny native Scratch 3 project for Task 3-019 runtime probes."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import zipfile


def _asset(svg: str) -> tuple[str, bytes]:
    data = svg.encode("utf-8")
    return (
        hashlib.md5(data).hexdigest() + ".svg",
        data,
    )  # noqa: S324 - Scratch asset naming.


def build(path: Path) -> None:
    backdrop_name, backdrop = _asset(
        '<svg xmlns="http://www.w3.org/2000/svg" width="480" height="360" '
        'viewBox="0 0 480 360"><rect width="480" height="360" fill="#16213e"/></svg>'
    )
    sprite_name, sprite = _asset(
        '<svg xmlns="http://www.w3.org/2000/svg" width="60" height="60" '
        'viewBox="0 0 60 60"><circle cx="30" cy="30" r="28" fill="#ff9f1c"/></svg>'
    )
    stage = {
        "isStage": True,
        "name": "Stage",
        "variables": {},
        "lists": {},
        "broadcasts": {},
        "blocks": {},
        "comments": {},
        "currentCostume": 0,
        "costumes": [
            {
                "assetId": backdrop_name[:-4],
                "name": "backdrop",
                "md5ext": backdrop_name,
                "dataFormat": "svg",
                "rotationCenterX": 240,
                "rotationCenterY": 180,
            }
        ],
        "sounds": [],
        "volume": 100,
        "layerOrder": 0,
        "tempo": 60,
        "videoTransparency": 50,
        "videoState": "off",
        "textToSpeechLanguage": None,
    }
    sprite_target = {
        "isStage": False,
        "name": "Probe",
        "variables": {},
        "lists": {},
        "broadcasts": {},
        "blocks": {
            "flag": {
                "opcode": "event_whenflagclicked",
                "next": "goto",
                "parent": None,
                "inputs": {},
                "fields": {},
                "shadow": False,
                "topLevel": True,
                "x": 30,
                "y": 30,
            },
            "goto": {
                "opcode": "motion_gotoxy",
                "next": "glide",
                "parent": "flag",
                "inputs": {"X": [1, [4, "-180"]], "Y": [1, [4, "0"]]},
                "fields": {},
                "shadow": False,
                "topLevel": False,
            },
            "glide": {
                "opcode": "motion_glidesecstoxy",
                "next": None,
                "parent": "goto",
                "inputs": {
                    "SECS": [1, [4, "2"]],
                    "X": [1, [4, "180"]],
                    "Y": [1, [4, "0"]],
                },
                "fields": {},
                "shadow": False,
                "topLevel": False,
            },
        },
        "comments": {},
        "currentCostume": 0,
        "costumes": [
            {
                "assetId": sprite_name[:-4],
                "name": "orb",
                "bitmapResolution": 1,
                "md5ext": sprite_name,
                "dataFormat": "svg",
                "rotationCenterX": 30,
                "rotationCenterY": 30,
            }
        ],
        "sounds": [],
        "volume": 100,
        "layerOrder": 1,
        "visible": True,
        "x": 0,
        "y": 0,
        "size": 100,
        "direction": 90,
        "draggable": False,
        "rotationStyle": "all around",
    }
    project = {
        "targets": [stage, sprite_target],
        "monitors": [],
        "extensions": [],
        "meta": {"semver": "3.0.0", "vm": "15.2.0", "agent": "task-3-019-probe"},
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("project.json", json.dumps(project, separators=(",", ":")))
        archive.writestr(backdrop_name, backdrop)
        archive.writestr(sprite_name, sprite)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    build(args.output)
    print(args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
