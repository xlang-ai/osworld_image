"""Read the bundled matrix or regenerate it from an explicit task export."""

import argparse
import ast
import csv
import json
import sys
from pathlib import Path

SNAPSHOT = Path(__file__).with_name("matrix.csv")


def hardware(directory):
    for filename in ("task.py", "workflow.py"):
        path = directory / filename
        if not path.is_file():
            continue
        for node in ast.parse(path.read_text()).body:
            if isinstance(node, ast.ClassDef):
                for field in node.body:
                    if isinstance(field, ast.Assign) and any(
                        isinstance(t, ast.Name) and t.id == "hardware"
                        for t in field.targets
                    ):
                        return ast.literal_eval(field.value)
    raise ValueError(f"Missing hardware declaration in {directory}")


def rows(directory=None):
    if directory is None:
        with SNAPSHOT.open(newline="") as file:
            for row in csv.DictReader(file):
                yield (
                    row["finalized_id"],
                    row["dev_id"],
                    row["image_role"],
                    int(row["disk_gib"]),
                    row["candidate"],
                )
        return
    tasks = json.loads((directory / "finalized_tasks_v2.json").read_text())["tasks"]
    for key, task in tasks.items():
        if task.get("finalized") is not True:
            continue
        hw = hardware(directory / key)
        if hw["gpus"] or hw["image_role"] not in ("desktop", "desktop_cpu"):
            continue
        disk = hw["disk_gib"]
        if disk < 60 or 100 < disk < 150:
            raise ValueError(f"Review disk tier for {key}")
        yield (
            task["id"],
            key.removeprefix("task_").replace("_", "-"),
            hw["image_role"],
            disk,
            "cpu-small" if disk <= 100 else "cpu-large",
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--tasks-dir",
        type=Path,
        help="Optional current main task export for refreshing the snapshot",
    )
    args = parser.parse_args()
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(("finalized_id", "dev_id", "image_role", "disk_gib", "candidate"))
    writer.writerows(sorted(rows(args.tasks_dir)))
