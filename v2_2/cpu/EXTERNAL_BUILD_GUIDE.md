# Building OSWorld v2.2 CPU desktops

Review [changes from official OSWorld v2.1](CHANGES_FROM_V2_1.md) before provisioning a clone.

Choose Small for the shared desktop stack or Large for additional CAD,
simulation and media tools. See the [software list](README.md) before
choosing. Each build starts from its own OSWorld v2.1 clone. Neither edition
requires a GPU, task checkout or access to the GPU builder.

## Prepare the controller

Work in `v2_2/cpu` with Python 3.11 or 3.12 in a virtual environment,
GNU Make, OpenSSH and Packer 1.10 or newer. Obtain access to the
[build assets](https://huggingface.co/datasets/xlangai/osworld_v2_2_assets_gated).
Keep Hub credentials on the controller.

```sh
python -m pip install -r requirements.txt
make init
make check test
hf auth login
```

## AWS

Configure AWS SDK credentials and set `AWS_SUBNET_ID` to a public subnet
in us-east-1, `BUILDER_CIDR` to your controller's public IPv4 /32 and
`OSWORLD_SSH_PASSWORD` to the base desktop password. For another region,
follow the [regional instructions](README.md#aws) first.

Run one row from this directory. The build creates a billable private AMI
and snapshot. Keep its manifest for the separate cold boot check.

| Edition | Root | Build | Verify on a fresh instance |
|---|---:|---|---|
| Small | 60 GiB | `make aws-cpu-small` | `make verify-cpu-small` |
| Large | 100 GiB | `make aws-cpu-large` | `make verify-cpu-large` |

The verifier disables instance metadata and removes outbound security group
rules. Check the cold report for desktop startup, runtime checks, local TLS,
file uploads and the Slicer volume round trip. Run workload-specific tests
before assigning tasks. Remove unused AMIs and snapshots after review.

See the [AWS verification results](README.md#aws-verification-results) for
measured build times and disk use on both editions.

## Other providers

Follow the [generic SSH procedure](README.md#other-clouds) on a disposable
v2.1 clone. Provisioning expands the filesystem and removes machine identity
and builder keys. Capture the powered-off VM, then run the matching probe on
a fresh offline clone.
