# OSWorld v2.2 Web Companion

See the [external build guide](EXTERNAL_BUILD_GUIDE.md) for setup and commands.

This directory builds an 80 GiB headless Ubuntu Server 22.04 image for the
Web Companion. The desktop runs the browser. The runner starts websites
and loads task data separately. Building this image does not change runner
profiles, publish containers or require another OSWorld checkout.

| Component | Contents |
|---|---|
| Base | Canonical Jammy amd64, Docker with containerd, Compose and Buildx |
| Services | Pinned OSWorld HTTP server on port 5000 and phase environment |
| Local Docker cache | Python, Node, nginx, PostgreSQL, OnlyOffice, Moodle, Workplace Python and Playwright |
| Evaluation tools | Python 3.12, DreamSim CPU weights, Git, Bubblewrap, Chromium, Darktable, GIMP, OCR, FFmpeg and Shotcut |

The eight Docker entries are pulled by digest. The installer verifies the
config and layer hashes and restores the local tags expected by the runner.
Existing tag and receipt schema versions are independent of the AMI edition.

## AWS lifecycle

Packer starts a temporary m6i.2xlarge in us-east-1 from Canonical's
`ami-055190852d0d98467` (owner `099720109477`). Ansible installs the
locked inputs, removes staging access and resets machine identity. Packer
creates a private AMI and records it in `manifest-web.json`.

The verifier checks ownership, source, visibility, state, disk size, type
and requested encryption. It launches an m6i.xlarge with IMDS disabled
and no outbound security group rules. It checks HTTP readiness, the Docker
cache, PostgreSQL SQL execution, isolation, OCR, photo rendering, Chromium PDF,
Shotcut H.264 output and offline DreamSim inference. It cleans up the test
instance and security group before writing `cold-web.json`.

Keep the AMI private. Its operator public key is fixed at build time,
the benchmark account uses a shared password, and the execution API
requires an isolated network. Restrict access to trusted controllers.
The cold test covers machine readiness. It does not score submissions.
