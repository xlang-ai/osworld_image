import json
import os
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import build
import cold
import shutil


class PublicWeb(unittest.TestCase):
    def test_cold_requires_canonical_private_encrypted_root(self):
        volume = dict(
            Encrypted=True, VolumeSize=80, VolumeType="gp3", SnapshotId="snap"
        )
        image = dict(
            Public=False,
            State="available",
            SourceImageId=cold.SOURCE,
            RootDeviceName="/dev/sda1",
            BlockDeviceMappings=[dict(DeviceName="/dev/sda1", Ebs=volume)],
        )
        self.assertEqual(cold.validate_image(image), "snap")
        image["BlockDeviceMappings"].insert(
            0, dict(DeviceName="/dev/sdb", VirtualName="ephemeral0")
        )
        self.assertEqual(cold.validate_image(image), "snap")
        with self.assertRaises(ValueError):
            cold.validate_image(image | dict(RootDeviceName="/dev/sdb"))
        with self.assertRaises(ValueError):
            cold.validate_image(
                image | dict(BlockDeviceMappings=image["BlockDeviceMappings"] * 2)
            )
        for change in (
            dict(Public=True),
            dict(State="pending"),
            dict(SourceImageId="old"),
        ):
            with self.assertRaises(ValueError):
                cold.validate_image(image | change)
        for change in (
            dict(Encrypted=False),
            dict(VolumeSize=100),
            dict(VolumeType="gp2"),
        ):
            with self.assertRaises(ValueError):
                cold.validate_image(
                    image
                    | dict(
                        BlockDeviceMappings=[
                            dict(DeviceName="/dev/sda1", Ebs=volume | change)
                        ]
                    )
                )

    def test_private_unencrypted_candidate_requires_explicit_mode(self):
        image = dict(
            Public=False,
            State="available",
            SourceImageId=cold.SOURCE,
            RootDeviceName="/dev/sda1",
            BlockDeviceMappings=[
                dict(
                    DeviceName="/dev/sda1",
                    Ebs=dict(
                        Encrypted=False,
                        VolumeSize=80,
                        VolumeType="gp3",
                        SnapshotId="snap",
                    ),
                )
            ],
        )
        self.assertEqual(cold.validate_image(image, encrypted=False), "snap")
        with self.assertRaises(ValueError):
            cold.validate_image(image)
        with self.assertRaises(ValueError):
            cold.validate_image(image | dict(Public=True), encrypted=False)

    def test_registry_and_cache(self):
        lock = json.loads(
            (
                build.ROOT / "runtime/web_companion_runtime/base-images.lock.json"
            ).read_text()
        )
        self.assertEqual(lock["registry"], "ghcr.io/xlang-ai")
        self.assertEqual(len(lock["images"]), 8)
        for entry in lock["images"]:
            self.assertRegex(entry["digest"], r"^sha256:[0-9a-f]{64}$")
            self.assertTrue(entry["canonical_tags"])

    @patch.dict(
        os.environ,
        {
            "BUILDER_CIDR": "192.0.2.1/32",
            "AWS_SUBNET_ID": "subnet",
            "WEB_CACHE_MIRROR": "ghcr.io/xlang-ai",
        },
    )
    def test_settings(self):
        self.assertEqual(build.settings(), ("subnet", "192.0.2.1/32"))
        for name, value in (
            ("BUILDER_CIDR", "0.0.0.0/0"),
            ("BUILDER_CIDR", "::1/128"),
            ("WEB_CACHE_MIRROR", "secret@host"),
        ):
            with patch.dict(os.environ, {name: value}), self.assertRaises(ValueError):
                build.settings()

    def test_runtime_pins_and_bundles(self):
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / "standalone"
            shutil.copytree(build.ROOT / "runtime", target / "runtime")
            for lock in build.ROOT.glob("*.sha256"):
                shutil.copy(lock, target)
            shutil.copytree(build.ROOT / "ansible", target / "ansible")
            with patch.object(build, "ROOT", target):
                bundle = Path(temp) / "web.tar.gz"
                build.pack(bundle)
                with tarfile.open(bundle) as tar:
                    self.assertEqual(len(tar.getnames()), 17)
                    for name in (
                        "runtime.sha256",
                        "evaluator.sha256",
                        "evaluator/provision_dreamsim_runtime.sh",
                        "cold.sh",
                    ):
                        self.assertIn(name, tar.getnames())
                (build.ROOT / "runtime/provision_web_companion_base.sh").write_text(
                    "drift"
                )
                with self.assertRaises(ValueError):
                    build.pack(bundle)

    def test_build_volume_encrypted_before_snapshot(self):
        template = (build.ROOT / "packer/aws.pkr.hcl").read_text()
        self.assertIn(cold.SOURCE, template)
        self.assertNotIn("encrypt_boot", template)
        self.assertRegex(template, r"encrypted\s*=\s*var\.encrypted")
        self.assertRegex(template, r"volume_size\s*=\s*80")
        self.assertIn("temporary_security_group_source_cidrs", template)

    @patch.object(cold, "check_guest", side_effect=RuntimeError("offline check failed"))
    @patch.object(cold.boto3, "client")
    def test_failed_guest_verification_retires_clone_and_invalidates_report(
        self, client, _guest
    ):
        ec2 = client.return_value
        ec2.describe_images.return_value = {
            "Images": [
                dict(
                    Public=False,
                    State="available",
                    SourceImageId=cold.SOURCE,
                    RootDeviceName="/dev/sda1",
                    BlockDeviceMappings=[
                        dict(
                            DeviceName="/dev/sda1",
                            Ebs=dict(
                                Encrypted=True,
                                VolumeSize=80,
                                VolumeType="gp3",
                                SnapshotId="snap",
                            ),
                        )
                    ],
                )
            ]
        }
        ec2.describe_subnets.return_value = {"Subnets": [dict(VpcId="vpc")]}
        ec2.create_security_group.return_value = {"GroupId": "sg-cold"}
        ec2.describe_security_groups.side_effect = [
            {"SecurityGroups": [dict(IpPermissionsEgress=[dict(IpProtocol="-1")])]},
            {"SecurityGroups": [dict(IpPermissionsEgress=[])]},
        ]
        ec2.run_instances.return_value = {"Instances": [dict(InstanceId="i-cold")]}
        ec2.describe_instances.return_value = {
            "Reservations": [dict(Instances=[dict(PublicIpAddress="192.0.2.2")])]
        }
        with tempfile.TemporaryDirectory() as temp:
            manifest = Path(temp) / "manifest-web.json"
            manifest.write_text(
                '{"builds":[{"artifact_id":"us-east-1:ami-target","custom_data":{"source_ami":"'
                + cold.SOURCE
                + '"}}]}'
            )
            report = Path(temp) / "cold-web.json"
            report.write_text("stale")
            with self.assertRaisesRegex(RuntimeError, "offline check failed"):
                cold.verify(
                    manifest, "subnet", "192.0.2.1/32", "key", Path(temp) / "bundle"
                )
            self.assertFalse(report.exists())
        ec2.revoke_security_group_egress.assert_called_once()
        self.assertEqual(
            ec2.run_instances.call_args.kwargs["MetadataOptions"],
            {"HttpEndpoint": "disabled"},
        )
        ec2.terminate_instances.assert_called_once_with(InstanceIds=["i-cold"])
        ec2.delete_security_group.assert_called_once_with(GroupId="sg-cold")
