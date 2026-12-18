"""Cold-boot the registered private candidate in an isolated network and clean up."""

import ipaddress
import json
import os
import shlex
import time
import uuid
from pathlib import Path
import boto3
from botocore.config import Config
from botocore.exceptions import ClientError


def build_cold_script(edition):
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
"""

    return (
        preflight
        + (compat.parent / "check.sh").read_text()
        + "\ncheck_cpu "
        + edition
        + "\n"
        + (compat / "check.sh").read_text()
        + "\nrunuser -u user -- bash -s <<'SLICER_CHECK'\n"
        + (compat / "test-slicer.sh").read_text()
        + "\nSLICER_CHECK\n"
    )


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


def image_settings(record, edition):
    data = record["custom_data"]
    region, ami = record["artifact_id"].split(":")
    # The initial builds did not record the region or the encryption request.
    source = data["source_ami"]
    if "region" not in data and "encrypt_volume" not in data:
        if region != "us-east-1" or source != "ami-01017272139e01feb":
            raise ValueError("Unexpected legacy manifest")
        encrypted = "true"
    else:
        encrypted = data.get("encrypt_volume")
        if region != data.get("region") or encrypted not in ("true", "false"):
            raise ValueError("Invalid manifest region or encryption")
    if data["edition"] != edition or not source.startswith("ami-"):
        raise ValueError("Unexpected manifest")
    for key, value in (
        ("region", region),
        ("source_ami", source),
        ("encrypt_volume", encrypted),
    ):
        if os.getenv("PKR_VAR_" + key, value) != value:
            raise ValueError(f"Manifest does not match PKR_VAR_{key}")
    return region, ami, encrypted == "true"


def verify(edition, cidr, password):
    manifest = json.loads(Path(f"manifest-{edition}.json").read_text())
    region, ami, encrypted = image_settings(manifest["builds"][-1], edition)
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
        or root["Ebs"]["Encrypted"] != encrypted
        or root["Ebs"]["VolumeSize"] != {"cpu-small": 60, "cpu-large": 100}[edition]
    ):
        raise ValueError(
            f"Incorrect AMI properties: public={img['Public']} state={img['State']} "
            f"encrypted={root['Ebs']['Encrypted']} (expected {encrypted}) "
            f"size={root['Ebs']['VolumeSize']}"
        )
    subnet = os.environ["AWS_SUBNET_ID"]
    vpc = ec2.describe_subnets(SubnetIds=[subnet])["Subnets"][0]["VpcId"]
    name = f"v22-{edition}-cold-{uuid.uuid4().hex[:10]}"
    if ipaddress.ip_network(cidr).prefixlen != 32:
        raise ValueError(cidr)
    group = ec2.create_security_group(
        GroupName=name, Description="Desktop cold verification", VpcId=vpc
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
            InstanceType=os.getenv("PKR_VAR_instance_type", "m6i.2xlarge"),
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
            script = shlex.quote(build_cold_script(edition))
            stdin, stdout, stderr = ssh.exec_command(
                f'sudo -k -S -p "" bash -c {script}', timeout=1200
            )
            stdin.write(password + "\n")
            stdin.channel.shutdown_write()
            result = stdout.read().decode()
            print(result, flush=True)
            if stdout.channel.recv_exit_status():
                raise RuntimeError(stderr.read().decode()[-2000:])
            Path(f"cold-{edition}.json").write_text(
                json.dumps(dict(ami=ami, output=result), indent=2)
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
