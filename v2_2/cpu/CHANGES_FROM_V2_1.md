# What changes from official OSWorld v2.1 to v2.2 CPU

Both editions start from a fresh copy of the official Ubuntu 22.04 x86-64
desktop. The [AWS template](packer/aws.pkr.hcl) defaults to
`ami-01017272139e01feb` in us-east-1. Large runs the common installers and
then adds its own tools on the same VM. It never boots a Small snapshot.

This document describes the changes made by the CPU build scripts. It does
not compare every package on two running machines. For build commands, see
the [external guide](EXTERNAL_BUILD_GUIDE.md).

## What stays from v2.1

The builder keeps the existing GNOME desktop, account `user`, OSWorld server
and (on CPU Small) the v2.1 Shotcut snap. The [playbook](build.yml) checks the
OS, architecture and server entry point, rejects an already staged or
CPU-tagged clone, holds Shotcut refreshes indefinitely and confirms v2.1 starts
at version 26.2.26 before provisioning. CPU Large subsequently unholds Shotcut,
refreshes to pinned revision `2364` (`26.9.27`), and holds it indefinitely.

## Which edition to use

| Property | CPU Small | CPU Large |
|---|---|---|
| AWS root volume | 60 GiB gp3 | 100 GiB gp3 |
| Shared desktop and evaluation stack | Included | Included |
| Additional engineering, simulation and media tools below | Omitted from the Small install | Included |
| Gated build inputs | GNOME Calls and KNOSSOS | Same two plus JaamSim, OBS and four Racecar archives |
| GPU requirement | None | None |

Choose by software first, then provision enough space for working data.
For example, Slicer is available in both editions. A workflow that needs the
bundled FreeCAD 1.1.4 installation requires Large even if its files are small.
This change leaves task declarations, machine selection, GPU Heavy and Web
Companion unchanged.

## Changes shared by both editions

| Area | What the builder changes | Effect on a clone |
|---|---|---|
| [Storage](guest/expand.sh) | Expands the root filesystem before staging build inputs. | The installer can use the target disk capacity during extraction. |
| [OSWorld server](guest/install.sh) | If the server calls a missing `_append_event` helper, adds a fallback that logs event name and timestamp only. Restarts the service and checks its platform endpoint. | A missing helper no longer causes those calls to fail. The fallback omits payloads. |
| [Service startup](guest/compat/10-wait-for-display.conf) | Waits for the display before starting OSWorld and sets a five-second restart delay. | The service can recover after a crash and waits for the desktop on boot. |
| [Desktop interaction](guest/compat/install.sh) | Enables the GNOME screen reader setting, configures uinput access for the input group and assigns file selection to the GTK portal. | The desktop user can inject input and browser uploads use the GTK chooser. |
| [Tools and permissions](guest/install.sh) | Disables `ufw` so cross-VM peer traffic is governed by AWS security groups rather than v2.1's 8-port local firewall. Installs Docker and Compose, Mesa Vulkan drivers, FFmpeg, full GUI `openjdk-17-jre` (held), `python3-pyqt5`, desktop utilities and uv. Adds the desktop user to the docker and input groups. Disables the Chrome and VS Code APT list files when present. | Cross-VM companion and peer services work without ufw drops. Desktop GUI Java 17 and PyQt5 tools run offline. Docker access grants extensive control over the VM. Those two APT sources no longer supply updates while disabled. |
| [Compatibility tools](guest/compat/install.sh) | Installs Node 22.16.0, npm tools, a dedicated remote-control Python environment and 3D Slicer 5.6.2. | Both editions support the same Node and Slicer checks. |
| [Workload support](guest/install.sh) | Provisions CPU DreamSim, shared evaluation environments, patched GNOME Calls with exact pinned desktop phone APT packages (`libsecret-tools=0.20.5-2`, `gstreamer1.0-plugins-good=1.20.3-0ubuntu1.12`, `pulseaudio-utils=1:15.99.1+dfsg1-1ubuntu2.2`, `xdotool=1:3.20160805.1-4`), KNOSSOS, meeting, regional operations and Workplace runtimes. | The image includes shared dependencies. Workload-specific data still needs separate staging. |

## What Large adds

The [Large installer](guest/large.sh) runs after the shared steps.

- **Design and engineering** include Blender 5.0.1, Bonsai and IfcOpenShell
  0.9.0, FreeCAD 1.1.4, CloudCompare `2.11.3-4` (held), CAD evaluation packages
  and robotics tools. The installer moves an existing Blender directory aside
  before installing 5.0.1.
- **Simulation** includes OpenFOAM 2512, JaamSim and Racecar.
- **Media and authoring** include GIMP, darktable, Inkscape, Krita
  `1:5.0.2+dfsg-1build1` (held), OpenToonz Flatpak pinned at commit
  `0920c8058c12df034cc2e670fe5b88e3392368f9b8e74f2b9230c6f1b884877c` with
  `/usr/local/bin/opentoonz`, Shotcut snap refreshed and held at revision
  `2364` (`26.9.27`), LMMS (`lmms`, `lmms-common`, `tap-plugins`, `caps`, held),
  OBS, speech transcription, MuseScore and Scratch with its project renderer.

## What changes when the image is captured

[Sealing](guest/seal.sh) rejects known credential files, stops Docker,
clears the Docker engine ID and machine ID, removes staged files and deletes
the builder's authorized keys and SSH host keys. A boot service creates fresh
host keys. Arrange access for new clones before relying on a builder SSH key.
Only run provisioning on disposable copies.

On AWS, the [network setup](guest/aws-network.sh) replaces existing Netplan
YAML and disables cloud-init network configuration. Ethernet interfaces
matching `e*` use DHCPv4 with a MAC identifier. The online wait accepts any
interface and times out after 15 seconds. Generic SSH builds skip this step.

## How to verify the result

1. Read `/opt/osworld/cpu-edition` on the clone. Expect `cpu-small` or
   `cpu-large`. The [runtime checks](guest/check.sh) inspect receipts,
   run a Workplace container without networking and confirm CPU-only PyTorch.
   Large also checks Blender, the CAD environment and extra receipts.
2. Follow the [cold boot procedure](EXTERNAL_BUILD_GUIDE.md). The
   [verifier](cold.py) checks a fresh desktop at 1920×1080, the server,
   removal of staging files, service recovery, uploads and a Slicer round trip.
   Match the AMI in the cold report to the newly built AMI.
3. Test each intended workload separately. A successful cold boot does not
   establish that every application, asset or evaluator works for that task.
