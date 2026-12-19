"""Confirm the Packer CPU builder has IMDS disabled before uploading anything."""

import os
import sys
import time

import boto3


def ensure_disabled(ec2, instance, edition, source_ami):
    for attempt in range(30):
        (reservation,) = ec2.describe_instances(InstanceIds=[instance])["Reservations"]
        (vm,) = reservation["Instances"]
        tags = {tag["Key"]: tag["Value"] for tag in vm["Tags"]}
        if (
            tags.get("Name") != f"osworld-v22-build-{edition}"
            or vm["ImageId"] != source_ami
        ):
            raise ValueError("Unexpected CPU builder")
        options = vm["MetadataOptions"]
        if options["State"] == "applied":
            if options["HttpEndpoint"] == "disabled":
                return
            ec2.modify_instance_metadata_options(
                InstanceId=instance, HttpEndpoint="disabled"
            )
        time.sleep(3)
    raise TimeoutError("IMDS still enabled or pending")


if __name__ == "__main__":
    ensure_disabled(
        boto3.client("ec2", region_name=os.environ["CPU_REGION"]),
        *sys.argv[1:],
        os.environ["CPU_SOURCE_AMI"],
    )
