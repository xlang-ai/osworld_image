import hashlib
import io
import json
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

if __package__:
    from . import build, cold, ensure_imds
else:
    import build, cold, ensure_imds


class TestCpu(unittest.TestCase):
    def test_packaged_installers(self):
        inputs = json.loads((build.ROOT / "inputs.json").read_text())
        for files in inputs.values():
            for name in files:
                path = build.ROOT / name
                self.assertTrue(path.is_file(), name)
                if path.suffix == ".sh":
                    subprocess.run(["bash", "-n", path], check=True)

    def test_scripts(self):
        for path in (build.ROOT / "guest").rglob("*.sh"):
            subprocess.run(["bash", "-n", path], check=True)
        for edition in build.EDITIONS:
            script = cold.build_cold_script(edition)
            self.assertIn("check_cpu " + edition, script)
            subprocess.run(["bash", "-n"], text=True, input=script, check=True)

    def test_source(self):
        hcl = (build.ROOT / "packer/aws.pkr.hcl").read_text()
        self.assertIn('"ami-01017272139e01feb"', hcl)
        self.assertRegex(hcl, r'variable "encrypt_volume"\s*\{[^}]*default\s*=\s*false')
        self.assertRegex(hcl, r"encrypted\s*=\s*var\.encrypt_volume")
        self.assertIn('var.edition == "cpu-small" ? 60 : 100', hcl)
        self.assertNotIn("lite_ami", hcl)

    def test_bundle(self):
        with tempfile.TemporaryDirectory() as folder:
            asset = Path(folder) / "fixture"
            asset.write_bytes(b"sample")
            pin = {"bytes": 6, "sha256": hashlib.sha256(b"sample").hexdigest()}
            dest = Path(folder) / "out.tar"
            with (
                patch.object(build, "assets", return_value=[("fixture", {}, pin)]),
                patch.object(build, "download", return_value=asset),
            ):
                for ed in build.EDITIONS:
                    build.bundle(ed, dest)
                    with tarfile.open(dest) as tar:
                        names = tar.getnames()
                        self.assertIn("guest/compat/install-slicer.sh", names)
                        self.assertIn(
                            "runtime/tools/offline_desktop_runtime/common.lock", names
                        )
                        self.assertEqual(
                            "runtime/tools/provision_cad_runtime.sh" in names,
                            ed == "cpu-large",
                        )
                        self.assertEqual(
                            tar.extractfile("assets/fixture").read(), b"sample"
                        )
                        self.assertFalse(
                            any("solution" in name or ".env" in name for name in names)
                        )
                asset.write_bytes(b"broken")
                with self.assertRaisesRegex(ValueError, "Corrupted"):
                    build.bundle("cpu-small", dest)

    def test_asset_selection(self):
        small = {a[0] for a in build.assets("cpu-small")}
        large = {a[0] for a in build.assets("cpu-large")}
        self.assertEqual(small, {"knossos", "phone"})
        self.assertTrue(small < large)
        self.assertIn("racecar/freecad", large)

    def test_reject_wide_ingress_before_download(self):
        with (
            patch.dict("os.environ", BUILDER_CIDR="0.0.0.0/0"),
            patch.object(sys, "argv", ["build.py", "aws", "cpu-small"]),
            patch.object(build, "bundle") as bundle,
        ):
            with (
                self.assertRaises(SystemExit),
                patch.object(sys, "stderr", io.StringIO()),
            ):
                build.main()
            bundle.assert_not_called()

    @patch.dict("os.environ", clear=True)
    def test_cold_failure_cleans_up(self):
        record = {
            "custom_data": {
                "edition": "cpu-small",
                "source_ami": "ami-01017272139e01feb",
            },
            "artifact_id": "us-east-1:ami-test",
        }
        with (
            patch.object(cold.boto3, "client") as client,
            patch.object(
                Path, "read_text", return_value=json.dumps({"builds": [record]})
            ),
            patch.dict("os.environ", AWS_SUBNET_ID="subnet-test"),
            patch.object(cold, "_open_ssh", side_effect=TimeoutError()),
        ):
            ec2 = client.return_value
            ebs = {"VolumeSize": 60, "Encrypted": True}
            ec2.describe_images.return_value = {
                "Images": [
                    {
                        "Public": False,
                        "State": "available",
                        "BlockDeviceMappings": [{"Ebs": ebs}],
                    }
                ]
            }
            ec2.describe_subnets.return_value = {"Subnets": [{"VpcId": "vpc"}]}
            ec2.create_security_group.return_value = {"GroupId": "sg-test"}
            ec2.describe_security_groups.return_value = {
                "SecurityGroups": [{"IpPermissionsEgress": [{"IpProtocol": "-1"}]}]
            }
            ec2.run_instances.return_value = {"Instances": [{"InstanceId": "i-test"}]}
            ec2.describe_instances.return_value = {
                "Reservations": [{"Instances": [{"PublicIpAddress": "192.0.2.2"}]}]
            }
            with self.assertRaises(TimeoutError):
                cold.verify("cpu-small", "192.0.2.1/32", "fixture")
            ec2.revoke_security_group_egress.assert_called_once()
            self.assertEqual(
                ec2.run_instances.call_args.kwargs["MetadataOptions"],
                {"HttpEndpoint": "disabled"},
            )
            ec2.terminate_instances.assert_called_once_with(InstanceIds=["i-test"])
            ec2.delete_security_group.assert_called_once_with(GroupId="sg-test")
            ebs["Encrypted"] = False
            with self.assertRaises(ValueError):
                cold.verify("cpu-small", "192.0.2.1/32", "fixture")
            ec2.run_instances.assert_called_once()

    @patch.dict("os.environ", {"AWS_SUBNET_ID": "subnet-test"}, clear=True)
    def test_large_root_size(self):
        self.assertIn("60 if edition == 'cpu-small' else 100", (build.ROOT / "build.yml").read_text())
        self.assertIn("60|100)", (build.ROOT / "guest/expand.sh").read_text())
        with (
            patch.object(cold.boto3, "client") as client,
            patch.object(Path, "read_text", return_value='{"builds":[{}]}'),
            patch.object(cold, "image_settings", return_value=("us-east-1", "ami-test", False)),
        ):
            ec2 = client.return_value
            ebs = {"VolumeSize": 150, "Encrypted": False}
            ec2.describe_images.return_value = {"Images": [{
                "Public": False, "State": "available", "BlockDeviceMappings": [{"Ebs": ebs}]
            }]}
            with self.assertRaisesRegex(ValueError, "size=150"):
                cold.verify("cpu-large", "192.0.2.1/32", "fixture")
            ec2.describe_subnets.assert_not_called()
            ebs["VolumeSize"] = 100
            ec2.describe_subnets.side_effect = RuntimeError("passed image checks")
            with self.assertRaisesRegex(RuntimeError, "passed image checks"):
                cold.verify("cpu-large", "192.0.2.1/32", "fixture")

    @patch.object(ensure_imds.time, "sleep")
    def test_imds_guard(self, sleep):
        ec2 = Mock()

        def describe(endpoint):
            vm = {
                "Tags": [{"Key": "Name", "Value": "osworld-v22-build-cpu-small"}],
                "ImageId": "ami-01017272139e01feb",
                "MetadataOptions": {"State": "applied", "HttpEndpoint": endpoint},
            }
            return {"Reservations": [{"Instances": [vm]}]}

        ec2.describe_instances.side_effect = [
            describe("enabled"),
            describe("disabled"),
            describe("enabled"),
        ]
        ensure_imds.ensure_disabled(ec2, "i-test", "cpu-small", "ami-01017272139e01feb")
        with self.assertRaises(ValueError):
            ensure_imds.ensure_disabled(
                ec2, "i-test", "cpu-large", "ami-01017272139e01feb"
            )
        ec2.modify_instance_metadata_options.assert_called_once_with(
            InstanceId="i-test", HttpEndpoint="disabled"
        )

    def test_direct_mode_keeps_private_assets_out_of_upload(self):
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(build, "download") as fetch,
        ):
            dest = Path(folder) / "direct.tar"
            build.bundle("cpu-large", dest, direct=True)
            fetch.assert_not_called()
            with tarfile.open(dest) as tar:
                self.assertIn("guest/download.py", tar.getnames())
                self.assertFalse(
                    any(
                        n.startswith("assets/") or n.endswith("downloads.json")
                        for n in tar.getnames()
                    )
                )

    def test_expansion_precedes_upload_and_download(self):
        playbook = (build.ROOT / "build.yml").read_text()
        self.assertLess(playbook.index("guest/expand.sh"), playbook.index("CPU_BUNDLE"))
        self.assertLess(
            playbook.index("CPU_BUNDLE"), playbook.index("guest/download.py")
        )
        self.assertLess(
            playbook.index("guest/download.py"), playbook.index("guest/install.sh")
        )

    @patch.dict("os.environ", clear=True)
    def test_regional_manifest(self):
        data = dict(
            edition="cpu-large",
            region="eu-west-1",
            source_ami="ami-12345678",
            encrypt_volume="false",
        )
        record = dict(artifact_id="eu-west-1:ami-example", custom_data=data)
        self.assertEqual(
            cold.image_settings(record, "cpu-large"),
            ("eu-west-1", "ami-example", False),
        )
        for key, value in [
            ("region", "us-east-1"),
            ("source_ami", "ami-87654321"),
            ("encrypt_volume", "true"),
        ]:
            with (
                patch.dict("os.environ", {"PKR_VAR_" + key: value}),
                self.assertRaises(ValueError),
            ):
                cold.image_settings(record, "cpu-large")
        for key, value in [
            ("region", "ap-south-1"),
            ("encrypt_volume", "no"),
            ("edition", "cpu-small"),
        ]:
            with patch.dict(data, {key: value}), self.assertRaises(ValueError):
                cold.image_settings(record, "cpu-large")

    def test_custom_source_guard(self):
        ec2 = Mock()
        vm = {
            "Tags": [{"Key": "Name", "Value": "osworld-v22-build-cpu-large"}],
            "ImageId": "ami-12345678",
            "MetadataOptions": {"State": "applied", "HttpEndpoint": "disabled"},
        }
        ec2.describe_instances.return_value = {"Reservations": [{"Instances": [vm]}]}
        ensure_imds.ensure_disabled(ec2, "i-test", "cpu-large", "ami-12345678")
        with self.assertRaises(ValueError):
            ensure_imds.ensure_disabled(ec2, "i-test", "cpu-large", "ami-87654321")
        ec2.modify_instance_metadata_options.assert_not_called()

    def test_pinned_distribution(self):
        for edition in build.EDITIONS:
            for name, meta, item in build.assets(edition):
                with self.subTest(edition=edition, asset=name):
                    self.assertEqual(
                        meta["repo_id"], "xlangai/osworld_v2_2_assets_gated"
                    )
                    self.assertEqual(
                        meta["revision"], "6dd7281a1b4ddbe2bfda85863aa1826ebd39393a"
                    )
                    self.assertTrue(item["path"].startswith("shared/image_builder/"))
                    self.assertRegex(item["sha256"], r"^[0-9a-f]{64}$")
                    self.assertGreater(item.get("bytes", item.get("size_bytes")), 0)

    def test_plain_directory(self):
        import shutil

        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "cpu"
            target.mkdir()
            for name in ("build.py", "inputs.json"):
                shutil.copyfile(build.ROOT / name, target / name)
            for folder in ("runtime", "guest"):
                shutil.copytree(build.ROOT / folder, target / folder)
            (target / "guest" / "local-file").touch()
            script = """
import build, tarfile
for edition in build.EDITIONS:
    build.bundle(edition, build.Path('test.tar'), direct=True)
    with tarfile.open('test.tar') as tar:
        assert 'guest/local-file' not in tar.getnames()
        assert 'runtime/metrics/dreamsim_eval/eval_runtime.py' in tar.getnames()
        assert 'runtime/tools/provision_meeting_runtime.sh' in tar.getnames()
        assert len(tar.getnames()) == len(set(tar.getnames()))
    assert list(build.assets(edition))
"""
            subprocess.run(
                [sys.executable, "-E", "-c", script],
                cwd=target,
                env={"PATH": ""},
                check=True,
            )

    def test_v22_runtime_fixes(self):
        install_sh = (build.ROOT / "guest/install.sh").read_text()
        phone_sh = (build.ROOT / "guest/phone.sh").read_text()
        large_sh = (build.ROOT / "guest/large.sh").read_text()
        check_sh = (build.ROOT / "guest/check.sh").read_text()

        # A1: ufw disabled in shared install and checked in check.sh
        self.assertIn("ufw --force disable", install_sh)
        self.assertIn("systemctl disable --now ufw", install_sh)
        self.assertIn("Status: inactive", check_sh)

        # A2 & A4: full GUI openjdk-17-jre and python3-pyqt5 in shared install
        self.assertIn("openjdk-17-jre", install_sh)
        self.assertIn("python3-pyqt5", install_sh)
        self.assertIn("libawt_xawt.so", check_sh)
        self.assertIn("import pyautogui, PyQt5, PIL", check_sh)

        # A6: exact DESKTOP_PHONE_APT_PACKAGES pinned in phone.sh and verified
        for spec in (
            "libsecret-tools=0.20.5-2",
            "gstreamer1.0-plugins-good=1.20.3-0ubuntu1.12",
            "pulseaudio-utils=1:15.99.1+dfsg1-1ubuntu2.2",
            "xdotool=1:3.20160805.1-4",
        ):
            self.assertIn(spec, phone_sh)
            self.assertIn(spec, check_sh)

        # A3, A5, A7, A8: Large-only packages, OpenToonz Flatpak, and Shotcut rev 2364
        for spec in (
            "krita=1:5.0.2+dfsg-1build1",
            "cloudcompare=2.11.3-4",
            "lmms=1.2.2+dfsg1-2build8",
            "lmms-common=1.2.2+dfsg1-2build8",
            "tap-plugins=1.0.0-1",
            "caps=0.9.26-1build1",
        ):
            self.assertIn(spec, large_sh)
            self.assertIn(spec, check_sh)
        self.assertIn("io.github.OpenToonz", large_sh)
        self.assertIn(
            "0920c8058c12df034cc2e670fe5b88e3392368f9b8e74f2b9230c6f1b884877c", large_sh
        )
        self.assertIn("snap refresh shotcut --revision=2364", large_sh)
        self.assertIn("readlink /snap/shotcut/current", check_sh)
        self.assertIn("26\\.9\\.27", check_sh)
