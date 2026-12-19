"""Cold-boot the registered Heavy candidate in isolated GPU and CPU clones."""

import concurrent.futures
import ipaddress
import json
import os
from pathlib import Path
import time
import uuid

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError


def verify(cidr, password):
    """Run cross-family GPU and pure-CPU zero-egress cold verifications in parallel."""
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        futures = [
            pool.submit(verify_clone, cidr, password, cpu=False),
            pool.submit(verify_clone, cidr, password, cpu=True),
        ]
        concurrent.futures.wait(futures)
        for future in futures:
            future.result()


def clone_instance_type(*, cpu=False):
    if cpu:
        return os.getenv("PKR_VAR_cpu_instance_type", "m6i.4xlarge")
    return (
        os.getenv("PKR_VAR_gpu_cold_instance_type")
        or os.getenv("PKR_VAR_instance_type")
        or "g6.2xlarge"
    )


def build_cold_script(*, cpu=False):
    compat = Path(__file__).parent / "guest/compat"
    preflight = """set -eu
for i in {1..120}; do
    if curl -fs http://localhost:5000/platform && pgrep -x gnome-shell &&
        runuser -u user -- env DISPLAY=:0 xdpyinfo 2>/dev/null | grep -q 1920x1080; then break; fi
    sleep 5
done
runuser -u user -- env DISPLAY=:0 xdpyinfo | grep "1920x1080"
test ! -e /var/tmp/v22
test ! -e /tmp/v22-upload
test -s /etc/machine-id
df -B1 /
curl -fsS http://localhost:5000/platform
cat /opt/osworld/workplace-runtime.json
echo
cat /opt/osworld/speeddreams-official-race-v1.json
echo
docker image inspect --format '{{.Id}}' osworld-workplace-python:20261106
test "$(snap list shotcut | awk 'NR==2 {print $3}')" = 2364
curl -fsS http://localhost:5000/platform
"""
    if cpu:
        probe = (
            """grep -q dummy /etc/X11/xorg.conf.d/10-dummy.conf
! grep -qiE 'Driver[[:space:]]+"nvidia"' /etc/X11/xorg.conf /etc/X11/xorg.conf.d/*.conf 2>/dev/null
pgrep -x gnome-shell
! systemctl is-failed nvidia-persistenced
! systemctl is-failed systemd-networkd-wait-online
test -f /usr/share/vulkan/icd.d/lvp_icd.x86_64.json
EXPECTED_SHOTCUT_REV=2364 bash -s <<'COMPAT_CHECK'
"""
            + (compat / "check.sh").read_text()
            + "\nCOMPAT_CHECK\n"
            + "runuser -u user -- bash -s <<'SLICER_CHECK'\n"
            + (compat / "test-slicer.sh").read_text()
            + "\nSLICER_CHECK\n"
        )
    else:
        probe = """nvidia-smi --query-gpu=name,driver_version --format=csv,noheader
test -e /dev/dri/card0
# Deterministic Xorg/nvidia_drm boot-race regression gate: restart gdm after
# /dev/dri/card0 is already present and verify desktop + osworld recover cleanly.
systemctl restart gdm
systemctl restart osworld
for i in {1..60}; do
    if curl -fs http://localhost:5000/platform && pgrep -x gnome-shell &&
        runuser -u user -- env DISPLAY=:0 xdpyinfo 2>/dev/null | grep -q 1920x1080; then break; fi
    sleep 2
done
runuser -u user -- env DISPLAY=:0 xdpyinfo | grep "1920x1080"
pgrep -x gnome-shell
curl -fsS http://localhost:5000/platform
python3 -I -B /usr/local/share/osworld-check/check.py
"""
    return preflight + probe


def image_settings(record):
    data = record["custom_data"]
    region, ami = record["artifact_id"].split(":")
    source = data["source_ami"]
    encrypted = data.get("encrypt_volume")
    if (
        data.get("edition") != "heavy"
        or region != data.get("region")
        or not source.startswith("ami-")
        or encrypted not in ("true", "false")
    ):
        raise ValueError("Unexpected manifest")
    for key, value in (
        ("region", region),
        ("source_ami", source),
        ("encrypt_volume", encrypted),
    ):
        if os.getenv("PKR_VAR_" + key, value) != value:
            raise ValueError(f"Manifest does not match PKR_VAR_{key}")
    return region, ami, encrypted == "true"


def _open_ssh(ip, password):
    import paramiko

    ssh = paramiko.SSHClient()
    ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    for attempt in range(80):
        try:
            ssh.connect(
                ip,
                username="user",
                password=password,
                timeout=8,
                look_for_keys=False,
                allow_agent=False,
            )
            return ssh
        except (OSError, paramiko.SSHException):
            if attempt == 79:
                ssh.close()
                raise
            time.sleep(6)


def verify_clone(cidr, password, *, cpu=False):
    manifest = json.loads(Path("manifest-heavy.json").read_text())
    region, ami, want_encrypted = image_settings(manifest["builds"][-1])
    ec2 = boto3.client(
        "ec2",
        region_name=region,
        config=Config(retries={"max_attempts": 10, "mode": "standard"}),
    )
    (img,) = ec2.describe_images(Owners=["self"], ImageIds=[ami])["Images"]
    (root,) = img["BlockDeviceMappings"]
    if (
        img["Public"]
        or img["State"] != "available"
        or bool(root["Ebs"]["Encrypted"]) != want_encrypted
        or root["Ebs"]["VolumeSize"] != 300
    ):
        raise ValueError(
            f"Incorrect AMI properties: public={img['Public']} state={img['State']} "
            f"encrypted={root['Ebs']['Encrypted']} (expected {want_encrypted}) "
            f"size={root['Ebs']['VolumeSize']}"
        )
    subnet = os.environ["AWS_SUBNET_ID"]
    vpc = ec2.describe_subnets(SubnetIds=[subnet])["Subnets"][0]["VpcId"]
    kind = "cpu" if cpu else "gpu"
    name = f"v22-heavy-{kind}-cold-{uuid.uuid4().hex[:10]}"
    if ipaddress.ip_network(cidr).prefixlen != 32:
        raise ValueError(cidr)
    group = ec2.create_security_group(
        GroupName=name, Description="Heavy desktop cold verification", VpcId=vpc
    )["GroupId"]
    ids = []
    try:
        ec2.authorize_security_group_ingress(
            GroupId=group, IpProtocol="tcp", FromPort=22, ToPort=22, CidrIp=cidr
        )
        rules = ec2.describe_security_groups(GroupIds=[group])["SecurityGroups"][0][
            "IpPermissionsEgress"
        ]
        if rules:
            ec2.revoke_security_group_egress(GroupId=group, IpPermissions=rules)
        i = ec2.run_instances(
            ImageId=ami,
            InstanceType=clone_instance_type(cpu=cpu),
            MinCount=1,
            MaxCount=1,
            ClientToken=name,
            MetadataOptions={"HttpEndpoint": "disabled"},
            NetworkInterfaces=[
                dict(
                    DeviceIndex=0,
                    SubnetId=subnet,
                    AssociatePublicIpAddress=True,
                    Groups=[group],
                )
            ],
            TagSpecifications=[
                dict(ResourceType="instance", Tags=[dict(Key="Name", Value=name)])
            ],
        )["Instances"][0]
        ids.append(i["InstanceId"])
        ec2.get_waiter("instance_running").wait(InstanceIds=ids)
        ip = ec2.describe_instances(InstanceIds=ids)["Reservations"][0]["Instances"][0][
            "PublicIpAddress"
        ]
        with _open_ssh(ip, password) as ssh:
            stdin, stdout, stderr = ssh.exec_command(
                'sudo -S -p "" bash -s', timeout=1200
            )
            script = build_cold_script(cpu=cpu)
            stdin.write(password + "\n" + script + "\n")
            stdin.channel.shutdown_write()
            result = stdout.read().decode()
            print(result, flush=True)
            if stdout.channel.recv_exit_status():
                raise RuntimeError(stderr.read().decode()[-2000:])
            Path(f"cold-heavy{'-cpu' if cpu else ''}.json").write_text(
                json.dumps(dict(ami=ami, region=region, output=result), indent=2)
            )
    finally:
        if ids:
            ec2.terminate_instances(InstanceIds=ids)
            ec2.get_waiter("instance_terminated").wait(
                InstanceIds=ids, WaiterConfig={"Delay": 10, "MaxAttempts": 100}
            )
        for retry in range(12):
            try:
                ec2.delete_security_group(GroupId=group)
                break
            except ClientError as e:
                if retry == 11 or e.response["Error"]["Code"] != "DependencyViolation":
                    raise
                time.sleep(5)
