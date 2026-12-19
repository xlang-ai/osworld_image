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

variable "encrypted" {
  type    = bool
  default = true
}
variable "subnet_id" {
  type = string
}
variable "bundle" {
  type = string
}
variable "builder_cidr" {
  type = string
}

locals { canonical = "ami-055190852d0d98467" }
source "amazon-ebs" "web" {
  region                                = "us-east-1"
  source_ami                            = local.canonical
  ami_name                              = "osworld-v2-2-web-v2-candidate-${formatdate("YYYYMMDD-hhmmss", timestamp())}"
  instance_type                         = "m6i.2xlarge"
  subnet_id                             = var.subnet_id
  temporary_security_group_source_cidrs = [var.builder_cidr]
  associate_public_ip_address           = true
  ssh_interface                         = "public_ip"
  user_data_file                        = "${path.root}/bootstrap.sh"
  ssh_username                          = "oswbuild"
  ssh_timeout                           = "15m"
  metadata_options {
    http_endpoint = "enabled"
    http_tokens   = "required"
  }
  launch_block_device_mappings {
    device_name           = "/dev/sda1"
    volume_type           = "gp3"
    encrypted             = var.encrypted
    volume_size           = 80
    delete_on_termination = true
  }
  run_tags = { Name = "osworld-v22-web-clean-builder" }
  tags = {
    Role      = "web-companion-v2-candidate"
    ManagedBy = "packer"
  }
}

build {
  sources = ["source.amazon-ebs.web"]
  provisioner "file" {
    source      = var.bundle
    destination = "/home/oswbuild/web.tar.gz"
  }
  provisioner "ansible" {
    playbook_file    = "${path.root}/../ansible/playbook.yml"
    user             = "oswbuild"
    use_proxy        = true
    ansible_env_vars = ["ANSIBLE_HOST_KEY_CHECKING=False", "ANSIBLE_SSH_TRANSFER_METHOD=sftp", "ANSIBLE_PIPELINING=True"]
  }
  post-processor "manifest" {
    output      = "manifest-web.json"
    custom_data = { source_ami = local.canonical, encrypted = var.encrypted ? "true" : "false" }
  }
}
