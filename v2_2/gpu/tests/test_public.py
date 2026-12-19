import io
import json
from pathlib import Path
import re
import subprocess
import sys
import threading
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import inputs


def test_inventory_and_guest(tmp_path):
    assert inputs.lock() == (ROOT / "sources.sha256").read_text()
    dest = tmp_path / "stage"
    inputs.stage(dest)
    for script in dest.rglob("*.sh"):
        subprocess.run(["bash", "-n", script], check=True)
    tools = dest / "scripts/tools"
    for p in ["common", "full", "apps", "speed"]:
        text = (dest / f"guest/{p}.sh").read_text()
        for path in re.findall(r"\b(provision_\w+\.(?:sh|py))\b", text):
            assert (tools / path).is_file(), path
    assert (dest / "edition.py").is_file()
    assert (
        "install-speeddreams-modules"
        not in (tools / "provision_base41_runtime.sh").read_text()
    )
    assert all(
        "V22_MIN_FREE_GIB" in (tools / ("provision_" + name + ".sh")).read_text()
        for name in [
            "desktop_offline_deps",
            "base40_creator_and_flightgear",
            "base41_runtime",
        ]
    )
    assert not list(dest.rglob(".env"))
    assert not list(dest.rglob("*.pem"))
    if inputs.REPO != ROOT / "runtime":
        assert not (ROOT / "runtime").exists()

    # In repo mode, all 9 gated manifest overrides overlay byte-identically into scripts/tools/.
    overrides = inputs.manifest_overrides()
    if inputs.REPO != ROOT / "runtime":
        assert len(overrides) == 9
        for rel in overrides:
            staged_manifest = tools / rel
            assert staged_manifest.is_file()
            assert (
                staged_manifest.read_bytes() == (ROOT / "manifests" / rel).read_bytes()
            )
            assert "xlangai/osworld_v2_2_assets_gated" in staged_manifest.read_text()
    else:
        assert not (ROOT / "manifests").exists()

    # All staged JSON repo_id fields must point only to approved gated/public repos.
    allowed_repos = {
        "xlangai/osworld_v2_2_assets_gated",
        "Systran/faster-whisper-small.en",
    }
    for json_path in tools.rglob("*.json"):
        for match in re.findall(r'"repo_id"\s*:\s*"([^"]+)"', json_path.read_text()):
            assert match in allowed_repos, f"Unexpected repo_id {match} in {json_path}"

    # Private build-host paths must be scrubbed from staged OBS requirements locks.
    obs_reqs = sorted((tools / "obs_runtime").glob("requirements-*.txt"))
    assert len(obs_reqs) == 3
    for req in obs_reqs:
        assert "/private/tmp/" not in req.read_text(), req


def test_standalone_export_is_self_contained(tmp_path):
    import standalone

    out = tmp_path / "exported"
    standalone.export(out)
    assert (out / "runtime").is_dir()
    assert not (out / "manifests").exists()
    assert (out / "edition.py").is_file()
    for rel in inputs.manifest_overrides():
        assert (out / "runtime/scripts/tools" / rel).read_bytes() == (
            ROOT / "manifests" / rel
        ).read_bytes()
    for req in (out / "runtime/scripts/tools/obs_runtime").glob("requirements-*.txt"):
        assert "/private/tmp/" not in req.read_text()
    # Verify exported tree's own inputs.lock() and stage() succeed without OSWorld-dev.
    probe = (
        "import pathlib, sys; "
        f"sys.path.insert(0, {str(out)!r}); "
        "import inputs; "
        "assert inputs.REPO == inputs.ROOT / 'runtime'; "
        "assert inputs.lock() == (inputs.ROOT / 'sources.sha256').read_text(); "
        f"inputs.stage(pathlib.Path({str(tmp_path / 'staged_from_export')!r}))"
    )
    subprocess.run([sys.executable, "-c", probe], check=True)


def test_locked_artifacts():
    heavy = inputs.pins()
    assert len(heavy) == 23
    hf_urls = [url for url, _, _ in heavy.values() if "huggingface.co/datasets/" in url]
    assert len(hf_urls) == 18
    assert not any("images-core.tar.gz" in name for name in heavy)
    lock_text = (ROOT / "sources.sha256").read_text()
    assert "mac_launch.py" not in lock_text and "mac_runtime.py" not in lock_text
    assert {
        "g1",
        "racecar/freecad",
        "racecar/paraview",
        "racecar/eval_runtime",
        "racecar/wind_tunnel",
    } <= set(heavy)
    for url, sha, size in heavy.values():
        assert (
            url.startswith("https://")
            and re.fullmatch("[0-9a-f]{64}", sha)
            and size > 0
        )


def test_heavy_layout_and_aws_packer():
    hcl = (ROOT / "packer/aws.pkr.hcl").read_text()
    assert 'default = "us-east-1"' in hcl
    assert 'default = "ami-01017272139e01feb"' in hcl
    assert 'default = "g5.2xlarge"' in hcl
    assert "size = 300" in hcl
    assert 'variable "encrypt_volume"' in hcl
    assert re.search(
        r'variable "encrypt_volume"\s*\{[^}]*default\s*=\s*false', hcl, re.S
    )
    assert "ami-0854130ed610b0ace" not in hcl
    assert "expect_disconnect = true" in hcl
    assert "skip_bootstrap=true" in hcl

    common = (ROOT / "guest/common.sh").read_text()
    full = (ROOT / "guest/full.sh").read_text()
    for name in inputs.HEAVY:
        assert f"provision_{name}_runtime.sh" in full and name not in common
    assert "guest/isaac.sh" in full
    assert (
        "isaacsim[all,extscache]" in (ROOT / "guest/isaac.sh").read_text()
        and "isaacsim" not in common
    )
    assert "provision_unity" not in common + full


def test_changed_file_aborts_before_launch(tmp_path, monkeypatch):
    monkeypatch.setattr(inputs, "REPO", tmp_path)
    first = next(
        line.split("  ", 1)[1]
        for line in (ROOT / "sources.sha256").read_text().splitlines()
        if not line.split("  ", 1)[1].startswith("manifests/")
    )
    f = tmp_path / first
    f.parent.mkdir(parents=True)
    f.write_text("changed")
    with pytest.raises(ValueError, match="Unreviewed"):
        inputs.stage(tmp_path / "output")


def test_no_credential_forwarding_and_token_lookup(tmp_path, monkeypatch):
    import build
    from urllib.error import HTTPError

    class Response:
        def open(self, req, timeout):
            raise HTTPError(
                req.full_url,
                302,
                "redirect",
                {"Location": "https://unexpected.invalid/test"},
                None,
            )

    monkeypatch.setenv("HF_TOKEN", "fixture")
    monkeypatch.setattr(build, "build_opener", lambda handler: Response())
    with pytest.raises(RuntimeError, match="signed download"):
        build.resolve(("obs", inputs.pins()["obs"]))

    monkeypatch.delenv("HF_TOKEN", raising=False)
    tok = tmp_path / "token"
    tok.write_text("hf_file_token\n", encoding="utf-8")
    monkeypatch.setenv("HF_TOKEN_PATH", str(tok))
    assert build._hf_token() == "hf_file_token"


def test_old_node_headers_do_not_block_upgrade():
    common = (ROOT / "guest/common.sh").read_text()
    assert common.index("node-v22.16.0-linux-x64") < common.index(
        "step bash provision_codex_vm.sh"
    )
    assert "f4cb75bb036f0d0eddf6b79d9596df1aaab9ddccd6a20bf489be5abe9467e84e" in common
    assert "sha256sum -c" in common


def test_heavy_21_compat_and_cpu_host_safety():
    core = (ROOT / "guest/core.sh").read_text()
    common = (ROOT / "guest/common.sh").read_text()
    full = (ROOT / "guest/full.sh").read_text()
    slicer_sh = (ROOT / "guest/compat/install-slicer.sh").read_text()
    check_py = (ROOT / "guest/check.py").read_text()

    expected_sha512 = "45bef9c4e46dabcc8e9917a891a7c4a5e447458e920005e70368a1d18028edfdabdf69489b30cdea83d63cf31047d7c1bbf0758c980dfe33e84f4c23f1f767a8"
    assert expected_sha512 in slicer_sh
    assert "/opt/Slicer-5.6.2-linux-amd64/Slicer" in slicer_sh
    assert "ln -s Slicer-5.6.2-linux-amd64 /opt/Slicer" in slicer_sh
    assert "ln -s /opt/Slicer/Slicer /usr/local/bin/Slicer" in slicer_sh
    assert "/usr/local/share/applications/slicer-5.6.2.desktop" in slicer_sh
    assert (
        "install -d -o user -g user -m755 /opt/Slicer/slicer.org/Extensions-32448"
        in slicer_sh
    )
    assert "../../guest/compat/install-slicer.sh" in full

    # Node 22.16.0, libnss3-tools, and Orca screen-reader in common.sh & check.py.
    assert "libnss3-tools" in common
    assert "screen-reader-enabled true" in common
    assert 'test "$(node -v)" = v22.16.0' in common
    assert "transient download/network guard" in common
    assert "transient download/network guard" in full
    assert '"v22.16.0"' in check_py
    assert '"/opt/Slicer/Slicer"' in check_py
    assert '"/usr/local/bin/Slicer"' in check_py
    assert 'root / "edition.py"' in check_py

    # CPU-host safety in core.sh and check.py.
    assert "nvidia-driver-595-open" in core
    assert "mesa-vulkan-drivers" in core
    assert "systemctl mask gpu-manager.service" in core
    assert (
        "/etc/systemd/system/nvidia-persistenced.service.d/10-require-gpu.conf" in core
    )
    assert (
        "ExecCondition=/bin/sh -c 'grep -q 0x10de /sys/bus/pci/devices/*/vendor 2>/dev/null'"
        in core
    )
    assert "ConditionPathExists=/dev/nvidiactl" not in core
    assert "ExecCondition=" in check_py
    assert "0x10de" in check_py
    assert "/etc/X11/xorg.conf.d/10-dummy.conf" in check_py
    assert "/usr/share/vulkan/icd.d/lvp_icd.x86_64.json" in check_py
    assert 'Driver "nvidia"' not in core + common + full
    assert 'Option "AutoAddGPU" "false"' in core
    assert 'Option "AutoBindGPU" "false"' in core
    assert 'Screen 0 "DummyScreen"' in core
    assert "AutoAddGPU" in check_py and "modesetting" in check_py
    import cold

    gpu_script = cold.build_cold_script(cpu=False)
    assert "test -e /dev/dri/card0" in gpu_script
    assert "systemctl restart gdm" in gpu_script


def test_seal_configures_cross_family_netplan_and_wait_online():
    import yaml

    seal = (ROOT / "guest/seal.sh").read_text()
    check_py = (ROOT / "guest/check.py").read_text()

    assert "/etc/cloud/cloud.cfg.d/99-disable-network-config.cfg" in seal
    assert "network: {config: disabled}" in seal
    assert "rm -f /etc/netplan/*.yaml" in seal
    assert "/etc/netplan/50-osworld-dhcp.yaml" in seal
    assert "chmod 0600 /etc/netplan/50-osworld-dhcp.yaml" in seal
    assert "netplan generate" in seal
    assert "netplan apply" not in seal
    assert (
        "/etc/systemd/system/systemd-networkd-wait-online.service.d/10-any-interface.conf"
        in seal
    )
    assert (
        "ExecStart=/lib/systemd/systemd-networkd-wait-online --any --timeout=15" in seal
    )
    assert "cp edition.py /usr/local/share/osworld-check/" in seal
    assert seal.index("netplan generate") < seal.index("guest/check.py --seal")

    netplan_block = seal.split("cat >/etc/netplan/50-osworld-dhcp.yaml <<'NETPLAN'\n")[
        1
    ].split("\nNETPLAN\n")[0]
    parsed = yaml.safe_load(netplan_block)
    assert parsed == {
        "network": {
            "version": 2,
            "renderer": "networkd",
            "ethernets": {
                "all-en": {
                    "match": {"name": "e*"},
                    "dhcp4": True,
                    "dhcp-identifier": "mac",
                    "optional": True,
                }
            },
        }
    }

    assert "/etc/netplan/50-osworld-dhcp.yaml" in check_py
    assert "/etc/cloud/cloud.cfg.d/99-disable-network-config.cfg" in check_py
    assert "10-any-interface.conf" in check_py
    assert "systemd-networkd-wait-online" in check_py


def test_expand_supports_300_and_rejects_other_sizes():
    expand = (ROOT / "guest/expand.sh").read_text()
    assert 'case "${1:-}" in 300)' in expand
    assert 'cloud="${2:-aws}"' in expand
    bad = subprocess.run(
        ["bash", str(ROOT / "guest/expand.sh"), "150"],
        capture_output=True,
        text=True,
    )
    assert bad.returncode == 2


@pytest.mark.parametrize(
    ("target", "expected"),
    [
        ("init", "packer init packer"),
        ("check", "build.py --check"),
        ("aws-heavy", "build.py"),
        ("verify-heavy", "build.py --verify-only"),
        ("verify-heavy-cpu", "build.py --verify-only --cpu"),
        ("generic-heavy", "generic_build.py"),
        ("test", "-m pytest -q tests"),
    ],
)
def test_make_targets(target, expected):
    out = subprocess.check_output(["make", "-n", target], cwd=ROOT, text=True)
    assert expected in out


@pytest.mark.parametrize("cpu", [False, True])
def test_cold_scripts_are_valid_bash(cpu):
    import cold

    script = cold.build_cold_script(cpu=cpu)
    subprocess.run(["bash", "-n"], input=script, text=True, check=True)
    if cpu:
        assert "grep -q dummy /etc/X11/xorg.conf.d/10-dummy.conf" in script
        assert 'Driver[[:space:]]+"nvidia"' in script
        assert "test ! -e /etc/X11/xorg.conf" not in script
        assert "! systemctl is-failed nvidia-persistenced" in script
        assert "! systemctl is-failed systemd-networkd-wait-online" in script
        assert "EXPECTED_SHOTCUT_REV=2364" in script
        assert "SLICER_NIFTI_OK" in script
        assert "OSWorld-V21-TLS-OK" in script
        assert "xdg-desktop-portal-gtk" in script
        assert 'xdotool windowactivate --sync "$dialog" key Return' in script
        assert "1920x1080" in script
    else:
        assert "python3 -I -B /usr/local/share/osworld-check/check.py" in script


def test_cold_verify_runs_gpu_and_cpu_in_parallel(monkeypatch):
    import cold

    monkeypatch.delenv("PKR_VAR_instance_type", raising=False)
    monkeypatch.delenv("PKR_VAR_gpu_cold_instance_type", raising=False)
    monkeypatch.delenv("PKR_VAR_cpu_instance_type", raising=False)

    barrier = threading.Barrier(2, timeout=5)
    calls = []
    lock = threading.Lock()

    def fake_verify_clone(cidr, password, *, cpu=False):
        # Both clones must enter concurrently to pass the barrier.
        barrier.wait()
        with lock:
            calls.append((cidr, cpu))

    monkeypatch.setattr(cold, "verify_clone", fake_verify_clone)
    cold.verify("192.0.2.1/32", "pw")
    assert set(calls) == {("192.0.2.1/32", False), ("192.0.2.1/32", True)}

    assert cold.clone_instance_type(cpu=False) == "g6.2xlarge"
    assert cold.clone_instance_type(cpu=True) == "m6i.4xlarge"
    monkeypatch.setenv("PKR_VAR_instance_type", "g6.4xlarge")
    assert cold.clone_instance_type(cpu=False) == "g6.4xlarge"
    monkeypatch.setenv("PKR_VAR_gpu_cold_instance_type", "g6e.2xlarge")
    assert cold.clone_instance_type(cpu=False) == "g6e.2xlarge"
    monkeypatch.setenv("PKR_VAR_cpu_instance_type", "m6a.4xlarge")
    assert cold.clone_instance_type(cpu=True) == "m6a.4xlarge"


def test_cold_verify_waits_for_both_clones_cleanup_on_failure(monkeypatch):
    import cold

    finished = []
    lock = threading.Lock()
    barrier = threading.Barrier(2, timeout=5)

    def fake_verify_clone(cidr, password, *, cpu=False):
        try:
            barrier.wait()
            if not cpu:
                raise RuntimeError("gpu probe failed")
        finally:
            with lock:
                finished.append(cpu)

    monkeypatch.setattr(cold, "verify_clone", fake_verify_clone)
    with pytest.raises(RuntimeError, match="gpu probe failed"):
        cold.verify("192.0.2.1/32", "pw")
    assert set(finished) == {False, True}


def test_cold_verify_parallel_writes_distinct_reports_and_respects_region(
    tmp_path, monkeypatch
):
    import cold

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AWS_SUBNET_ID", "subnet-12345678")
    monkeypatch.delenv("PKR_VAR_region", raising=False)
    monkeypatch.delenv("PKR_VAR_source_ami", raising=False)
    monkeypatch.delenv("PKR_VAR_encrypt_volume", raising=False)
    (tmp_path / "manifest-heavy.json").write_text(
        json.dumps(
            {
                "builds": [
                    {
                        "artifact_id": "us-west-2:ami-0123456789abcdef0",
                        "custom_data": {
                            "edition": "heavy",
                            "region": "us-west-2",
                            "source_ami": "ami-01017272139e01feb",
                            "encrypt_volume": "false",
                        },
                    }
                ]
            }
        )
    )

    events = []
    lock = threading.Lock()
    client_regions = []

    class FakeWaiter:
        def wait(self, **kwargs):
            with lock:
                events.append(("wait", tuple(kwargs["InstanceIds"])))

    class FakeEC2:
        def describe_images(self, **kwargs):
            return {
                "Images": [
                    {
                        "Public": False,
                        "State": "available",
                        "BlockDeviceMappings": [
                            {"Ebs": {"Encrypted": False, "VolumeSize": 300}}
                        ],
                    }
                ]
            }

        def describe_subnets(self, **kwargs):
            return {"Subnets": [{"VpcId": "vpc-12345678"}]}

        def create_security_group(self, **kwargs):
            return {"GroupId": f"sg-{kwargs['GroupName']}"}

        def authorize_security_group_ingress(self, **kwargs):
            with lock:
                events.append(("ingress", kwargs["CidrIp"]))

        def describe_security_groups(self, **kwargs):
            return {"SecurityGroups": [{"IpPermissionsEgress": [{"IpProtocol": "-1"}]}]}

        def revoke_security_group_egress(self, **kwargs):
            with lock:
                events.append(("revoke_egress", kwargs["GroupId"]))

        def run_instances(self, **kwargs):
            itype = kwargs["InstanceType"]
            iid = f"i-{itype}"
            with lock:
                events.append(("run_instances", itype))
            return {"Instances": [{"InstanceId": iid}]}

        def get_waiter(self, name):
            return FakeWaiter()

        def describe_instances(self, **kwargs):
            iid = kwargs["InstanceIds"][0]
            ip = "198.51.100.10" if "m6i" in iid else "198.51.100.20"
            return {"Reservations": [{"Instances": [{"PublicIpAddress": ip}]}]}

        def terminate_instances(self, **kwargs):
            with lock:
                events.append(("terminate", tuple(kwargs["InstanceIds"])))

        def delete_security_group(self, **kwargs):
            with lock:
                events.append(("delete_sg", kwargs["GroupId"]))

    class FakeChannel:
        def shutdown_write(self):
            pass

        def recv_exit_status(self):
            return 0

    class FakeStdin:
        channel = FakeChannel()

        def write(self, data):
            pass

    class FakeStream:
        channel = FakeChannel()

        def __init__(self, payload):
            self._buf = io.BytesIO(payload)

        def read(self):
            return self._buf.read()

    class FakeSSH:
        def __init__(self, ip):
            self._ip = ip

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def exec_command(self, cmd, timeout=None):
            payload = (
                b"TLS_PASS\nSLICER_NIFTI_OK\n"
                if self._ip == "198.51.100.10"
                else b'{"edition": "heavy", "gpu": "NVIDIA L4, 595"}\n'
            )
            return (FakeStdin(), FakeStream(payload), FakeStream(b""))

    def fake_client(service, region_name=None, config=None):
        with lock:
            client_regions.append(region_name)
        return FakeEC2()

    monkeypatch.setattr(cold.boto3, "client", fake_client)
    monkeypatch.setattr(cold, "_open_ssh", lambda ip, pw: FakeSSH(ip))

    cold.verify("192.0.2.1/32", "pw")

    assert client_regions == ["us-west-2", "us-west-2"]
    assert ("run_instances", "g6.2xlarge") in events
    assert ("run_instances", "m6i.4xlarge") in events
    assert ("terminate", ("i-g6.2xlarge",)) in events
    assert ("terminate", ("i-m6i.4xlarge",)) in events
    gpu_report = json.loads((tmp_path / "cold-heavy.json").read_text())
    cpu_report = json.loads((tmp_path / "cold-heavy-cpu.json").read_text())
    assert gpu_report["ami"] == "ami-0123456789abcdef0"
    assert gpu_report["region"] == "us-west-2"
    assert "NVIDIA L4" in gpu_report["output"]
    assert cpu_report["ami"] == "ami-0123456789abcdef0"
    assert cpu_report["region"] == "us-west-2"
    assert "SLICER_NIFTI_OK" in cpu_report["output"]


@pytest.mark.parametrize("script_name", ["common", "full"])
def test_diagnostic_step_handles_python_flags_and_retry(script_name, tmp_path):
    source = (ROOT / f"guest/{script_name}.sh").read_text()
    definition = source[source.index("step() {") : source.index("\n}\n") + 3]
    (tmp_path / "demo.py").write_text('print("python-ok")')
    result = subprocess.run(
        ["bash", "-euc", definition + "\nstep python3 -I -B demo.py"],
        cwd=tmp_path,
        text=True,
        capture_output=True,
    )
    assert result.returncode == 0, result.stderr
    assert "python-ok" in result.stdout


def test_obs_requires_the_pinned_application_and_runtime(tmp_path):
    dest = tmp_path / "src"
    inputs.stage(dest)
    body = (dest / "scripts/tools/provision_obs_runtime.sh").read_text()
    assert "obs-pin.sh" in body
    assert (
        'test "$(flatpak info --system --show-commit "$APP")" = "$APP_COMMIT"' in body
    )
    assert (
        'test "$(flatpak info --system --show-commit "$RUNTIME")" = "$RUNTIME_COMMIT"'
        in body
    )
    assert "no-gpg-verify" not in (ROOT / "guest/obs-pin.sh").read_text()


def test_heavy_isaac_gpu_and_cache(tmp_path):
    dest = tmp_path / "stage"
    inputs.stage(dest)
    script = (dest / "scripts/tools/provision_g1_isaac51_runtime.sh").read_text()
    assert "grep -q ." in script
    assert 'grep -qx "$(spec runtime.json expected_gpu)"' not in script
    assert script.index('mv "$OV_CACHE"') < script.index('"$SPEC/runtime_smoke.py"')
    assert script.index('mv "$BUILD/ov-cache"') < script.index("watched=()")
    assert 'r.get("physics_steps") == 100' in script
    sim = (dest / "guest/isaac.sh").read_text()
    assert sim.index("remote add origin") < sim.index("fetch --depth=1 origin")


def test_heavy_coot_pin_is_checked(tmp_path):
    dest = tmp_path / "stage"
    inputs.stage(dest)
    body = (dest / "scripts/tools/provision_biopharma_runtime.sh").read_text()
    assert (
        "COOT_COMMIT=3f9b588c7c57b4899922c9775205baa49818ab4653da9d231044e56d4f2c9b96"
        in body
    )
    assert '[ "$installed_coot" = "$COOT_COMMIT" ]' in body
