# OSWorld v2.2 CPU Small and CPU Large

See [what changed from official OSWorld v2.1](CHANGES_FROM_V2_1.md) for the shared changes and Large-only additions.

See the [external build guide](EXTERNAL_BUILD_GUIDE.md) for a quick start.

By default both AWS targets boot the public OSWorld v2.1 desktop in us-east-1
(`ami-01017272139e01feb`). Neither reads another build's AMI, snapshot or manifest.
The edition names are builder inputs only. These builders do not change runner
routing, desktop profiles, GPU builds or the Web Companion.

| Target | gp3 root | Software |
|---|---:|---|
| cpu-small | 60 GiB | Shared stack below |
| cpu-large | 100 GiB | Shared stack plus CAD, robotics, media and simulation tools |

Choose by software requirements and allow extra disk space for working data.
These recipes build private AMIs in your account. No prebuilt v2.2 AMI is
distributed here. See the [AWS verification results](#aws-verification-results)
for measured disk use and build times.

The common installation keeps the v2.1 desktop (disabling `ufw` for peer
networking), adds full GUI OpenJDK 17 (`openjdk-17-jre`), `python3-pyqt5`,
Node 22, uinput, Orca settings, GTK file picker support and Slicer 5.6.2. It
installs the common evaluation environment, CPU DreamSim, KNOSSOS, patched GNOME
Calls (with exact pinned phone APT packages), meeting, regional operations and
Workplace runtimes. Large additionally installs Blender, Bonsai, FreeCAD,
CloudCompare, CAD evaluation packages, KiCad, OpenFOAM, JaamSim, Scratch, GIMP,
darktable, Inkscape, Krita, pinned OpenToonz Flatpak, Shotcut 26.9.27 (rev
2364), LMMS suite (`lmms`, `lmms-common`, `tap-plugins`, `caps`), OBS, speech
transcription, MuseScore and Racecar.
No NVIDIA driver installation or GPU builder is required.

Copy this directory as a unit. No Git checkout or parent repository is needed
on the controller. The guest payload includes only the files enumerated in
`inputs.json`. Shared and Large-only installers, lockfiles and metric sources
are bundled under `runtime/`. Keep these files together when exporting.

## Controller setup

Use Python 3.11 or 3.12, OpenSSH, GNU Make, and Packer 1.10+ with
Ansible on PATH. From this directory run the following in a virtual environment.

```sh
python -m pip install -r requirements.txt
make init
make check test
```

Request access to [the official gated dataset](https://huggingface.co/datasets/xlangai/osworld_v2_2_assets_gated).
Log in with `hf auth login` or provide `HF_TOKEN` from an approved account.
An exported `HF_TOKEN` takes precedence over the saved login. If the exported
token lacks access, unset it before using an approved local login.

The five runtime manifests pin `shared/image_builder/` at
`6dd7281a1b4ddbe2bfda85863aa1826ebd39393a`. Small uses GNOME Calls and
KNOSSOS. Large also uses JaamSim, OBS and four Racecar archives.
The separate public speech model and upstream packages remain pinned by
their respective installers where applicable.
By default the AWS builder grows the root first, receives a small source archive
and fetches pinned objects via short-lived CDN links. Only the controller uses
the Hub token. The guest removes the download manifest and checks file sizes
and SHA-256 before installation. Use `HF_HUB_OFFLINE=1` and a complete Hub
cache to bundle and verify the assets locally instead. Generic builds always
use controller-side packaging. The guest needs outbound network access during
installation for Ubuntu packages, Python wheels, Docker images and app
downloads.

## AWS

Use the AWS SDK credential chain on the controller and export `AWS_SUBNET_ID`
(public subnet in the selected region), `BUILDER_CIDR` (controller IPv4 /32) and
`OSWORLD_SSH_PASSWORD` (base desktop login). Do not commit credentials.
Each build launches a billable disposable m6i.2xlarge by default, then registers
a private AMI. The AMI and its snapshot persist for review. Each verification
launches a separate temporary CPU instance with IMDS disabled and outbound
security group rules removed. Run each pair independently.

```sh
make aws-cpu-small
make verify-cpu-small

make aws-cpu-large
make verify-cpu-large
```

Three Packer inputs control the AWS image. Their defaults preserve the original build.

| Environment variable | Default | Purpose |
|---|---|---|
| `PKR_VAR_region` | `us-east-1` | Region for the source, builder and output AMI |
| `PKR_VAR_source_ami` | `ami-01017272139e01feb` | Official desktop or an equivalent regional copy |
| `PKR_VAR_encrypt_volume` | `false` | Set to `true` to request EBS root volume encryption |

For an unencrypted candidate in another region, supply a local v2.1 copy and
a matching subnet. The source must retain the v2.1 user and desktop, x86-64
Ubuntu 22.04, EBS root mapping `/dev/sda1`, and ext4 on GPT partition 3.
Its root volume must fit the chosen target. Set `PKR_VAR_instance_type` if
the default CPU instance is unavailable.

```sh
export PKR_VAR_region=eu-west-1
export PKR_VAR_source_ami="${V21_REGIONAL_AMI:?set the regional v2.1 AMI ID}"
export AWS_SUBNET_ID="${REGIONAL_SUBNET:?set the regional subnet ID}"
export PKR_VAR_encrypt_volume=false
make aws-cpu-small
make verify-cpu-small
```

The AMI stays private. Requesting `false` cannot override
[regional EBS encryption by default](https://docs.aws.amazon.com/ebs/latest/userguide/encryption-by-default.html)
or remove encryption from an encrypted source snapshot. Use an unencrypted
source in a region that permits unencrypted volumes. This builder does not
change account settings or grant launch permissions. The cold check rejects
an actual encryption state different from the recorded request. Use the
same overrides for verification or unset them to use the recorded values.
Earlier manifests without region and encryption fields retain the original
us-east-1, encrypted defaults.

The verifier reads the matching Packer manifest, checks image ownership,
source metadata, encryption and root size, waits for the graphical desktop,
checks runtime receipts, and exercises local TLS, file upload and a Slicer
volume round trip. It terminates the clone and deletes its security group.
Keep the local manifest for future cold checks.

## Other clouds

Prepare a **disposable** x86-64 VM cloned from the official v2.1 environment
with the matching disk capacity, an expandable ext4 root partition, a working
GNOME session and the original user account. Set `CPU_BUILD_HOST` to its
SSH hostname. Use a trusted host key and SSH key authentication for user
`user`, with passwordless sudo or `OSWORLD_SSH_PASSWORD` for sudo.
Run either `make generic-cpu-small` or `make generic-cpu-large` against a
fresh clone. Provisioning changes the root partition and removes builder SSH
keys and machine identity during sealing. Do not target a workstation.
Power off and capture the VM using the provider's image tools. On a separate
offline clone run the script emitted by `python build.py probe cpu-small`
or `python build.py probe cpu-large` as root.

## AWS verification results

Both editions built from the official v2.1 AMI in `us-east-1` and passed
cold boot checks on separate `m6i.2xlarge` instances. AWS reported both
AMIs as private and available with unencrypted gp3 root volumes.

| Edition | Root | Packer build time | Highest sampled usage | Lowest sampled free space | Used / available after cold boot |
|---|---:|---:|---:|---:|---:|
| Small | 60 GiB | 14m 54s | 46.4 GiB | 9.3 GiB | 43.7 / 12.0 GiB |
| Large | 100 GiB | 34m 06s | 74.8 GiB | 18.7 GiB | 67.2 / 26.2 GiB |

Disk measurements use the root filesystem after expansion, sampled about
every 10 seconds. Brief peaks between samples may be higher. Times cover
successful Packer builds only, excluding cold verification and retries.
The Large build includes native compilation dependencies for Scratch's
`canvas` package.

With instance metadata disabled and outbound security group rules removed,
both clones passed the 1920×1080 desktop check, edition-specific runtime
checks, Chrome TLS, OSWorld service recovery, two GTK file uploads and a
3D Slicer NIfTI round trip. Large also reported Blender 5.0.1.

These runs did not test other regions, non-AWS provisioning or end-to-end
task execution.

## Release gates

Measure actual space after installation and after a cold boot. Exercise
setup and evaluation on representative
desktop, CAD and media workloads. Confirm additional runtime
needs such as WPS rendering and per-task offline assets before publishing a
runner profile. Local checks alone do not certify any workload.
