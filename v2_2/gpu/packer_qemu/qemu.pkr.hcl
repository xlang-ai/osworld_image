# Non-AWS QEMU qcow2 builder for OSWorld v2.2 GPU Heavy (300 GiB).
# Starts from a local OSWorld v2.1 Ubuntu qcow2 base and outputs a portable qcow2
# suitable for Docker (QEMU-in-Docker), KVM/OpenStack, GCP/Azure/Alibaba/Huawei/
# Tencent custom image import, or qemu-img conversion to VMware VMDK.

packer {
  required_version = ">= 1.10.0"
  required_plugins {
    qemu = {
      source  = "github.com/hashicorp/qemu"
      version = "~> 1.1"
    }
    ansible = {
      source  = "github.com/hashicorp/ansible"
      version = "~> 1.1"
    }
  }
}

variable "qemu_source_qcow2" {
  type        = string
  description = "Path to the local SSH-enabled OSWorld v2.1 Ubuntu qcow2 base image."
}

variable "qemu_source_checksum" {
  type    = string
  default = "none"
}

variable "bundle" {
  type = string
}

variable "desktop_password" {
  type      = string
  default   = "osworld-public-evaluation"
  sensitive = true
}

variable "qemu_cpus" {
  type    = number
  default = 8
}

variable "qemu_memory_mb" {
  type    = number
  default = 16384
}

variable "qemu_accelerator" {
  type    = string
  default = "kvm"
}

locals {
  size = 300
}

source "qemu" "desktop" {
  iso_url          = var.qemu_source_qcow2
  iso_checksum     = var.qemu_source_checksum
  disk_image       = true
  format           = "qcow2"
  disk_size        = "${local.size}G"
  disk_compression = true
  accelerator      = var.qemu_accelerator
  headless         = true
  cpus             = var.qemu_cpus
  memory           = var.qemu_memory_mb
  output_directory = "build/qemu-v22-heavy"
  vm_name          = "osworld-v22-heavy.qcow2"
  ssh_username     = "user"
  ssh_password     = var.desktop_password
  ssh_timeout      = "45m"
  shutdown_command = "echo '${var.desktop_password}' | sudo -S shutdown -P now"
}

build {
  sources = ["source.qemu.desktop"]

  provisioner "file" {
    source      = var.bundle
    destination = "/tmp/v22-upload"
  }

  provisioner "ansible" {
    playbook_file    = "${path.root}/../ansible/desktop.yml"
    user             = "user"
    use_proxy        = true
    ansible_env_vars = ["ANSIBLE_HOST_KEY_CHECKING=False", "ANSIBLE_SSH_TRANSFER_METHOD=sftp"]
    extra_arguments  = ["--extra-vars", "gib=${local.size} target_cloud=qemu"]
  }

  post-processor "manifest" {
    output      = "manifest-qemu-heavy.json"
    custom_data = { edition = "heavy", format = "qcow2", disk_gib = local.size }
  }
}
