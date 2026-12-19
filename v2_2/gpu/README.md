# OSWorld v2.2 GPU Heavy Image Builder

Self-contained builder for the **OSWorld v2.2 GPU Heavy** (`300 GiB`) desktop
image, built from scratch on top of the public OSWorld v2.1 Ubuntu 22.04 desktop
(`ami-01017272139e01feb` on AWS `us-east-1`, or any Ubuntu 22.04 OSWorld v2.1
VM/qcow2 on non-AWS clouds).

> **External teams & agents**: See [`EXTERNAL_BUILD_GUIDE.md`](EXTERNAL_BUILD_GUIDE.md) for a concise, environment-agnostic build and task-free verification guide.

This directory keeps zero duplicated copies of `OSWorld-dev` files: `inputs.py`
reads the 116 shared provisioning scripts/configs from the repo root, overlays
the 9 gated Hugging Face manifest overrides in `manifests/`, verifies all 125
entries against `sources.sha256` before every build, and ships `standalone.py`
to export a self-contained copy (with `runtime/` bundled and overlaid) for
external repositories such as `xlang-ai/osworld_image`.

## What Is Included

- **Cross-family GPU & CPU bootability**: NVIDIA `nvidia-driver-595-open`
  (Turing T4, Ampere A10G/A100, Ada L4/L40S, Hopper H100), `mesa-vulkan-drivers`
  lavapipe fallback on CPU-only hosts, PCI `0x10de` `ExecCondition` drop-in for
  `nvidia-persistenced`, masked `gpu-manager.service`, dummy Xorg driver, and
  cross-family Netplan DHCP (`match: name: "e*"`, `systemd-networkd-wait-online --any --timeout=15`).
- **Heavy GPU & scientific runtimes**: Isaac Sim `6.0.1` + IsaacLab, G1 Isaac
  runtime, Cascade & Microduck (PyTorch CUDA + MuJoCo EGL), Biopharma & OpenFE
  (OpenMM CUDA + Coot `1.3.5`), Racecar (FreeCAD/ParaView/wind-tunnel).
- **Pure-OSS CAD/CAE & desktop runtimes**: Blender `5.0.1` + Bonsai `0.9.0`,
  FreeCAD `1.1.4`, Code_Aster `18.1.17`, OpenCourant `2612`, CadQuery `2.5.2` +
  OCP `8.0.1.1`, OpenFOAM `2512`, KiCad `10.0.7`, Speed Dreams `2.4.2`,
  FlightGear `2024.1.7`, Godot `4.7.2`, JaamSim `2026-08`, OBS, Luanti,
  MuseScore `4.7.5`, DreamSim, KNOSSOS, Docker/Workplace/Meeting/FUXA.
- **Full OSWorld v2.1 & CPU compatibility**: Node `v22.16.0`, `libnss3-tools`
  (`certutil`), Orca accessibility, GTK file picker portal, 3D Slicer `5.6.2`,
  and pinned Shotcut revision `2364`.

## Prerequisites

- **Controller tools**: Python 3.11+, GNU Make, OpenSSH, Packer `>= 1.10.0`,
  Ansible (`python3 -m pip install -r requirements.txt`).
- **Hugging Face access**: Controller login (`hf auth login` or `HF_TOKEN`) with
  read access to `xlangai/osworld_v2_2_assets_gated` (22 pinned archives at
  commit `6dd7281a1b4ddbe2bfda85863aa1826ebd39393a`). The token never leaves the
  controller: `build.py` resolves short-lived signed CDN redirects and strips
  `HF_TOKEN` before launching Packer.
- **NVIDIA Omniverse EULA**: The Isaac Sim provisioning scripts set
  `OMNI_KIT_ACCEPT_EULA=YES`. Only build if you accept the NVIDIA Omniverse
  License Agreement.

## Quick Verification (Offline + Live HF Pins)

```sh
python3 -m pip install -r requirements.txt
make init
make test
make check
```

`make check` verifies all 125 SHA-256 locks in `sources.sha256` (116 repo inputs
plus 9 gated manifest overrides), resolves all 22 authenticated Hugging Face
redirects (`Authenticated downloads: 22`), validates `packer/aws.pkr.hcl`, and
syntax-checks `ansible/desktop.yml` without launching any cloud instance.

## AWS Build & Parallel Cold Verification

Export AWS credentials via the standard AWS SDK chain, plus:

```sh
export AWS_SUBNET_ID=subnet-...       # Public subnet in target region
export BUILDER_CIDR=203.0.113.10/32   # Single controller IPv4 /32
export OSWORLD_SSH_PASSWORD=...       # Base v2.1 desktop password
```

Optional overrides:

- `PKR_VAR_region` (default `us-east-1`)
- `PKR_VAR_source_ami` (default `ami-01017272139e01feb`)
- `PKR_VAR_encrypt_volume` (default `false` for public/cross-account distribution; set `true` for encrypted private snapshots)
- `PKR_VAR_instance_type` (builder default `g5.2xlarge`)
- `PKR_VAR_gpu_cold_instance_type` (GPU cold-verify default `g6.2xlarge`)
- `PKR_VAR_cpu_instance_type` (CPU cold-verify default `m6i.4xlarge`)

Run the build and dual parallel zero-egress cold verification:

```sh
make aws-heavy          # Builds AMI, then verifies GPU + CPU clones in parallel
make verify-heavy       # Re-run parallel GPU + CPU cold verification on manifest-heavy.json
make verify-heavy-cpu   # Re-run CPU-only cold verification on manifest-heavy.json
```

`cold.py` launches both a cross-family GPU clone (`g6.2xlarge`) and a pure-CPU
clone (`m6i.4xlarge`) **in parallel** with IMDS disabled and all egress revoked,
writing `cold-heavy.json` and `cold-heavy-cpu.json` and always terminating both
instances and deleting their temporary security groups in `finally`.

## Non-AWS Builds (GCP / Azure / Alibaba / KVM / QEMU)

Provision any SSH-reachable Ubuntu 22.04 GPU VM without AWS or Packer:

```sh
make generic-heavy GENERIC_ARGS="--host 10.0.1.50 --user user --key ~/.ssh/id_ed25519 --profile-out profiles/my_heavy.json"
```

Useful options for `generic_build.py`:

- `--local-cache-dir /path/to/cache`: pre-stage locally cached, SHA-256-verified archives
- `OSWORLD_HF_ASSET_REPO` / `HF_ENDPOINT`: point to a private mirror or alternate HF endpoint
- `--skip-expand` / `--skip-seal`: customize partition handling or inspect before sealing
- `packer_qemu/qemu.pkr.hcl`: build a portable `osworld-v22-heavy.qcow2` from a local v2.1 qcow2 base
- `profiles/generic_heavy.json`: cloud-agnostic reference capability profile (zero AWS keys); generate fresh measured profiles with `profile_gen.py`

## Standalone Export (for `xlang-ai/osworld_image`)

To export a self-contained directory (with `runtime/` bundled, the 9 gated
manifests overlaid, and `sources.sha256` locked to `runtime/`):

```sh
python3 standalone.py /path/to/export/v2_2/gpu
```
