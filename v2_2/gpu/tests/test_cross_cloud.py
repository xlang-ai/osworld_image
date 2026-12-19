"""Offline unit tests for non-AWS / cross-cloud GPU Heavy image building and profiles."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import generic_build
import inputs
import profile_gen


AWS_ONLY_KEYS = {
    "ami_id",
    "base_ami_id",
    "root_snapshot_id",
    "region",
    "private",
    "volume_type",
    "volume_encrypted",
    "delete_root_volume_on_termination",
    "instance_type",
}


def _fake_measured() -> dict:
    receipts = {
        "offline-desktop-runtime.json": {
            "path": "/opt/osworld/offline-desktop-runtime.json",
            "sha256": "a" * 64,
            "data": {"status": "ok"},
        },
        "workplace-runtime.json": {
            "path": "/opt/osworld/workplace-runtime.json",
            "sha256": "b" * 64,
            "data": {"image_id": "sha256:newid"},
        },
        "speeddreams-runtime.json": {
            "path": "/opt/osworld/speeddreams-runtime.json",
            "sha256": "c" * 64,
            "data": {"version": "2.4.2", "virtualgl_version": "3.1.5"},
        },
        "speeddreams-official-race-v1.json": {
            "path": "/opt/osworld/speeddreams-official-race-v1.json",
            "sha256": "d" * 64,
            "data": {"version": "v1", "module_sha256": {"lib.so": "e" * 64}},
        },
        "code-aster-runtime.json": {
            "path": "/opt/osworld/code-aster-runtime.json",
            "sha256": "f" * 64,
            "data": {
                "version": "18.1.17",
                "install_root": "/opt/osworld/code-aster-18",
            },
        },
        "opencourant-runtime.json": {
            "path": "/opt/osworld/opencourant-runtime.json",
            "sha256": "1" * 64,
            "data": {
                "version": "2612-open_reader",
                "install_root": "/opt/osworld/opencourant",
            },
        },
        "cadquery-runtime.json": {
            "path": "/opt/osworld/cadquery-runtime.json",
            "sha256": "2" * 64,
            "data": {"version": "2.5.2", "launcher": "/usr/local/bin/cadquery-python"},
        },
        "biopharma-runtime.json": {
            "path": "/opt/osworld/biopharma-runtime.json",
            "sha256": "3" * 64,
            "data": {"coot": "1.3.5"},
        },
        "cascade-runtime.json": {
            "path": "/opt/osworld/cascade-runtime.json",
            "sha256": "4" * 64,
            "data": {"ok": True},
        },
    }
    return {
        "receipts": receipts,
        "dreamsim_manifest_sha256": "5" * 64,
        "server_main_sha256": "6" * 64,
        "docker_daemon_json_sha256": "7" * 64,
        "blender_version": "Blender 5.0.1",
        "node_version": "22.16.0",
        "bubblewrap_version": "bubblewrap 0.6.1",
        "nvidia_driver_version": "595.58.03",
        "disk_total_gib": 300.0,
        "disk_used_gib": 185.0,
        "disk_avail_gib": 115.0,
        "has_isaac6": True,
        "has_slicer": True,
        "has_cad_eval": True,
        "has_biopharma": True,
        "has_openfe": True,
    }


def test_generic_profile_has_zero_aws_fields():
    profile = profile_gen.build_profile(_fake_measured(), cloud="generic")
    assert AWS_ONLY_KEYS.isdisjoint(profile.keys())
    assert "ami-01017272139e01feb" not in str(profile)
    assert profile["desktop_edition"] == "heavy"
    assert profile["volume_gib"] == 300
    assert profile["open_source_fea"] is True
    assert profile["code_aster_version"] == "18.1.17"
    assert profile["opencourant_version"] == "2612-open_reader"
    assert profile["cadquery_version"] == "2.5.2"
    assert profile["slicer_version"] == "5.6.2"
    assert profile["isaac_sim_version"] == "6.0.1"

    checked_in = json.loads((ROOT / "profiles/generic_heavy.json").read_text())
    assert AWS_ONLY_KEYS.isdisjoint(checked_in.keys())
    assert checked_in["desktop_edition"] == "heavy"
    assert checked_in["volume_gib"] == 300
    assert checked_in["node_version"] == "22.16.0"
    assert checked_in["slicer_version"] == "5.6.2"


def test_aws_heavy_profile_includes_aws_and_heavy_fields():
    profile = profile_gen.build_profile(
        _fake_measured(),
        cloud="aws",
        ami_id="ami-0123456789abcdef0",
        root_snapshot_id="snap-0123456789abcdef0",
        encrypted=False,
    )
    assert profile["ami_id"] == "ami-0123456789abcdef0"
    assert profile["root_snapshot_id"] == "snap-0123456789abcdef0"
    assert profile["volume_encrypted"] is False
    assert profile["volume_gib"] == 300
    assert profile["node_version"] == "22.16.0"
    assert profile["slicer_version"] == "5.6.2"
    assert profile["isaac_sim_version"] == "6.0.1"
    assert (
        profile["biopharma_eval_python"]
        == "/opt/osworld/eval-venvs/biopharma/bin/python"
    )
    assert profile["openfe_python"] == "/opt/osworld/eval-venvs/openfe/bin/python"


def test_hf_asset_repo_override(monkeypatch):
    monkeypatch.delenv("OSWORLD_HF_ASSET_REPO", raising=False)
    monkeypatch.delenv("HF_ENDPOINT", raising=False)
    default_resolved = inputs.pins()
    hf_urls = [
        url
        for url, _, _ in default_resolved.values()
        if "huggingface.co/datasets/" in url
    ]
    assert len(hf_urls) == 18
    assert all(
        url.startswith(
            "https://huggingface.co/datasets/xlangai/osworld_v2_2_assets_gated/resolve/6dd7281a1b4ddbe2bfda85863aa1826ebd39393a/shared/image_builder/"
        )
        for url in hf_urls
    )

    monkeypatch.setenv("OSWORLD_HF_ASSET_REPO", "public-org/osworld-v22-assets")
    monkeypatch.setenv("HF_ENDPOINT", "https://mirror.example.org")
    resolved = inputs.pins()
    assert any(
        url.startswith(
            "https://mirror.example.org/datasets/public-org/osworld-v22-assets/"
        )
        for url, _, _ in resolved.values()
    )
    assert not any(
        "xlangai/osworld_v2_2_assets_gated" in url for url, _, _ in resolved.values()
    )


def test_stage_local_cache_verifies_sha_and_rejects_tampered(tmp_path, monkeypatch):
    payload = b"verified-archive-bytes"
    digest = hashlib.sha256(payload).hexdigest()
    monkeypatch.setattr(
        generic_build,
        "pins",
        lambda: {
            "good.tar.gz": (
                "https://example.invalid/good.tar.gz",
                digest,
                len(payload),
            ),
            "bad.tar.gz": (
                "https://example.invalid/bad.tar.gz",
                "0" * 64,
                len(payload),
            ),
        },
    )
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / "good.tar.gz").write_bytes(payload)
    (cache / "bad.tar.gz").write_bytes(payload)
    target = tmp_path / "staged"
    cached = generic_build._stage_local_cache(cache, target)
    assert cached == {"good.tar.gz"}
    assert (target / "good.tar.gz").read_bytes() == payload
    assert not (target / "bad.tar.gz").exists()


def test_qemu_packer_template_and_aws_encryption_hygiene():
    aws_hcl = (ROOT / "packer/aws.pkr.hcl").read_text()
    assert "encrypt_boot" not in aws_hcl
    assert 'variable "encrypt_volume"' in aws_hcl
    assert "expect_disconnect = true" in aws_hcl

    qemu_hcl = (ROOT / "packer_qemu/qemu.pkr.hcl").read_text()
    assert 'source "qemu" "desktop"' in qemu_hcl
    assert "target_cloud=qemu" in qemu_hcl
    assert "qcow2" in qemu_hcl
    assert "osworld-v22-heavy.qcow2" in qemu_hcl

    seal_sh = (ROOT / "guest/seal.sh").read_text()
    assert "/home/ubuntu/.ssh/authorized_keys" in seal_sh
    assert "/root/.aws" in seal_sh
    assert "/home/user/.codex/auth.json" in seal_sh

    expand_sh = (ROOT / "guest/expand.sh").read_text()
    assert 'cloud="${2:-aws}"' in expand_sh
    subprocess.run(["bash", "-n", str(ROOT / "guest/expand.sh")], check=True)
    subprocess.run(["bash", "-n", str(ROOT / "guest/seal.sh")], check=True)
