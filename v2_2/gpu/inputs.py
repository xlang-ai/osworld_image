"""Stage SHA-256-locked repo inputs + gated manifest overrides and verify pinned assets."""

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import yaml

ROOT = Path(__file__).resolve().parent
MANIFESTS = ROOT / "manifests"
EDITION = ROOT / "edition.py"
REPO = ROOT / "runtime" if (ROOT / "runtime").is_dir() else ROOT.parents[2]
COMMON = (
    "animation cad speech splat knossos meeting musescore obs "
    "computer_use task2082 luanti dreamsim base41"
).split()
HEAVY = "g1_isaac51 cascade microduck openfe biopharma racecar".split()
EXTRA = (
    "codex_vm osworld_boot portal_filechooser task_3019_scratch "
    "desktop_offline_deps base40_creator_and_flightgear"
).split()
_PRIVATE_TMP_REF = re.compile(r"(-r\s+)/private/tmp/\S+/([^/\s]+\.in)")


def manifest_overrides():
    if not MANIFESTS.is_dir():
        return []
    return sorted(
        path.relative_to(MANIFESTS).as_posix()
        for path in MANIFESTS.rglob("*")
        if path.is_file() and "__pycache__" not in path.parts
    )


def _walk_repo(rel):
    target = REPO / rel
    if target.is_file():
        return [rel]
    if not target.is_dir():
        return []
    return [
        path.relative_to(REPO).as_posix()
        for path in target.rglob("*")
        if path.is_file() and "__pycache__" not in path.parts
    ]


def repo_sources():
    overridden = {f"scripts/tools/{rel}" for rel in manifest_overrides()}
    entries = set()
    for rel in [
        "agents/runtime/server",
        "dev_tasks/task_3_016/dreamsim_metric.py",
        "dev_tasks/task_3_016/eval_runtime.py",
        "dev_tasks/task_3_016/requirements-eval.txt",
        "dev_tasks/task_3_067/native",
        "scripts/tools/base40_runtime",
        "scripts/tools/cfturbo_runtime/openfoam2512",
        "scripts/tools/cfturbo_runtime/packages.txt",
        "scripts/tools/check_task_3019_runtime.py",
        "scripts/tools/make_task_3019_smoke.py",
        "scripts/tools/offline_desktop_runtime",
        "scripts/tools/provision_robot_engineering_runtime.py",
        "scripts/tools/provision_speeddreams_runtime.py",
        "scripts/tools/robot_engineering_runtime",
        "scripts/tools/speeddreams-content-lock.json",
        "scripts/tools/task_3019_render_project.mjs",
        "scripts/tools/task_3019_renderer.html",
        "scripts/tools/verify_desktop_offline_matrix.py",
    ]:
        entries.update(_walk_repo(rel))
    for name in COMMON + HEAVY:
        entries.update(_walk_repo(f"scripts/tools/provision_{name}_runtime.sh"))
        entries.update(_walk_repo(f"scripts/tools/{name}_runtime"))
    for name in EXTRA:
        entries.update(_walk_repo(f"scripts/tools/provision_{name}.sh"))
    entries -= {
        "agents/runtime/server/mac_launch.py",
        "agents/runtime/server/mac_runtime.py",
    }
    return sorted(entries - overridden)


def sources():
    return sorted(repo_sources() + [f"manifests/{rel}" for rel in manifest_overrides()])


def resolve_source(name):
    if name.startswith("manifests/"):
        return ROOT / name
    return REPO / name


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def lock():
    return "".join(f"{digest(resolve_source(name))}  {name}\n" for name in sources())


def scrub_obs_requirements(tree):
    obs_dir = tree / "scripts/tools/obs_runtime"
    for req in sorted(obs_dir.glob("requirements-*.txt")):
        req.write_text(_PRIVATE_TMP_REF.sub(r"\1\2", req.read_text()))


def stage(dest):
    if not (ROOT / "sources.sha256").read_text().strip():
        raise ValueError("Empty lock")
    if dest.exists():
        raise ValueError("Use a new destination")
    for line in (ROOT / "sources.sha256").read_text().splitlines():
        sha, name = line.split("  ", 1)
        src = resolve_source(name)
        if (
            Path(name).is_absolute()
            or ".." in Path(name).parts
            or not src.is_file()
            or src.is_symlink()
            or digest(src) != sha
        ):
            raise ValueError(f"Unreviewed source {name}")
        if name.startswith("manifests/"):
            out = dest / "scripts/tools" / name.removeprefix("manifests/")
        else:
            out = dest / name
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, out)
    shutil.copyfile(EDITION, dest / "edition.py")
    shutil.copytree(
        ROOT / "guest", dest / "guest", ignore=shutil.ignore_patterns("__pycache__")
    )
    scrub_obs_requirements(dest)
    for script in [
        "base41_runtime",
        "desktop_offline_deps",
        "base40_creator_and_flightgear",
    ]:
        p = dest / f"scripts/tools/provision_{script}.sh"
        s, n = re.subn(
            r"--min-free-gib 65(?:\.0)?\)",
            r'--min-free-gib "${V22_MIN_FREE_GIB:-65}")',
            p.read_text(),
        )
        if n != 1:
            raise ValueError(script)
        p.write_text(s)

    # Guard empty offline_images.bundles in rental-manifest.json (obsolete pre-#687
    # rental Docker bundles removed to save 2.04 GiB download / ~5 GiB AMI disk).
    b41 = dest / "scripts/tools/provision_base41_runtime.sh"
    b41.write_text(
        b41.read_text().replace(
            'for bundle_name in "${RENTAL_BUNDLES[@]}"; do\n',
            'for bundle_name in "${RENTAL_BUNDLES[@]}"; do\n  [ -n "$bundle_name" ] || continue\n',
        )
    )
    obs = dest / "scripts/tools/provision_obs_runtime.sh"
    script = obs.read_text()
    start = script.index(
        'flatpak update -y --noninteractive --system --commit="$APP_COMMIT"'
    )
    end = script.index('test "$(flatpak info --system --show-commit "$APP")"', start)
    obs.write_text(
        script[:start]
        + 'bash /var/tmp/v22/guest/obs-pin.sh "$SPEC/obs.json"\n'
        + script[end:]
    )
    # Accept any working NVIDIA GPU (L4, A10G, L40S, A6000, RTX 4090, etc.);
    # the mandatory 100-step Isaac Sim physics smoke test verifies real capability.
    p = dest / "scripts/tools/provision_g1_isaac51_runtime.sh"
    p.write_text(
        p.read_text().replace(
            'grep -qx "$(spec runtime.json expected_gpu)"',
            "grep -q .",
        )
    )
    # Kit creates an additional per-user cache on first launch.
    p.write_text(
        p.read_text()
        .replace(
            "OMNI_HOME=/home/user/.nvidia-omniverse",
            "OV_CACHE=/home/user/.cache/ov\n"
            '[ ! -e "$OV_CACHE" ] || mv "$OV_CACHE" "$BUILD/ov-cache"\n'
            "OMNI_HOME=/home/user/.nvidia-omniverse",
        )
        .replace(
            'rm -rf "$OMNI_HOME"',
            'rm -rf "$OV_CACHE"\n'
            '[ ! -e "$BUILD/ov-cache" ] || mv "$BUILD/ov-cache" "$OV_CACHE"\n'
            'rm -rf "$OMNI_HOME"',
        )
    )
    # Flathub removed the Coot 1.3.4 commit. Pin the signed 1.3.5 build.
    p = dest / "scripts/tools/provision_biopharma_runtime.sh"
    p.write_text(
        p.read_text().replace(
            "COOT_COMMIT=e002089e5def7a05f627daa9649c8f93c5bc4f7ff760c4b227af5c5acbe26e2f",
            "COOT_COMMIT=3f9b588c7c57b4899922c9775205baa49818ab4653da9d231044e56d4f2c9b96",
        )
    )
    # The source build applies both patches, so skip the older binary overlay.
    p = dest / "scripts/tools/provision_base41_runtime.sh"
    s = p.read_text()
    p.write_text(
        s[: s.index("SPEEDDREAMS_ASSETS=")]
        + 'test -s "$SPEEDDREAMS_RECEIPT"\n'
        + s[s.index('echo "=== [2/8]') :]
    )
    p = dest / "scripts/tools/provision_dreamsim_runtime.sh"
    p.write_text(
        p.read_text().replace(
            'python install "$PYTHON_SERIES"', "python install 3.12.14"
        )
    )


def pins():
    def read(name):
        override = MANIFESTS / name
        path = override if override.is_file() else REPO / "scripts/tools" / name
        return json.loads(path.read_text())

    result = {}

    def add(name, meta, item):
        repo = meta["repo_id"]
        override_repo = os.getenv("OSWORLD_HF_ASSET_REPO", "").strip()
        endpoint = os.getenv("HF_ENDPOINT", "https://huggingface.co").rstrip("/")
        if override_repo:
            repo = override_repo
        elif repo.startswith("{{"):
            repo = "xlangai/osworld_v2_2_assets_gated"
        url = f"{endpoint}/datasets/{repo}/resolve/{meta['revision']}/{item['path']}"
        result[name] = (url, item["sha256"], item.get("bytes", item.get("size_bytes")))

    for key in [
        "knossos_runtime/runtime.json",
        "obs_runtime/obs.json",
        "g1_isaac51_runtime/smoke_input.json",
    ]:
        m = read(key)
        m = m.get("frontend", m)
        add(key.split("_")[0], m, m)
    m = read("splat_runtime/apps.json")
    for name, f in m["files"].items():
        add(name, m, dict(f, path=m["path"] + "/" + name))
    r = read("racecar_runtime/runtime.json")
    for name, f in r["archives"].items():
        add("racecar/" + name, r["hf"], f)
    r = read("base41_runtime/rental-manifest.json")
    for m in [
        r["gnome_calls"],
        read("base40_runtime/flightgear-manifest.json"),
        read("base41_runtime/godot-manifest.json"),
        read("base41_runtime/jaamsim-manifest.json"),
    ]:
        for name, f in m["files"].items():
            add("task3085-" + name if name == "runtime.tar.gz" else name, m, f)
    for f in r["offline_images"]["bundles"].values():
        add(Path(f["path"]).name, f, f)
    for m in yaml.safe_load((ROOT / "ansible/solvers.yml").read_text())[
        "p1_solvers"
    ].values():
        for f in [m] + ([m["py310_deps"]] if "py310_deps" in m else []):
            add("p1/" + f["filename"], m, f)
    for f in read("speeddreams-content-lock.json").values():
        result["speed/" + f["filename"]] = (f["url"], f["sha256"], f["size_bytes"])
    return result
