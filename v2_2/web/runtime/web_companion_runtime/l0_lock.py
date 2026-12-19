"""Fail-closed L0 lockfile validator and Docker daemon.json helper for Web Companion v1."""

from __future__ import annotations

import argparse
from collections.abc import Mapping, Sequence
import json
from pathlib import Path
import re
import sys
from typing import Any

_DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_TAG_BAD_RE = re.compile(r"(^|:)latest$")


def normalize_l0_lock(raw: Mapping[str, Any]) -> dict[str, Any]:
    """Validate and normalize base-images.lock.json.

    Accepts `images` either as a list of image objects or a mapping keyed by name.
    Rejects missing/malformed digests, non-linux/amd64 platforms, `:latest` tags,
    and empty or malformed `diff_ids`.
    """
    if not isinstance(raw, Mapping):
        raise ValueError("base-images lockfile must be a JSON object")

    default_registry = str(raw.get("registry") or "").strip().rstrip("/")
    raw_images = raw.get("images")
    if isinstance(raw_images, Mapping):
        entries_in: list[dict[str, Any]] = []
        for name, item in raw_images.items():
            if not isinstance(item, Mapping):
                raise ValueError(f"image entry {name!r} must be a JSON object")
            merged = dict(item)
            merged.setdefault("name", str(name))
            entries_in.append(merged)
    elif isinstance(raw_images, list):
        entries_in = [dict(x) for x in raw_images if isinstance(x, Mapping)]
        if len(entries_in) != len(raw_images):
            raise ValueError("every element in `images` must be a JSON object")
    else:
        raise ValueError("lockfile `images` must be a non-empty list or object")

    if not entries_in:
        raise ValueError("lockfile `images` must not be empty")

    normalized: list[dict[str, Any]] = []
    seen_names: set[str] = set()
    for idx, entry in enumerate(entries_in):
        name = str(entry.get("name") or "").strip()
        if not name:
            raise ValueError(f"images[{idx}] missing non-empty `name`")
        if name in seen_names:
            raise ValueError(f"duplicate image name in lockfile: {name!r}")
        seen_names.add(name)

        repo = str(entry.get("repository") or "").strip().lstrip("/")
        if not repo or "@" in repo:
            raise ValueError(f"{name}: invalid `repository`: {repo!r}")

        digest = str(entry.get("digest") or "").strip()
        if not _DIGEST_RE.match(digest):
            raise ValueError(
                f"{name}: `digest` must match sha256:<64hex>, got {digest!r}"
            )

        platform = str(entry.get("platform") or "linux/amd64").strip()
        if platform != "linux/amd64":
            raise ValueError(
                f"{name}: only single-arch platform 'linux/amd64' is supported, got {platform!r}"
            )

        diff_ids_raw = entry.get("diff_ids")
        if not isinstance(diff_ids_raw, list) or not diff_ids_raw:
            raise ValueError(f"{name}: `diff_ids` must be a non-empty list of digests")
        diff_ids: list[str] = []
        for d_idx, layer_digest in enumerate(diff_ids_raw):
            val = str(layer_digest or "").strip()
            if not _DIGEST_RE.match(val):
                raise ValueError(
                    f"{name}: diff_ids[{d_idx}] invalid sha256 digest: {val!r}"
                )
            diff_ids.append(val)

        tag = str(entry.get("tag") or "").strip()
        if tag and _TAG_BAD_RE.search(f":{tag}"):
            raise ValueError(f"{name}: floating `:latest` tag is forbidden")

        config_id = str(entry.get("config_id") or "").strip()
        if config_id and not _DIGEST_RE.match(config_id):
            raise ValueError(
                f"{name}: `config_id` must match sha256:<64hex>, got {config_id!r}"
            )

        entry_registry = (
            str(entry.get("registry") or default_registry).strip().rstrip("/")
        )
        canonical_tags_raw = entry.get("canonical_tags") or []
        if not isinstance(canonical_tags_raw, list):
            raise ValueError(f"{name}: `canonical_tags` must be a list")
        canonical_tags: list[str] = []
        for ctag in canonical_tags_raw:
            t_str = str(ctag or "").strip()
            if not t_str:
                continue
            if _TAG_BAD_RE.search(t_str):
                raise ValueError(
                    f"{name}: floating `:latest` canonical_tag forbidden: {t_str!r}"
                )
            if t_str not in canonical_tags:
                canonical_tags.append(t_str)
        if tag:
            repo_tag = f"{repo}:{tag}"
            if repo_tag not in canonical_tags:
                canonical_tags.append(repo_tag)

        normalized.append(
            {
                "name": name,
                "registry": entry_registry,
                "repository": repo,
                "tag": tag,
                "digest": digest,
                "config_id": config_id,
                "platform": platform,
                "diff_ids": diff_ids,
                "canonical_tags": canonical_tags,
            }
        )

    return {
        "schema_version": int(raw.get("schema_version") or 1),
        "registry": default_registry,
        "images": normalized,
    }


def resolve_pull_ref(entry: Mapping[str, Any], registry_override: str = "") -> str:
    """Build immutable pull reference `<registry>/<repository>@<digest>`."""
    reg = (registry_override or str(entry.get("registry") or "")).strip().rstrip("/")
    repo = str(entry["repository"]).strip().lstrip("/")
    digest = str(entry["digest"]).strip()
    if reg:
        # Avoid double-prefixing if repository already starts with `<reg>/`.
        if repo.startswith(f"{reg}/"):
            return f"{repo}@{digest}"
        return f"{reg}/{repo}@{digest}"
    return f"{repo}@{digest}"


def verify_inspected_image(
    entry: Mapping[str, Any],
    inspect_obj: Mapping[str, Any],
) -> tuple[bool, str]:
    """Fail closed if an inspected Docker image drifts in arch, OS, or RootFS diff_ids."""
    name = str(entry["name"])
    os_name = str(inspect_obj.get("Os") or "")
    arch = str(inspect_obj.get("Architecture") or "")
    if os_name != "linux" or arch != "amd64":
        return False, f"{name}: expected linux/amd64, got {os_name}/{arch}"

    actual_layers = list(((inspect_obj.get("RootFS") or {}).get("Layers")) or [])
    expected_layers = list(entry["diff_ids"])
    if actual_layers != expected_layers:
        return (
            False,
            f"{name}: RootFS.Layers diff_ids mismatch (got {len(actual_layers)} layers, expected {len(expected_layers)}): "
            f"actual={actual_layers!r} != expected={expected_layers!r}",
        )

    expected_digest = str(entry["digest"])
    repo_digests = [str(d) for d in (inspect_obj.get("RepoDigests") or [])]
    image_id = str(inspect_obj.get("Id") or "")
    digest_matched = (image_id == expected_digest) or any(
        d.endswith(f"@{expected_digest}") for d in repo_digests
    )
    if not digest_matched:
        return (
            False,
            f"{name}: digest {expected_digest} not found in Id={image_id!r} or RepoDigests={repo_digests!r}",
        )

    expected_config_id = str(entry.get("config_id") or "")
    if expected_config_id:
        observed_config_id = extract_config_id(inspect_obj)
        if observed_config_id and observed_config_id != expected_config_id:
            return (
                False,
                f"{name}: config_id mismatch (got {observed_config_id!r}, expected {expected_config_id!r})",
            )

    return True, f"{name}: linux/amd64 digest + {len(actual_layers)} diff_ids verified"


def extract_config_id(inspect_obj: Mapping[str, Any]) -> str:
    """Extract OCI config digest from docker image inspect metadata when exposed."""
    desc = inspect_obj.get("Descriptor")
    if isinstance(desc, Mapping):
        ann = desc.get("annotations")
        if isinstance(ann, Mapping):
            cfg = str(ann.get("config.digest") or "").strip()
            if _DIGEST_RE.match(cfg):
                return cfg
    return ""


def merge_daemon_json(
    existing: Mapping[str, Any] | None,
    required: Mapping[str, Any],
) -> dict[str, Any]:
    """Merge Docker 29 daemon settings while preserving containerd-snapshotter."""
    merged: dict[str, Any] = dict(existing or {})
    if "features" in required:
        features = dict(merged.get("features") or {})
        features.update(required["features"])
        merged["features"] = features
        if (
            features.get("containerd-snapshotter") is True
            and merged.get("storage-driver") == "overlay2"
        ):
            merged.pop("storage-driver", None)
    if "storage-driver" in required:
        merged["storage-driver"] = required["storage-driver"]
    merged["log-driver"] = required["log-driver"]
    log_opts = dict(merged.get("log-opts") or {})
    log_opts.update(required["log-opts"])
    merged["log-opts"] = log_opts

    registries: list[str] = []
    for value in [
        *(merged.get("insecure-registries") or []),
        *(required.get("insecure-registries") or []),
    ]:
        if isinstance(value, str) and value not in registries:
            registries.append(value)
    merged["insecure-registries"] = registries
    return merged


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_val = sub.add_parser("validate-lock")
    p_val.add_argument("--lockfile", type=Path, required=True)

    p_daemon = sub.add_parser("write-daemon-json")
    p_daemon.add_argument("--docker-config", type=Path, required=True)
    p_daemon.add_argument("--target", type=Path, required=True)

    args = parser.parse_args(argv)

    if args.cmd == "validate-lock":
        raw = json.loads(args.lockfile.read_text(encoding="utf-8"))
        norm = normalize_l0_lock(raw)
        print(json.dumps(norm, indent=2))
        return 0

    if args.cmd == "write-daemon-json":
        cfg = json.loads(args.docker_config.read_text(encoding="utf-8"))
        existing: dict[str, Any] = {}
        if args.target.exists():
            text = args.target.read_text(encoding="utf-8").strip()
            if text:
                loaded = json.loads(text)
                if not isinstance(loaded, dict):
                    raise ValueError(f"{args.target} must contain a JSON object")
                existing = loaded
        merged = merge_daemon_json(existing, cfg["daemon_json"])
        args.target.parent.mkdir(parents=True, exist_ok=True)
        args.target.write_text(
            json.dumps(merged, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
