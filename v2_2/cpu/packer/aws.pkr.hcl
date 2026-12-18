packer {
  required_version = ">= 1.10.0"
  required_plugins {
    amazon = {
      source  = "github.com/hashicorp/amazon"
      version = "~> 1.3"
    }
    ansible = {
      source  = "github.com/hashicorp/ansible"
      version = "~> 1.1"
    }
  }
}
variable "edition" {
  type = string
  validation {
    condition     = contains(["cpu-small", "cpu-large"], var.edition)
    error_message = "Unknown desktop edition."
  }
}
variable "encrypt_volume" {
  type    = bool
  default = false
}
variable "region" {
  type    = string
  default = "us-east-1"
  validation {
    condition     = can(regex("^[a-z][a-z0-9-]+-[0-9]+$", var.region))
    error_message = "Use an AWS region name."
  }
}
variable "source_ami" {
  type    = string
  default = "ami-01017272139e01feb"
  validation {
    condition     = can(regex("^ami-([a-f0-9]{8}|[a-f0-9]{17})$", var.source_ami))
    error_message = "Use an AMI ID from the selected region."
  }
}
variable "instance_type" {
  type    = string
  default = "m6i.2xlarge"
}
variable "subnet_id" { type = string }
variable "builder_cidr" { type = string }
variable "desktop_password" {
  type      = string
  sensitive = true
}
locals {
  size = var.edition == "cpu-small" ? 60 : 100
}
source "amazon-ebs" "desktop" {
  region                                = var.region
  source_ami                            = var.source_ami
  ami_name                              = "osworld-v22-from-v21-${var.edition}-{{timestamp}}"
  instance_type                         = var.instance_type
  subnet_id                             = var.subnet_id
  associate_public_ip_address           = true
  temporary_security_group_source_cidrs = [var.builder_cidr]
  ssh_username                          = "user"
  ssh_password                          = var.desktop_password
  ssh_timeout                           = "12m"
  ssh_interface                         = "public_ip"
  ssh_file_transfer_method              = "sftp"
  # Large EBS snapshots and instance shutdowns can take tens of minutes.
  aws_polling {
    delay_seconds = 15
    max_attempts  = 240
  }
  metadata_options {
    http_endpoint = "disabled"
  }
  launch_block_device_mappings {
    device_name           = "/dev/sda1"
    volume_type           = "gp3"
    volume_size           = local.size
    encrypted             = var.encrypt_volume
    delete_on_termination = true
  }
  run_tags = { Name = "osworld-v22-build-${var.edition}" }
  tags     = { SourceAMI = var.source_ami, Edition = var.edition, ManagedBy = "packer" }
}
build {
  sources = ["source.amazon-ebs.desktop"]
  provisioner "shell-local" {
    environment_vars = ["CPU_REGION=${var.region}", "CPU_SOURCE_AMI=${var.source_ami}"]
    inline           = ["\"$CPU_PYTHON\" ensure_imds.py ${build.ID} ${var.edition}"]
  }
  provisioner "ansible" {
    playbook_file    = "${path.root}/../build.yml"
    user             = "user"
    use_proxy        = true
    ansible_env_vars = ["ANSIBLE_HOST_KEY_CHECKING=False", "ANSIBLE_SSH_TRANSFER_METHOD=sftp"]
    extra_arguments  = ["--extra-vars", "edition=${var.edition} cloud=aws"]
  }
  post-processor "manifest" {
    output = "manifest-${var.edition}.json"
    custom_data = {
      source_ami     = var.source_ami
      region         = var.region
      edition        = var.edition
      encrypt_volume = var.encrypt_volume ? "true" : "false"
    }
  }
}
