"""Cold-boot one owned Web candidate with no outbound routes through its SG."""

import json
from datetime import datetime, timezone
import subprocess
import tempfile
import time
import uuid

import boto3
from botocore.exceptions import ClientError

SOURCE = "ami-055190852d0d98467"


def validate_image(image, encrypted=True):
    (root,) = [d for d in image["BlockDeviceMappings"] if "Ebs" in d]
    if root["DeviceName"] != image["RootDeviceName"]:
        raise ValueError("Unexpected EBS root device")
    volume = root["Ebs"]
    if (
        image["Public"]
        or image["State"] != "available"
        or volume["Encrypted"] != encrypted
        or volume["VolumeSize"] != 80
        or volume["VolumeType"] != "gp3"
        or image["SourceImageId"] != SOURCE
    ):
        raise ValueError("Wrong source, visibility, state or root volume")
    return volume["SnapshotId"]


def check_guest(ip, key, bundle):
    with tempfile.TemporaryDirectory() as temp:
        ssh = [
            "ssh",
            "-i",
            key,
            "-o",
            "IdentitiesOnly=yes",
            "-o",
            "BatchMode=yes",
            "-o",
            "ConnectTimeout=8",
            "-o",
            "StrictHostKeyChecking=accept-new",
            "-o",
            f"UserKnownHostsFile={temp}/hosts",
            "user@" + ip,
        ]
        for _ in range(60):
            if subprocess.run([*ssh, "true"], timeout=20).returncode == 0:
                break
            time.sleep(6)
        else:
            raise TimeoutError("Operator SSH did not become ready")
        with bundle.open("rb") as f:
            subprocess.run(
                [*ssh, "umask 077; mkdir ~/web-check && tar xzf - -C ~/web-check"],
                stdin=f,
                check=True,
                timeout=120,
            )
        result = subprocess.run(
            [*ssh, 'cd ~/web-check && sudo -S -p "" bash cold.sh'],
            input=b"osworld-public-evaluation\n",
            stdout=subprocess.PIPE,
            timeout=900,
        )
        output = result.stdout.decode(errors="replace")
        print(output, flush=True)
        result.check_returncode()
        return output


def verify(manifest, subnet, cidr, key, bundle):
    report = manifest.with_name("cold-web.json")
    report.unlink(missing_ok=True)
    record = json.loads(manifest.read_text())["builds"][-1]
    if record["custom_data"]["source_ami"] != SOURCE:
        raise ValueError("Unexpected source AMI")
    ami = record["artifact_id"].split(":")[-1]
    ec2 = boto3.client("ec2", region_name="us-east-1")
    (image,) = ec2.describe_images(Owners=["self"], ImageIds=[ami])["Images"]
    encrypted = record["custom_data"].get("encrypted", "true") == "true"
    snapshot = validate_image(image, encrypted)
    vpc = ec2.describe_subnets(SubnetIds=[subnet])["Subnets"][0]["VpcId"]
    name = "web-v22-offline-" + uuid.uuid4().hex[:12]
    sg = ec2.create_security_group(
        GroupName=name, Description="Web cold check", VpcId=vpc
    )["GroupId"]
    ids = []
    try:
        (group,) = ec2.describe_security_groups(GroupIds=[sg])["SecurityGroups"]
        if group["IpPermissionsEgress"]:
            ec2.revoke_security_group_egress(
                GroupId=sg, IpPermissions=group["IpPermissionsEgress"]
            )
        if ec2.describe_security_groups(GroupIds=[sg])["SecurityGroups"][0][
            "IpPermissionsEgress"
        ]:
            raise ValueError("Egress still enabled")
        ec2.authorize_security_group_ingress(
            GroupId=sg, IpProtocol="tcp", FromPort=22, ToPort=22, CidrIp=cidr
        )
        launch = dict(
            ImageId=ami,
            MinCount=1,
            MaxCount=1,
            ClientToken=name,
            InstanceType="m6i.xlarge",
            MetadataOptions={"HttpEndpoint": "disabled"},
            NetworkInterfaces=[
                dict(
                    DeviceIndex=0,
                    SubnetId=subnet,
                    Groups=[sg],
                    AssociatePublicIpAddress=True,
                )
            ],
            TagSpecifications=[
                dict(ResourceType="instance", Tags=[dict(Key="Name", Value=name)])
            ],
        )
        (instance,) = ec2.run_instances(**launch)["Instances"]
        ids.append(instance["InstanceId"])
        print("Checking", ami, snapshot, ids[0], flush=True)
        ec2.get_waiter("instance_running").wait(InstanceIds=ids)
        host = ec2.describe_instances(InstanceIds=ids)["Reservations"][0]["Instances"][
            0
        ]
        output = check_guest(host["PublicIpAddress"], key, bundle)
    finally:
        if ids:
            ec2.terminate_instances(InstanceIds=ids)
            ec2.get_waiter("instance_terminated").wait(InstanceIds=ids)
        for attempt in range(20):
            try:
                ec2.delete_security_group(GroupId=sg)
                break
            except ClientError as exc:
                if (
                    exc.response["Error"]["Code"] != "DependencyViolation"
                    or attempt == 19
                ):
                    raise
                time.sleep(4)
    receipt = dict(
        ami=ami,
        root_snapshot=snapshot,
        source=SOURCE,
        verified_utc=datetime.now(timezone.utc).isoformat(),
        instance_type=launch["InstanceType"],
        volume_gib=80,
        encrypted=encrypted,
        offline=True,
        check_output=output.splitlines(),
    )
    report.write_text(json.dumps(receipt, indent=2) + "\n")
    print("Cold checks passed", ami, snapshot, flush=True)
