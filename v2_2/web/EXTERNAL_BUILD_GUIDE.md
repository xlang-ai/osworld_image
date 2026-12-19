# Build a Web Companion

Run these commands from the directory containing this guide. Use Linux,
Python 3.12, GNU Make, OpenSSH and Packer 1.12. The guest needs internet
access to Ubuntu snapshots, GitHub, PyPI, PyTorch, model weights, Playwright,
the Snap Store and the selected container registry. Access to the pinned
Jammy snapshot and Shotcut revision 2364 is required.

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
make test
```

## Registry access

The default prefix is `ghcr.io/xlang-ai`. Check read access before building.
For a mirror set `WEB_CACHE_MIRROR` to a host and optional namespace preceding
`osworld-web/`. The mirror must serve all eight manifests by their exact
digests in `runtime/web_companion_runtime/base-images.lock.json`.

If authentication is required, set `WEB_REGISTRY_AUTH_FILE` to an absolute
path outside the checkout containing a dedicated Docker config.json with
short-lived read access to that registry only. Credential helpers on your
workstation are unavailable in the guest. The installer stages this file
in volatile storage and removes it after pulling. Omit it for anonymous pulls.

## AWS

Use credentials with permission to manage temporary EC2 instances, key
pairs, security groups, images and snapshots. Choose a public subnet in
us-east-1. Allow the controller to reach SSH directly. Set the following
variables before running the build.

| Variable | Value |
|---|---|
| AWS_SUBNET_ID | Subnet with internet access and public IPv4 support |
| BUILDER_CIDR | Controller's public IPv4 address followed by /32 |
| WEB_OPERATOR_PRIVATE_KEY | Absolute path to a dedicated unencrypted RSA or Ed25519 private key outside the checkout |
| PKR_VAR_encrypted | Defaults to true. Set to false to request an unencrypted root volume in an account that permits it |

Only the public half of the operator key is installed. Keep the private
key for verification and subsequent connections as `user`.

```bash
make init
make check
make aws-web
```

The build incurs EC2 and storage charges. The AMI and snapshot are retained
after verification, including when a cold test fails. To retry the latest
candidate with the same key and subnet, run `make verify-web`. Match the
AMI ID in the cold report to the latest manifest entry before use.
Deregister unused AMIs and remove their snapshots when finished.

## Experimental SSH provisioning

Use only a disposable Canonical Ubuntu 22.04 amd64 server with an 80 GiB
or larger root disk, DHCP, cloud-init and the default `ubuntu` account
with passwordless sudo. This replaces user accounts, networking and SSH
access and removes cloud-init. Do not use a workstation or shared host.
The guest must support the same network and time settings as the AWS build.

Set `WEB_HOST` and `WEB_OPERATOR_PRIVATE_KEY` for the initial ubuntu SSH
connection. Verify the host key first. Run `make generic-web`. This provisions
the server in place. Capture and cold-test the result with your provider.
This path does not create an AWS image or run the AWS cold test.
