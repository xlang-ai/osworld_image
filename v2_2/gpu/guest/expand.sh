#!/bin/bash
# Expand the root ext4 partition to 300 GiB for the GPU Heavy desktop image.
# AWS OSWorld v2.1 enforces GPT partition 3; generic/qemu clouds resolve the active root partition dynamically.
set -euo pipefail
case "${1:-}" in 300) ;; *) exit 2;; esac
cloud="${2:-aws}"
root=$(readlink -f "$(findmnt -no SOURCE /)")
pkname=$(lsblk -ndo PKNAME "$root")
partnum=$(cat "/sys/class/block/$(basename "$root")/partition" 2>/dev/null || true)
disk=/dev/$pkname
[[ $(findmnt -no FSTYPE /) == ext4 ]]
if [[ "$cloud" == "aws" ]]; then
    [[ "$root" == "${disk}p3" ]]
    [[ $(blockdev --getsize64 "$disk") == $(($1*1024**3)) ]]
    [[ $(lsblk -nr -o TYPE "$disk" | grep -c '^part$') == 3 ]]
fi
export DEBIAN_FRONTEND=noninteractive
cat >/etc/apt/sources.list <<'APT'
deb http://archive.ubuntu.com/ubuntu jammy main restricted universe multiverse
deb http://archive.ubuntu.com/ubuntu jammy-updates main restricted universe multiverse
deb http://security.ubuntu.com/ubuntu jammy-security main restricted universe multiverse
APT
apt-get -o Dir::Etc::sourceparts=- update -qq
apt-get -o Dir::Etc::sourceparts=- install -y --no-install-recommends cloud-guest-utils curl ca-certificates
if (( $(blockdev --getsize64 "$root") < ($1-1)*1024**3 )) && [[ -n "$partnum" ]]; then
    growpart "$disk" "$partnum" || true
fi
resize2fs "$root"
(( $(df -B1 --output=size / | tail -1) > ($1-6)*1024**3 ))
df -h /
