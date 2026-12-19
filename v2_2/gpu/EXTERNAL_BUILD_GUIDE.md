# OSWorld v2.2 GPU Heavy Image — External Build & Verification Guide

This guide gives engineers and coding agents everything needed to build and verify the **OSWorld v2.2 GPU Heavy** desktop image on **any infrastructure** (AWS, GCP, Azure, on-prem KVM/VMware, or an internal image pipeline), without requiring access to OSWorld tasks or private internal repos.

## 1. What You Are Building

One `300 GiB` Ubuntu 22.04 (`x86_64`) desktop image (~160 GiB used) built on top of the public **OSWorld v2.1** base image. It contains the NVIDIA graphics driver, desktop/GUI apps, CAD/CAE/CFD suites, simulation engines (Isaac Sim 6.0.1 + Isaac Lab, Isaac 5.1, MuJoCo, FlightGear, Godot, Speed Dreams), scientific/biopharma environments (OpenMM/OpenFE, BioPharma, 3D Slicer 5.6.2), and evaluation Python venvs.

- **Recipe location**: `image_builder/v2_2/gpu/` (or exported standalone via `python3 standalone.py <dest>`).
- **Primary target**: Single-GPU VMs with a graphics/RT-capable NVIDIA GPU (24 GB+ VRAM, e.g. L4, A10G, L40S, RTX A6000, RTX 4090). The same image is also designed to boot cleanly on CPU-only VMs.

## 2. Prerequisites

- **Base OSWorld v2.1 image**:
  - AWS (`us-east-1`): public AMI `ami-01017272139e01feb` (or import the public v2.1 `.qcow2` / `.vmx` from Hugging Face on other clouds).
- **Build host**: Ubuntu 22.04 `x86_64`, `>=300 GiB` root disk, `>=8 vCPU`, `>=32 GiB RAM`, and **any graphics-capable NVIDIA GPU** (no GPU model name restriction; build takes ~1.2–1.5 hours).
- **Runtime assets (22 files, 7.08 GiB)**: Hosted in `xlangai/osworld_v2_2_assets_gated` (`gated=auto`, `shared/image_builder/`). Accept the dataset terms on Hugging Face and export `HF_TOKEN`.
  - For air-gapped or proxy-restricted build environments, pre-download assets on a jump host and pass `--local-cache-dir <dir>` (and optionally `HF_ENDPOINT` for mirrors).
- **EULA**: NVIDIA Isaac Sim provisioning requires accepting NVIDIA's EULA (`OMNI_KIT_ACCEPT_EULA=YES`, set by the installer).

## 3. Build Entrypoints (Adapt Freely to Your Infrastructure)

Run `make check` first to confirm all 22 Hugging Face asset URLs, SHA-256 locks, and templates are valid. Then pick whichever path matches your environment:

| Environment | Recommended Entrypoint | Notes |
| :--- | :--- | :--- |
| **AWS EC2** | `make init && make check && make aws-heavy` | Configurable via `PKR_VAR_region`, `PKR_VAR_source_ami`, `PKR_VAR_instance_type` (default `g5.2xlarge`), `PKR_VAR_encrypt_volume` (default `false`). |
| **GCP / Azure / On-Prem Linux GPU VM** | `make generic-heavy GENERIC_ARGS="--host <ip> --user user ..."` | Pure SSH + Ansible (`generic_build.py`), zero AWS/`boto3` dependency. Supports `--local-cache-dir` and `HF_ENDPOINT`. |
| **Local / Private Cloud `.qcow2`** | `packer_qemu/qemu.pkr.hcl` | Builds a 300 GiB `.qcow2` directly from a local OSWorld v2.1 `.qcow2` base. |
| **Custom Internal Pipeline** | Adapt `ansible/desktop.yml` + `guest/*.sh` | Preserve the environment contracts in Section 4 below. |

## 4. Key Requirements & Pitfalls to Preserve

If you adapt the scripts to your own image pipeline, keep these five things intact:

1. **Full graphics NVIDIA driver**: Install `nvidia-driver-595-open` (open kernel modules + full `libnvidia-gl` / GLX / EGL / Vulkan ICD). Do **not** substitute compute-only `nvidia-headless-*` packages, or Vulkan/EGL/OpenGL workloads will fail.
2. **Dummy Xorg on `DISPLAY=:0` (`1920x1080`)**: Keep `/etc/X11/xorg.conf.d/10-dummy.conf` (`Driver "dummy"`) and mask `gpu-manager.service`. Do **not** write `Driver "nvidia"` into `/etc/X11/xorg.conf` (GPU workloads use CUDA + headless EGL/Vulkan; switching Xorg to `nvidia` breaks booting on CPU-only machines).
3. **Standard guest paths & OSWorld API**: Keep installed roots unchanged (`/opt/osworld/*`, `/opt/godot/4.7.2-stable`, `/opt/Slicer`, `/home/user/.local/share/isaac-sim/6.0.1`, `/home/user/server`), Node `v22.16.0`, Shotcut rev `2364`, and the OSWorld HTTP server listening on port `5000`.
4. **Cross-family networking & proxy bypass**: Keep wildcard DHCP (`name: "e*"`, `dhcp-identifier: mac`) so cloning across different VM/NIC names (`ens5`, `enp39s0`, `eth0`) always acquires an IP. When probing `http://<vm-ip>:5000/platform` from a corporate controller, bypass `http_proxy` (`NO_PROXY=*`).
5. **Clean seal & offline boot**: Remove all SSH keys, cloud credentials, and HF tokens before snapshotting (`guest/seal.sh`), and verify the resulting image boots cleanly without outbound internet.

## 5. Simple Post-Build Verification (No Tasks Required)

Once your image is built, boot a fresh VM **with outbound internet disabled** and run these straightforward sanity checks:

### Primary Check: Fresh Offline GPU VM
```bash
# 1. Basic desktop, API, and NVIDIA driver health
curl -fsS http://127.0.0.1:5000/platform                       # Expect: Linux
runuser -u user -- env DISPLAY=:0 xdpyinfo | grep 1920x1080    # Expect: 1920x1080
nvidia-smi --query-gpu=name,driver_version --format=csv,noheader

# 2. Built-in offline software & GPU self-test (Isaac Sim/Lab, G1, OpenMM CUDA,
#    MuJoCo/VirtualGL/moderngl EGL, Docker, eval venvs, Slicer 5.6.2, Node 22.16.0)
sudo python3 -I -B /usr/local/share/osworld-check/check.py full
```
If you are on AWS, `make verify-heavy` runs this automatically on a fresh L4 clone.

### Optional Check: Fresh Offline CPU-Only VM
If you also plan to run CPU workloads on this image, boot a CPU-only clone and spot-check:
```bash
curl -fsS http://127.0.0.1:5000/platform
runuser -u user -- env DISPLAY=:0 xdpyinfo | grep 1920x1080
! systemctl is-failed nvidia-persistenced
```
If anything fails on a CPU-only host, capture the command output and logs and report them to the team so we can adjust—it does not need to block GPU testing.

### Optional: Generate a Cloud-Agnostic Profile
To inspect or export the built image's capability summary without AWS fields:
```bash
python3 profile_gen.py --cloud generic --host <vm-ip> --user user --output generic_heavy.json
```
