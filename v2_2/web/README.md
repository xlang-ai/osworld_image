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

## AWS verification on 2026-12-19

A fresh unencrypted 80 GiB build took 33 min 33 s in Packer. It used an
authenticated mirror with the eight locked digests. Anonymous GHCR pulls
and non-AWS provisioning were not tested end to end.

A fresh offline clone passed all 15 runtime checks, including exact Docker
layer verification and credential cleanup. The filesystem had 55.4 GiB
available. PostgreSQL returned the inserted value, the headless media checks
passed and DreamSim returned 0.0 for identical images and 0.685 for the
modified image. No task rollout or grading was run.

The locked provisioning inputs retain some historical v1 labels and
100 GiB example comments. The Packer template sets the actual root size
to 80 GiB and the cold verifier checks that size.
